"""Song profiles: sections and blending, the energy timeline, playback occurrences from
media-session events, and what a profile does (and does not do) to the visual state.

No audio, no D-Bus, no player: the media monitor is fed by hand with a clock of the test's
own, and the visual state with generated frames."""

import json
import math

import numpy as np
import pytest
from test_character import sound
from test_media_model import Clock, answer, read, song

from gmv.media.model import Track
from gmv.media.monitor import MediaMonitor
from gmv.profiles.manager import SongProfiles, same_track
from gmv.profiles.model import (
    MIN_LENGTH_S,
    VERSION,
    History,
    Profile,
    Timeline,
    blend,
    shaped,
)
from gmv.visualizer.character import CharacterResponse
from gmv.visualizer.energy import EnergyStates
from gmv.visualizer.intensity import MusicalIntensity
from gmv.visualizer.response import BASELINE
from gmv.visualizer.state import VisualState

KEY = "org.mpris.MediaPlayer2.a"
HOP = 0.02


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def monitor(clock):
    return MediaMonitor(clock=clock, wall=lambda: 1_700_000_000.0)


@pytest.fixture
def profiles(monitor):
    return SongProfiles(monitor, wall=lambda: 1_700_000_000.0)


def start(monitor, clock, track=None, position=0.0, status="Playing", key=KEY):
    """A player GMV reads for the first time, selected, with its position answered."""
    read(monitor, key, status=status, track=track, position=position)
    monitor.select(key)
    answer(monitor, clock, key, position)
    return key


def play(profiles, clock, seconds, detected=0.5):
    """Audio frames for ``seconds``; returns the effective energies."""
    found = []
    for _ in range(round(seconds / HOP)):
        clock.advance(HOP)
        found.append(profiles.shape(detected))
    return found


# -- sections ------------------------------------------------------------------------------------


def test_sections_are_made_cut_to_the_room_there_is_and_never_overlap():
    profile = Profile(duration=200.0)
    first = profile.add(20.0, 40.0)
    assert (first.start, first.end, first.intensity) == (20.0, 40.0, 0.5)
    assert profile.add(50.0, 30.0).start == 40.0  # backwards, and begun inside the first
    third = profile.add(10.0, 35.0)  # runs into the first: stops there
    assert (third.start, third.end) == (10.0, 20.0)
    assert profile.add(190.0, 260.0).end == 200.0  # never past the end of the track
    assert profile.add(-5.0, 3.0).start == 0.0
    assert profile.add(100.0, 100.2) is None  # too short
    assert profile.add(25.0, 30.0) is None  # no room: inside the first, up against the next
    starts = [s.start for s in profile.sections]
    assert starts == sorted(starts)
    assert all(a.end <= b.start for a, b in zip(profile.sections, profile.sections[1:], strict=False))
    assert Profile().add(500.0, 9000.0).end == 9000.0  # unknown length: no upper limit


def test_move_resize_delete_stop_at_neighbours_and_at_the_track():
    profile = Profile(duration=100.0)
    a, b = profile.add(10.0, 20.0), profile.add(30.0, 50.0)
    assert profile.move(a.id, 25.0).end == 30.0 and profile.get(a.id).length == 10.0
    assert profile.move(a.id, -5.0).start == 0.0
    assert profile.move(b.id, 95.0).end == 100.0 and profile.get(b.id).length == 20.0
    assert profile.resize(a.id, end=90.0).end == 80.0  # the next section begins there
    assert profile.resize(a.id, start=79.9).start == pytest.approx(80.0 - MIN_LENGTH_S)
    assert profile.resize(b.id, start=0.0).start == 80.0
    assert profile.resize(b.id, end=500.0).end == 100.0
    assert profile.remove(a.id) and not profile.remove(a.id) and len(profile.sections) == 1
    assert profile.move(999, 5.0) is None and profile.resize(999, end=5.0) is None


def test_split_and_merge():
    profile = Profile(duration=100.0)
    section = profile.add(10.0, 30.0, intensity=0.8, label="chorus", transition="linear")
    first, second = profile.split(section.id, 18.0)
    assert (first.end, second.start, second.end) == (18.0, 18.0, 30.0) and first.id != second.id
    assert (second.intensity, second.label, second.transition) == (0.8, "chorus", "linear")
    assert profile.split(first.id, 10.2) is None  # a part would be too short
    assert profile.split(first.id, 50.0) is None  # not inside it
    profile.set(second.id, intensity=0.2)
    merged = profile.merge(first.id)
    assert (merged.start, merged.end, merged.intensity) == (10.0, 30.0, 0.8)
    assert len(profile.sections) == 1 and profile.merge(merged.id) is None  # nothing after it
    far = profile.add(60.0, 70.0)
    assert profile.merge(merged.id) is None and far in profile.sections  # not adjacent


def test_intensity_label_and_transition_are_validated():
    profile = Profile()
    section = profile.add(0.0, 10.0)
    assert profile.set(section.id, intensity=1.7).intensity == 1.0
    assert profile.set(section.id, intensity=-3).intensity == 0.0
    assert profile.set(section.id, intensity=0.35).intensity == 0.35
    assert profile.set(section.id, intensity=None).intensity is None  # reset to automatic
    assert profile.set(section.id, label="  bridge  ").label == "bridge"
    with pytest.raises(ValueError):
        profile.set(section.id, transition="wobbly")
    with pytest.raises(ValueError):
        profile.set(section.id, start=3.0)
    profile.set_influence(4.0)
    assert profile.influence == 1.0


def test_outside_sections_and_in_automatic_ones_the_energy_is_the_detected_one():
    profile = Profile(duration=100.0)
    section = profile.add(20.0, 40.0, intensity=0.9, transition="immediate")
    for position in (0.0, 19.99, 40.0, 75.0):
        assert profile.target(position) == (None, 0.0)
        assert profile.effective(position, 0.33) == 0.33
    assert profile.effective(30.0, 0.33) == pytest.approx(0.9)
    profile.set(section.id, intensity=None)
    assert profile.effective(30.0, 0.33) == 0.33


@pytest.mark.parametrize("influence, expected", ((0.0, 0.2), (0.25, 0.35), (0.5, 0.5), (1.0, 0.8)))
def test_influence_blends_between_detected_and_custom(influence, expected):
    profile = Profile(duration=100.0)
    profile.add(20.0, 40.0, intensity=0.8, transition="immediate")
    profile.set_influence(influence)
    assert profile.effective(30.0, 0.2) == pytest.approx(expected)
    assert profile.effective(60.0, 0.2) == 0.2  # outside: untouched at any influence
    assert blend(0.2, 0.8, 1.0, influence) == pytest.approx(expected)


def test_immediate_linear_and_smooth_transitions():
    profile = Profile(duration=100.0)
    section = profile.add(20.0, 40.0, intensity=1.0, transition="immediate")
    assert profile.target(20.0) == (1.0, 1.0) and profile.target(39.99) == (1.0, 1.0)
    profile.set(section.id, transition="linear", transition_s=4.0)
    assert profile.target(20.0)[1] == 0.0
    assert profile.target(21.0)[1] == pytest.approx(0.25)
    assert profile.target(24.0)[1] == 1.0 and profile.target(30.0)[1] == 1.0
    assert profile.target(39.0)[1] == pytest.approx(0.25)  # and out again
    profile.set(section.id, transition="smooth")
    assert profile.target(22.0)[1] == pytest.approx(0.5)  # halfway is halfway
    assert profile.target(21.0)[1] == pytest.approx(shaped(0.25, "smooth"))
    assert profile.target(21.0)[1] < 0.25  # eased in
    assert profile.target(23.0)[1] > 0.75
    # No jump anywhere: neighbouring positions give neighbouring energies.
    values = [profile.effective(19.0 + step * 0.02, 0.1) for step in range(1100)]
    assert max(abs(b - a) for a, b in zip(values, values[1:], strict=False)) < 0.02
    # A transition never takes more than half a short section.
    short = profile.add(50.0, 51.0, intensity=1.0, transition="linear", transition_s=10.0)
    assert short.ramp == 0.5 and profile.target(50.5)[1] == pytest.approx(1.0)


def test_adjacent_sections_go_straight_from_one_level_to_the_next():
    profile = Profile(duration=100.0)
    profile.add(10.0, 20.0, intensity=0.2, transition="linear", transition_s=2.0)
    profile.add(20.0, 30.0, intensity=0.8, transition="linear", transition_s=2.0)
    assert profile.target(19.999)[1] == 1.0 and profile.target(20.0)[1] == 1.0  # no dip to automatic
    assert profile.target(19.999)[0] == pytest.approx(0.5, abs=0.01)
    assert profile.target(20.0)[0] == pytest.approx(0.5, abs=0.01)
    assert profile.target(18.0)[0] == pytest.approx(0.2) and profile.target(22.0)[0] == pytest.approx(0.8)
    assert profile.target(10.5)[1] == pytest.approx(0.25)  # its free end still fades in


def test_a_profile_is_plain_versioned_data_and_survives_a_round_trip():
    profile = Profile(duration=180.0)
    profile.add(10.0, 20.0, intensity=0.2, label="intro")
    profile.add(60.0, 90.0, intensity=None, transition="immediate")
    profile.set_influence(0.6)
    saved = json.loads(json.dumps(profile.as_dict()))
    assert saved["version"] == VERSION and len(saved["sections"]) == 2
    again = Profile.from_dict(saved)
    assert again.as_dict() == profile.as_dict() and again.sections == profile.sections
    assert again.add(100.0, 110.0).id == 3  # ids go on from where they were
    with pytest.raises(ValueError):
        Profile.from_dict({**saved, "version": 99})


def test_undo_and_redo():
    profile = Profile(duration=100.0)
    history = History(profile)
    history.mark()
    section = profile.add(10.0, 20.0)
    history.mark()
    profile.set(section.id, intensity=0.9)
    history.mark()
    profile.remove(section.id)
    assert history.undo() and profile.get(section.id).intensity == 0.9
    assert history.undo() and profile.get(section.id).intensity == 0.5
    assert history.redo() and profile.get(section.id).intensity == 0.9
    assert history.undo() and history.undo() and profile.sections == [] and not history.undo()
    assert history.redo() and len(profile.sections) == 1
    history.mark()  # a new change forgets what was undone
    profile.add(50.0, 60.0)
    assert not history.redo()


def test_the_length_becoming_known_cuts_sections_to_it():
    profile = Profile()
    profile.add(10.0, 400.0)
    profile.add(500.0, 600.0)
    profile.set_duration(200.0)
    assert [(s.start, s.end) for s in profile.sections] == [(10.0, 200.0)]


# -- the timeline --------------------------------------------------------------------------------


def test_the_timeline_files_energy_by_track_position_and_keeps_gaps_empty():
    timeline = Timeline()
    for step in range(100):  # two seconds from 0:10
        timeline.add(10.0 + step * 0.02, 0.4)
    for step in range(50):  # a seek forward: one second from 0:30
        timeline.add(30.0 + step * 0.02, 0.8)
    assert timeline.ranges() == [(10.0, 12.0), (30.0, 31.0)]
    assert timeline.observed_s == 3.0 and timeline.count == 12  # four values a second
    assert timeline.at(5.0) is None and timeline.at(20.0) is None  # never zero, never a guess
    assert timeline.at(11.0) == pytest.approx(0.4) and timeline.at(30.5) == pytest.approx(0.8)
    assert all(math.isnan(v) for v in timeline.values[:40])
    # Seeking back does not erase what was heard; hearing it again replaces it.
    timeline.pause()
    timeline.add(11.0, 0.1)
    assert timeline.at(11.0) == pytest.approx(0.1) and timeline.at(30.5) == pytest.approx(0.8)
    assert timeline.as_dict()["values"][0] is None
    timeline.add(-1.0, 0.5)
    timeline.add(None, 0.5)
    assert timeline.count == 12


def test_readings_in_the_same_quarter_second_are_averaged():
    timeline = Timeline()
    for value in (0.2, 0.4, 0.6):
        timeline.add(1.01, value)
    assert timeline.at(1.0) == pytest.approx(0.4)


# -- occurrences ---------------------------------------------------------------------------------


def test_same_track_is_by_id_when_there_is_one_else_by_title_and_artist():
    assert same_track(song(1), song(1, title="Another title"))
    assert not same_track(song(1), song(2, title="Song 1"))
    assert same_track(song(1, usable=False), song(1, usable=False, album="Other"))
    assert not same_track(song(1, usable=False), song(2, usable=False))
    assert not same_track(song(1), Track()) and not same_track(None, song(1))


def test_nothing_is_followed_until_a_person_selects_a_source(monitor, clock, profiles):
    read(monitor, KEY, track=song(1))
    answer(monitor, clock, KEY, 5.0)
    assert profiles.current is None and profiles.shape(0.5) == 0.5
    monitor.select(KEY)
    assert profiles.current.track.title == "Song 1" and len(profiles.occurrences) == 1
    # Another player that starts is never switched to.
    read(monitor, "org.mpris.MediaPlayer2.b", track=song(7))
    assert profiles.current.track.title == "Song 1" and len(profiles.occurrences) == 1


def test_a_song_already_playing_begins_where_it_is_and_what_came_before_is_unheard(
    monitor, clock, profiles
):
    start(monitor, clock, song(1), position=95.0)
    assert len(profiles.occurrences) == 1  # the first reading is not a track change
    play(profiles, clock, 4.0)
    occurrence = profiles.current
    assert occurrence.start_offset == pytest.approx(95.02, abs=0.03) and occurrence.partial
    assert occurrence.timeline.ranges()[0][0] == pytest.approx(95.0, abs=0.26)
    assert occurrence.timeline.at(50.0) is None and occurrence.timeline.observed_s < 4.5
    assert occurrence.position == pytest.approx(99.0, abs=0.1)


def test_a_strong_track_change_ends_the_occurrence_and_begins_another(monitor, clock, profiles):
    key = start(monitor, clock, song(1))
    play(profiles, clock, 3.0, detected=0.3)
    monitor.properties(key, {"track": song(2)})
    first, second = profiles.occurrences
    assert first.complete and not second.complete and profiles.current is second
    assert first.track.title == "Song 1" and second.track.title == "Song 2"
    assert first.id != second.id and first.timeline.count > 0 and second.timeline.count == 0


def test_a_moderate_change_without_track_ids_begins_another(monitor, clock, profiles):
    key = start(monitor, clock, song(1, usable=False))
    play(profiles, clock, 2.0)
    monitor.properties(key, {"track": song(2, usable=False)})
    assert monitor.events[-1].evidence == "moderate"
    assert [o.track.title for o in profiles.occurrences] == ["Song 1", "Song 2"]


def test_a_change_that_arrives_in_pieces_is_one_occurrence(monitor, clock, profiles):
    key = start(monitor, clock, song(1))
    play(profiles, clock, 2.0)
    monitor.properties(key, {"track": song(3, title="Song 1")})  # the new ID first
    clock.advance(0.011)
    monitor.properties(key, {"track": song(3)})  # then the title
    monitor.properties(key, {"track": song(3, artists=("Other Artist",))})  # then the artist
    assert len(profiles.occurrences) == 2
    assert profiles.current.track.title == "Song 3" and profiles.current.track.artists == ("Other Artist",)
    # The title first and the ID just after: one occurrence too.
    answer(monitor, clock, key, 0.2)
    play(profiles, clock, 2.0)
    monitor.properties(key, {"track": song(3, title="Song 4", artists=("Other Artist",))})
    clock.advance(0.02)
    monitor.properties(key, {"track": song(4, artists=("Other Artist",))})
    assert len(profiles.occurrences) == 3 and profiles.current.track.track_id.endswith("/4")


def test_metadata_completed_or_sent_again_stays_in_the_occurrence(monitor, clock, profiles):
    key = start(monitor, clock, song(1, album=None, length=None))
    play(profiles, clock, 2.0)
    monitor.properties(key, {"track": song(1, album="Deluxe", length=240.0)})
    monitor.properties(key, {"track": song(1, album="Deluxe", length=240.0)})
    assert len(profiles.occurrences) == 1
    assert profiles.current.track.album == "Deluxe" and profiles.current.profile.duration == 240.0


def test_missing_metadata_and_unknown_length(monitor, clock, profiles):
    key = start(monitor, clock, Track(title="Only A Title", keys=("xesam:title",)))
    play(profiles, clock, 2.0)
    occurrence = profiles.current
    assert occurrence.track.artists == () and occurrence.profile.duration is None
    assert occurrence.profile.add(1000.0, 2000.0) is not None  # no length: no upper limit
    assert occurrence.as_dict()["track"]["length_s"] is None
    monitor.properties(key, {"track": Track()})  # the player reports no track
    assert profiles.current is None and occurrence.complete
    assert profiles.shape(0.4) == 0.4


def test_pause_freezes_and_resume_continues_in_the_same_occurrence(monitor, clock, profiles):
    key = start(monitor, clock, song(1), position=10.0)
    play(profiles, clock, 2.0)
    monitor.properties(key, {"status": "Paused"})
    heard = profiles.current.timeline.count
    assert play(profiles, clock, 5.0, detected=0.7) == [0.7] * 250  # paused: untouched, unfiled
    assert profiles.current.timeline.count == heard
    monitor.properties(key, {"status": "Playing"})
    answer(monitor, clock, key, 12.0)
    play(profiles, clock, 1.0)
    assert len(profiles.occurrences) == 1
    assert profiles.current.timeline.ranges() == [(10.0, pytest.approx(13.25, abs=0.26))]


def test_a_seek_moves_the_playhead_and_makes_no_occurrence(monitor, clock, profiles):
    key = start(monitor, clock, song(1), position=10.0)
    play(profiles, clock, 2.0)
    monitor.seeked(key, 120.0)
    play(profiles, clock, 2.0)
    monitor.seeked(key, 40.0)  # and back
    play(profiles, clock, 1.0)
    assert len(profiles.occurrences) == 1
    ranges = profiles.current.timeline.ranges()
    assert [round(start) for start, _ in ranges] == [10, 40, 120]  # each stretch kept, gaps empty
    assert profiles.current.position == pytest.approx(41.0, abs=0.1)


def test_a_return_to_the_start_is_a_possible_replay_until_the_person_says_so(
    monitor, clock, profiles
):
    key = start(monitor, clock, song(1), position=10.0)
    play(profiles, clock, 3.0)
    profiles.current.profile.add(11.0, 12.0)
    monitor.seeked(key, 0.1)  # weak evidence: no ID or metadata changed
    assert monitor.events[-1].evidence == "weak"
    assert len(profiles.occurrences) == 1 and profiles.current.possible_replay
    made = profiles.new_occurrence()
    first = profiles.occurrences[0]
    assert len(profiles.occurrences) == 2 and made.manual and not made.possible_replay
    assert first.complete and same_track(first.track, made.track) and first.id != made.id
    assert first.profile.sections and not made.profile.sections  # the first is not overwritten
    play(profiles, clock, 1.0)
    assert made.timeline.count > 0 and made.timeline is not first.timeline


def test_a_player_that_closes_and_returns_with_its_track_continues_the_occurrence(
    monitor, clock, profiles
):
    key = start(monitor, clock, song(2), position=40.0)
    play(profiles, clock, 2.0)
    monitor.vanished(key)
    occurrence = profiles.current
    assert occurrence.interrupted and not occurrence.complete
    assert play(profiles, clock, 1.0, detected=0.6) == [0.6] * 50  # nothing filed meanwhile
    clock.advance(4)
    read(monitor, key, status="Stopped", track=Track())  # as Spotify did: no track for a moment
    monitor.properties(key, {"track": song(2)})
    assert profiles.current is occurrence and not occurrence.interrupted
    assert len(profiles.occurrences) == 1 and monitor.selected == key
    # Returning with another track is another occurrence.
    monitor.vanished(key)
    read(monitor, key, status="Playing", track=song(3))
    assert len(profiles.occurrences) == 2 and occurrence.complete


def test_skips_natural_endings_and_the_same_song_again_each_get_their_own(monitor, clock, profiles):
    key = start(monitor, clock, song(1))
    for number in (2, 3, 2):  # next, next, previous: the second song twice
        play(profiles, clock, 2.0)
        monitor.properties(key, {"track": song(number)})
        answer(monitor, clock, key, 0.3)
    play(profiles, clock, 2.0)
    titles = [o.track.title for o in profiles.occurrences]
    assert titles == ["Song 1", "Song 2", "Song 3", "Song 2"]
    second, fourth = profiles.occurrences[1], profiles.occurrences[3]
    assert second.id != fourth.id and second.complete and not fourth.complete
    assert all(o.timeline.count > 0 for o in profiles.occurrences)


def test_nothing_is_filed_between_a_track_change_and_the_first_position_answer(
    monitor, clock, profiles
):
    """On real playback the estimate ran half a second ahead for a second after a song ended
    by itself. Until the player has answered for the new track, nothing is filed."""
    key = start(monitor, clock, song(1), position=200.0)
    play(profiles, clock, 1.0)
    monitor.properties(key, {"track": song(2)})  # metadata of the next song arrives
    assert profiles.position() is None
    assert play(profiles, clock, 0.6, detected=0.9) == [0.9] * 30
    second = profiles.current
    assert second.timeline.count == 0 and second.start_offset is None
    answer(monitor, clock, key, 0.1)  # the player says where it really is: 0.1 s, not 0.6 s
    play(profiles, clock, 1.0)
    assert second.start_offset == pytest.approx(0.12, abs=0.03)
    assert second.timeline.ranges()[0] == (0.0, pytest.approx(1.25, abs=0.26))
    assert profiles.occurrences[0].timeline.at(0.5) is None  # and nothing went to the old one


def test_selecting_another_source_ends_the_occurrence_and_follows_the_new_one(
    monitor, clock, profiles
):
    start(monitor, clock, song(1))
    play(profiles, clock, 1.0)
    other = "org.mpris.MediaPlayer2.b"
    read(monitor, other, track=song(9))
    monitor.select(other)
    assert [o.track.title for o in profiles.occurrences] == ["Song 1", "Song 9"]
    assert profiles.occurrences[0].complete and profiles.current.player == other
    monitor.select(None)
    assert profiles.current is None and len(profiles.occurrences) == 2


# -- the effective energy, live ------------------------------------------------------------------


def test_a_section_changes_the_effective_energy_only_inside_it(monitor, clock, profiles):
    start(monitor, clock, song(1), position=10.0)
    profile = profiles.current.profile
    profile.add(12.0, 14.0, intensity=0.9, transition="immediate")
    effective = play(profiles, clock, 6.0, detected=0.2)  # positions 10.02 .. 16
    assert effective[:95] == [0.2] * 95  # before the section: the detected energy itself
    assert effective[150] == pytest.approx(0.9) and effective[-1] == 0.2
    position, detected, custom, weight, last = profiles.last
    assert (detected, custom, weight, last) == (0.2, None, 0.0, 0.2)
    assert position == pytest.approx(16.0, abs=0.05)
    # The detected energy is what was filed, not the effective one.
    assert profiles.current.timeline.at(13.0) == pytest.approx(0.2)


def test_editing_applies_at_once_and_influence_zero_is_the_automatic_picture(monitor, clock, profiles):
    start(monitor, clock, song(1), position=10.0)
    profile = profiles.current.profile
    assert play(profiles, clock, 1.0, detected=0.3)[-1] == 0.3
    section = profile.add(0.0, 100.0, intensity=1.0, transition="immediate")  # added while it plays
    assert play(profiles, clock, 0.02, detected=0.3) == [pytest.approx(1.0)]
    profile.set(section.id, intensity=0.6)
    assert play(profiles, clock, 0.02, detected=0.3) == [pytest.approx(0.6)]
    profile.set_influence(0.5)
    assert play(profiles, clock, 0.02, detected=0.3) == [pytest.approx(0.45)]
    profile.set_influence(0.0)
    assert play(profiles, clock, 0.02, detected=0.3) == [0.3]
    profile.set_influence(1.0)
    profiles.enabled = False  # profiles kept, the picture automatic
    assert play(profiles, clock, 0.02, detected=0.3) == [0.3]
    assert profiles.last[2] == 0.6  # the custom target is still known


def test_editing_an_occurrence_that_is_over_does_not_touch_the_song_playing(monitor, clock, profiles):
    key = start(monitor, clock, song(1))
    play(profiles, clock, 1.0)
    monitor.properties(key, {"track": song(2)})
    answer(monitor, clock, key, 0.1)
    old = profiles.occurrences[0]
    old.profile.add(0.0, 200.0, intensity=1.0, transition="immediate")
    assert play(profiles, clock, 1.0, detected=0.25) == [0.25] * 50
    assert profiles.shape(0.25, replayed=True) == 0.25  # a replayed session is never shaped


def test_frames_are_placed_by_their_arrival_time_not_by_when_they_are_handled(monitor, clock):
    """The position a frame is filed under comes from the frame's own arrival time: handling
    frames late or in bunches (a slow display) gives the same result."""
    profiles = SongProfiles(monitor, frame_offset=lambda: 0.0)
    start(monitor, clock, song(1), position=10.0)
    profiles.current.profile.add(11.0, 13.0, intensity=1.0, transition="linear", transition_s=1.0)
    began = clock()
    arrivals = [began + step * HOP for step in range(1, 151)]
    clock.advance(1.5)  # the first half handled late, in one bunch
    late = [profiles.shape(0.2, arrival) for arrival in arrivals[:75]]
    clock.advance(1.5)
    late += [profiles.shape(0.2, arrival) for arrival in arrivals[75:]]
    values = list(profiles.current.timeline.values)
    other_monitor = MediaMonitor(clock=(other_clock := Clock()), wall=lambda: 1_700_000_000.0)
    other = SongProfiles(other_monitor, frame_offset=lambda: 0.0)
    start(other_monitor, other_clock, song(1), position=10.0)
    other.current.profile.add(11.0, 13.0, intensity=1.0, transition="linear", transition_s=1.0)
    prompt = []
    for arrival in arrivals:  # each handled as it arrives
        other_clock.t = arrival
        prompt.append(other.shape(0.2, arrival))
    assert late == pytest.approx(prompt)
    assert [v for v in values if not math.isnan(v)] == pytest.approx(
        [v for v in other.current.timeline.values if not math.isnan(v)]
    )


# -- the visual state ----------------------------------------------------------------------------


class Fixed:
    """A profile that asks for one energy, whatever was detected."""

    def __init__(self, energy):
        self.energy, self.seen = energy, []

    def shape(self, detected, arrival=None, replayed=False):
        self.seen.append(detected)
        return detected if self.energy is None else self.energy


def loud(time):
    return sound(time, level=-8.0, rhythmic_density=6.0, bands=(0.45, 0.3, 0.1, 0.07, 0.04, 0.03, 0.01))


def run(profiles, seconds=12.0, make=loud):
    state = VisualState()
    state.profiles = profiles
    for index in range(round(seconds / HOP)):
        state.consume(make(index * HOP), arrival=100.0 + index * HOP)
    return state


def test_without_a_profile_the_energy_states_are_exactly_as_before():
    plain = run(None)
    idle = run(Fixed(None))  # a profile that returns what it is given
    for state in (plain, idle):
        assert state.energy.energy == state.energy.detected
    assert plain.energy.summary() == idle.energy.summary()
    assert plain.energy.state == idle.energy.state >= 2  # evenly loud music, as measured
    # And stepping the states with no shaper at all is the same again.
    musical, energy = MusicalIntensity(), EnergyStates()
    for index in range(600):
        frame = loud(index * HOP)
        musical.step(frame)
        energy.step(frame, musical)
    assert energy.energy == pytest.approx(plain.energy.energy) and energy.state == plain.energy.state


def test_a_profile_moves_the_energy_states_and_nothing_that_was_measured():
    plain, quiet = run(None), run(Fixed(0.05))
    # What the picture follows: calm, by the profile.
    assert quiet.energy.energy == pytest.approx(0.05) and quiet.energy.state == 0
    assert plain.energy.state >= 2
    # What was measured: untouched, to the last digit.
    assert quiet.energy.detected == plain.energy.detected
    assert quiet.musical.value == plain.musical.value
    assert (quiet.musical.quiet, quiet.musical.loud) == (plain.musical.quiet, plain.musical.loud)
    assert quiet.character.summary() == plain.character.summary()
    assert quiet.latest == plain.latest and quiet.marked == plain.marked
    assert quiet.frames.since().tolist() == plain.frames.since().tolist()
    assert quiet.profiles.seen[-1] == plain.energy.detected  # the profile is shown the detected energy


def test_every_renderer_gets_the_effective_energy_through_the_one_response():
    """Renderers read one ``Response``; it is built from the energy states, which follow the
    effective energy. Nothing else carries a profile to a renderer."""
    plain, quiet, full = run(None), run(Fixed(0.05)), run(Fixed(0.95))
    character = CharacterResponse()

    def respond(state):
        return character.respond(BASELINE, 1.0, state.musical.value, state.energy, None)

    low, measured, high = respond(quiet), respond(plain), respond(full)
    assert low.state == 0 and high.state == 4
    assert low.energy == pytest.approx(0.05, abs=0.01) and high.energy == pytest.approx(0.95, abs=0.01)
    assert low.warp < measured.warp <= high.warp and low.glow < high.glow
    # Immediate reactions keep their place: the gains for an attack are still there in a calm
    # section (smaller, as in any calm passage), never zero, and events are not filtered.
    assert low.impact > 0.3 and low.motion > 0.3 and low.flash > 0.3


def test_instrument_events_arrive_the_same_with_and_without_a_profile():
    from test_character_renderers import activity

    def band(profiles):
        state = VisualState()
        state.profiles = profiles
        for index in range(400):
            time = index * HOP
            state.consume(loud(time), arrival=50.0 + time)
            state.consume(activity(time, "drums", level=0.7, attack=0.8 if index % 25 == 0 else 0.0))
        return state

    plain, quiet = band(None), band(Fixed(0.0))
    assert quiet.energy.state == 0 and plain.energy.state >= 2
    assert quiet.live.keys() == plain.live.keys() == {"drums"}
    np.testing.assert_array_equal(quiet.activity["drums"].since(), plain.activity["drums"].since())


def test_the_same_frames_give_the_same_energy_at_any_handling_rate(monitor, clock):
    """Effective energy is worked out per audio frame, from the frame's own time."""
    start(monitor, clock, song(1), position=0.0)
    began = clock()
    profiles = SongProfiles(monitor, frame_offset=lambda: began - 100.0)
    profiles.current.profile.add(2.0, 6.0, intensity=0.9, transition="smooth", transition_s=2.0)
    state = VisualState()
    state.profiles = profiles
    energies = []
    for index in range(400):
        if index % 7 == 0:  # the display handles frames in uneven bunches
            clock.advance(7 * HOP)
        state.consume(loud(index * HOP), arrival=100.0 + index * HOP)
        energies.append(state.energy.energy)
    assert max(abs(b - a) for a, b in zip(energies[60:], energies[61:], strict=False)) < 0.05
    assert energies[200] == pytest.approx(0.9, abs=0.01)  # 4 s in: well inside the section
    assert energies[399] == pytest.approx(state.energy.detected)  # 8 s: past it
