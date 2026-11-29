"""The media-session diagnostic's platform-neutral parts: track-change evidence, the position
clock, the monitor's events, statistics and selection, and the report. A clock of the test's
own drives everything; no D-Bus, no player, no audio."""

import json
import random
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from gmv import host, paths
from gmv.media import open_backend, report
from gmv.media.model import MODERATE, STRONG, UNAVAILABLE, PositionClock, Track, classify
from gmv.media.monitor import JUMP_S, STALE_S, MediaMonitor, seconds


class Clock:
    def __init__(self, start=1000.0):
        self.t = start

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds
        return self.t


def song(
    number=1,
    title=None,
    artists=("Example Artist",),
    album="Example Album",
    usable=True,
    length=200.0,
):
    return Track(
        title=title if title is not None else f"Song {number}",
        artists=tuple(artists),
        album=album,
        track_id=f"/org/example/track/{number}" if usable else None,
        track_id_usable=usable,
        length=length,
        keys=("mpris:trackid", "xesam:title", "xesam:artist", "xesam:album", "mpris:length"),
    )


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def monitor(clock):
    return MediaMonitor(clock=clock, wall=lambda: 1_700_000_000.0)


def read(
    monitor,
    key="org.mpris.MediaPlayer2.a",
    status="Playing",
    track=None,
    position=0.0,
    rate=1.0,
    missing=(),
):
    monitor.appeared(key)
    monitor.properties(
        key,
        {
            "status": status,
            "track": song() if track is None else track,
            "position": position,
            "rate": rate,
            "capabilities": {"CanSeek": True, "CanGoNext": True},
            "missing": missing,
        },
        origin="query",
    )
    return monitor.players[key]


def answer(monitor, clock, key, position, latency=0.0004):
    """A position query and its answer; ``position`` is the player's position halfway."""
    sent = clock()
    monitor.query_sent(key, sent)
    clock.advance(latency)
    monitor.position(key, position, sent, clock())


def kinds(monitor):
    return [event.kind for event in monitor.events]


# -- evidence ------------------------------------------------------------------------------------


def test_a_changed_track_id_is_strong_evidence():
    change = classify(song(1), song(2))
    assert (change.kind, change.evidence) == ("track", STRONG)
    assert "track ID" in change.fields


def test_without_a_usable_track_id_a_new_title_is_moderate_evidence():
    change = classify(song(1, usable=False), song(2, usable=False))
    assert (change.kind, change.evidence) == ("track", MODERATE)


def test_a_track_id_that_stays_while_the_title_changes_is_moderate_and_flagged():
    before, after = song(1), Track(**{**song(1).__dict__, "title": "Another Song"})
    change = classify(before, after)
    assert (change.kind, change.evidence, change.id_unreliable) == ("track", MODERATE, True)


def test_metadata_completed_for_the_same_track_is_not_a_track_change():
    # The album and length arrive late, then the track ID: the same track throughout.
    partial = song(1, album=None, length=None, usable=False)
    assert classify(partial, song(1, usable=False)).kind == "updated"
    assert classify(song(1, usable=False), song(1)).kind == "updated"
    assert classify(song(1), song(1, album="Deluxe Edition")).kind == "updated"


def test_repeats_case_and_spacing_and_first_metadata_are_not_changes():
    assert classify(None, song(1)).kind == "initial"
    assert classify(song(1), song(1)).kind == "unchanged"
    assert classify(song(1, title="Song  One"), song(1, title=" song one")).kind == "unchanged"


def test_a_track_appearing_and_disappearing():
    assert classify(Track(), song(1)).evidence == STRONG
    assert classify(Track(), song(1, usable=False)).evidence == MODERATE
    assert classify(song(1), Track()).kind == "cleared"
    assert classify(song(1, usable=False), song(1, usable=False, album="Other")).evidence is None


def test_missing_fields_read_unavailable():
    assert Track().label() == UNAVAILABLE
    assert Track().describe() == "no current track"
    assert Track(title="Only A Title").describe().endswith(f"[ID {UNAVAILABLE}]")
    assert seconds(None) == UNAVAILABLE
    assert seconds(75.25) == "1:15.2"


# -- the position clock ----------------------------------------------------------------------------


def test_position_clock_runs_pauses_resumes_and_stays_in_bounds():
    clock = PositionClock()
    assert clock.estimate(0.0) is None
    clock.set(10.0, 100.0)
    clock.set_running(True, 100.0)
    assert clock.estimate(102.5) == pytest.approx(12.5)
    clock.set_running(False, 103.0)
    assert clock.estimate(200.0) == pytest.approx(13.0)
    clock.set_running(True, 200.0)
    clock.set_rate(2.0, 201.0)
    assert clock.estimate(202.0) == pytest.approx(16.0)
    clock.set_length(20.0)
    assert clock.estimate(1000.0) == 20.0
    clock.set(-3.0, 1000.0)
    assert clock.estimate(1000.0) == 0.0


# -- the monitor -------------------------------------------------------------------------------------


def test_discovery_first_reading_and_status_changes_are_logged_with_before_and_after(
    monitor, clock
):
    read(monitor, status="Stopped", missing=("Rate",))
    assert kinds(monitor) == ["discovered", "first_read"]
    assert "not provided: Rate" in monitor.events[-1].note
    player = monitor.players["org.mpris.MediaPlayer2.a"]
    for status in ("Playing", "Paused", "Playing", "Stopped"):
        clock.advance(1)
        monitor.properties(player.key, {"status": status})
    assert kinds(monitor)[2:] == ["started", "paused", "resumed", "stopped"]
    assert (monitor.events[3].before, monitor.events[3].after) == ("Playing", "Paused")


def test_track_changes_metadata_updates_and_repeats(monitor, clock):
    key = read(monitor).key
    clock.advance(30)
    monitor.properties(key, {"track": song(2)})
    monitor.properties(key, {"track": song(2)})
    monitor.properties(key, {"track": song(2, album="Deluxe Edition")})
    monitor.properties(key, {"track": song(3, usable=False)})
    monitor.properties(key, {"track": Track()})
    assert kinds(monitor)[2:] == [
        "track_id",
        "metadata_repeat",
        "metadata",
        "track_change",
        "no_track",
    ]
    assert monitor.events[2].evidence == STRONG and monitor.events[5].evidence == MODERATE
    assert "Song 1" in monitor.events[2].before and "Song 2" in monitor.events[2].after
    assert monitor.evidence_counts() == {"strong": 1, "moderate": 1, "weak": 0}
    player = monitor.players[key]
    assert player.metadata_updates == 6 and player.id_usable_updates == 4
    # A track change starts the position again.
    assert monitor.estimate(key)[0] == pytest.approx(0.0)


def test_metadata_that_arrives_after_playback_starts(monitor, clock):
    key = read(monitor, status="Playing", track=Track()).key
    clock.advance(0.3)
    monitor.properties(key, {"track": song(1)})
    assert monitor.events[-1].kind == "track_id"
    assert "a track ID appeared" in monitor.events[-1].note


def test_a_track_change_sent_in_pieces_is_counted_once(monitor, clock):
    key = read(monitor).key
    clock.advance(30)
    # A browser's pattern on real playback: the new ID first, then title, then artist.
    monitor.properties(key, {"track": song(3, title="Song 1")})
    clock.advance(0.011)
    monitor.properties(key, {"track": song(3)})
    monitor.properties(key, {"track": song(3, artists=("Other Artist",))})
    assert kinds(monitor)[-3:] == ["track_id", "late_details", "late_details"]
    assert "not a new track" in monitor.events[-1].note
    assert monitor.evidence_counts() == {"strong": 1, "moderate": 0, "weak": 0}
    assert monitor.players[key].id_unreliable == 0
    # Skipping again at once is a new track all the same: its ID is new.
    clock.advance(0.3)
    monitor.properties(key, {"track": song(4)})
    assert kinds(monitor)[-1] == "track_id"
    # After the settling time, a new title under the same ID is a change of its own.
    clock.advance(5)
    monitor.properties(key, {"track": song(4, title="Renamed")})
    assert kinds(monitor)[-1] == "track_change"
    assert monitor.evidence_counts() == {"strong": 2, "moderate": 1, "weak": 0}


def test_a_title_followed_by_its_track_id_is_one_strong_change(monitor, clock):
    key = read(monitor).key
    clock.advance(30)
    monitor.properties(key, {"track": song(1, title="Song 2")})  # the old ID, a new title
    clock.advance(0.02)
    monitor.properties(key, {"track": song(2)})  # and the new ID just after
    assert kinds(monitor)[-2:] == ["track_change", "track_id"]
    assert "counted once" in monitor.events[-1].note
    assert monitor.evidence_counts() == {"strong": 1, "moderate": 0, "weak": 0}
    player = monitor.players[key]
    assert player.evidence[MODERATE] == 0 and player.evidence[STRONG] == 1
    assert player.id_unreliable == 0


def test_without_track_ids_a_title_and_artist_sent_apart_are_one_change(monitor, clock):
    key = read(monitor, track=song(1, usable=False)).key
    clock.advance(30)
    monitor.properties(key, {"track": song(2, usable=False)})
    clock.advance(0.05)
    monitor.properties(key, {"track": song(2, usable=False, artists=("Someone Else",))})
    assert kinds(monitor)[-2:] == ["track_change", "late_details"]
    assert monitor.evidence_counts()["moderate"] == 1
    # After "no current track", what comes next is a track of its own, however soon.
    monitor.properties(key, {"track": Track()})
    clock.advance(0.05)
    monitor.properties(key, {"track": song(3, usable=False)})
    assert kinds(monitor)[-2:] == ["no_track", "track_change"]
    assert monitor.evidence_counts()["moderate"] == 2


def test_a_player_that_reopens_with_the_track_it_had_is_not_a_track_change(monitor, clock):
    # As Spotify did on real playback: closed, reopened saying "no track", then the same track.
    key = read(monitor, track=song(2)).key
    monitor.vanished(key)
    clock.advance(4)
    read(monitor, key, status="Stopped", track=Track())
    clock.advance(0.24)
    monitor.properties(key, {"track": song(2)})
    assert kinds(monitor)[-1] == "metadata" and "not a track change" in monitor.events[-1].note
    assert monitor.evidence_counts() == {"strong": 0, "moderate": 0, "weak": 0}
    # The next track is a change as always.
    clock.advance(6)
    monitor.properties(key, {"track": song(3)})
    assert kinds(monitor)[-1] == "track_id" and monitor.evidence_counts()["strong"] == 1
    # Reopening with another track is a track appearing, and stays strong evidence.
    monitor.vanished(key)
    read(monitor, key, status="Stopped", track=Track())
    monitor.properties(key, {"track": song(4)})
    assert kinds(monitor)[-1] == "track_id" and monitor.evidence_counts()["strong"] == 2
    # Only the first track after reopening is compared with the one before closing.
    monitor.properties(key, {"track": Track()})
    monitor.properties(key, {"track": song(3)})
    assert kinds(monitor)[-1] == "track_id"


def test_small_seeked_signals_correct_the_clock_without_being_logged_as_seeks(monitor, clock):
    key = read(monitor, position=10.0).key
    monitor.select(key)
    clock.advance(5)
    monitor.seeked(key, 15.1)  # where it already was, give or take: Spotify's habit
    assert "seek" not in kinds(monitor)
    assert monitor.estimate(key)[0] == pytest.approx(15.1)
    clock.advance(1)
    monitor.seeked(key, 40.0)  # a real one
    assert kinds(monitor)[-1] == "seek"
    stats = monitor.statistics()
    assert stats["seeks_signalled"] == 2 and stats["small_seeks_not_logged"] == 1


def test_selection_is_manual_and_never_switches_when_another_player_starts(monitor, clock):
    a = read(monitor, key="org.mpris.MediaPlayer2.a", status="Paused").key
    assert monitor.selected is None  # even a single player is not chosen for the person
    monitor.select(a)
    b = read(monitor, key="org.mpris.MediaPlayer2.b", status="Paused").key
    clock.advance(1)
    monitor.properties(b, {"status": "Playing"})
    assert monitor.selected == a
    monitor.properties(a, {"status": "Playing"})
    assert monitor.selected == a
    assert kinds(monitor).count("ambiguous") == 1
    assert "Several players are playing" in monitor.ambiguity()
    assert "as you chose" in monitor.ambiguity()
    monitor.select(b)
    assert monitor.selected == b
    assert [s["after"] for s in monitor.selections] == [a, b]
    monitor.properties(a, {"status": "Paused"})
    assert monitor.ambiguity() == ""


def test_a_player_that_disappears_and_returns(monitor, clock):
    key = read(monitor).key
    monitor.select(key)
    clock.advance(5)
    monitor.vanished(key)
    player = monitor.players[key]
    assert not player.present and player.status_text() == "Disconnected"
    assert "stays selected" in monitor.events[-1].note
    assert monitor.poll_targets() == []
    clock.advance(5)
    read(monitor, key=key, track=song(7))
    assert monitor.selected == key
    assert kinds(monitor)[-2:] == ["reconnected", "first_read"]
    assert player.appearances == 2 and player.disappearances == 1
    # A new appearance is a fresh reading, not evidence of a track change.
    assert monitor.evidence_counts()["strong"] == 0


def test_steady_progress_is_never_taken_for_a_change_and_drift_stays_bounded(monitor, clock):
    """A player whose clock runs 1% fast, asked once a second for ten minutes: every answer
    resynchronizes, so the estimate is never more than about 10 ms off, where without
    resynchronization it would end 6 s off."""
    key = read(monitor, position=0.0, track=song(length=900.0)).key
    monitor.select(key)
    start, worst = clock(), 0.0
    shaker = random.Random(3)
    for _ in range(600):
        for _ in range(4):  # look at the estimate between answers too
            clock.advance(0.25 - 0.0001)
            true = (clock() - start) * 1.01
            worst = max(worst, abs(monitor.estimate(key)[0] - true))
        latency = shaker.uniform(0.0002, 0.003)
        sent = clock()
        monitor.query_sent(key, sent)
        clock.advance(latency)
        monitor.position(key, (sent + latency / 2 - start) * 1.01, sent, clock())
    player = monitor.players[key]
    assert player.replies == 600 and player.resyncs == 600
    assert worst < 0.011
    assert player.max_drift_ms < 11
    assert not {"seek", "position_reset", "track_id", "track_change", "resync"} & set(
        kinds(monitor)
    )
    assert monitor.evidence_counts() == {"strong": 0, "moderate": 0, "weak": 0}


def test_pause_and_resume_keep_the_estimate(monitor, clock):
    key = read(monitor, position=40.0).key
    answer(monitor, clock, key, 40.0)
    clock.advance(10)
    monitor.properties(key, {"status": "Paused"})
    clock.advance(60)
    assert monitor.estimate(key)[0] == pytest.approx(50.0, abs=0.01)
    monitor.properties(key, {"status": "Playing"})
    clock.advance(5)
    answer(monitor, clock, key, 55.0)
    assert monitor.players[key].last_drift == pytest.approx(0.0, abs=0.01)
    assert "seek" not in kinds(monitor)


def test_a_seek_without_a_signal_is_found_by_the_next_query(monitor, clock):
    key = read(monitor).key
    answer(monitor, clock, key, 0.0)
    clock.advance(1)
    answer(monitor, clock, key, 31.0)
    event = monitor.events[-1]
    assert event.kind == "seek" and "no Seeked signal" in event.note and event.evidence is None
    assert monitor.players[key].seeks_found == 1


def test_a_return_to_the_start_without_new_metadata_is_weak_evidence(monitor, clock):
    key = read(monitor, position=100.0).key
    answer(monitor, clock, key, 100.0)
    clock.advance(1)
    answer(monitor, clock, key, 0.4)
    assert monitor.events[-1].kind == "position_reset"
    assert monitor.evidence_counts()["weak"] == 1


def test_seeked_signals_and_a_seek_to_the_start(monitor, clock):
    key = read(monitor, position=100.0).key
    clock.advance(1)
    monitor.seeked(key, 150.0)
    assert monitor.events[-1].kind == "seek" and monitor.events[-1].note == "Seeked signal"
    assert monitor.estimate(key)[0] == pytest.approx(150.0)
    monitor.seeked(key, 0.0)
    assert kinds(monitor)[-2:] == ["seek", "position_reset"]
    assert monitor.players[key].seeks_signalled == 2


def test_an_answer_overtaken_by_an_event_is_not_used(monitor, clock):
    key = read(monitor, position=10.0).key
    sent = clock()
    monitor.query_sent(key, sent)
    clock.advance(0.001)
    monitor.seeked(key, 90.0)  # arrives while the question is on its way
    clock.advance(0.001)
    monitor.position(key, 10.0, sent, clock())
    player = monitor.players[key]
    assert player.discarded == 1
    assert monitor.estimate(key)[0] == pytest.approx(90.0, abs=0.01)


def test_the_first_answer_after_a_late_track_change_is_not_a_seek(monitor, clock):
    key = read(monitor).key
    answer(monitor, clock, key, 0.0)
    clock.advance(100)
    monitor.properties(key, {"track": song(2)})  # announced 2.5 s into the new track
    answer(monitor, clock, key, 2.5)
    assert (
        monitor.events[-1].kind == "resync" and "first position answer" in monitor.events[-1].note
    )
    assert "seek" not in kinds(monitor)


def test_a_position_that_does_not_advance_while_playing_is_flagged_once(monitor, clock):
    key = read(monitor).key
    for _ in range(6):
        clock.advance(1)
        answer(monitor, clock, key, 0.0)
    assert kinds(monitor).count("position_stuck") == 1
    # A position that does not move is not a return to the start, again and again.
    assert "position_reset" not in kinds(monitor) and monitor.evidence_counts()["weak"] == 0


def test_estimate_is_stale_without_answers_and_failures_are_kept(monitor, clock):
    key = read(monitor).key
    answer(monitor, clock, key, 0.0)
    clock.advance(STALE_S + 1)
    assert monitor.estimate(key)[1] is True
    monitor.failure(key, "Position", "org.freedesktop.DBus.Error.NotSupported: no")
    assert monitor.players[key].failures["Position"] == 1
    assert monitor.errors[-1]["where"] == "Position" and monitor.events[-1].kind == "error"


def test_listeners_see_every_event_and_the_log_is_bounded(clock):
    monitor = MediaMonitor(clock=clock, log_size=5)
    seen = []
    monitor.listeners.append(seen.append)
    for index in range(4):
        read(monitor, key=f"org.mpris.MediaPlayer2.p{index}", status="Paused")
    assert len(seen) == 8 and len(monitor.events) == 5 and monitor.total_events == 8


def test_jump_threshold_is_above_normal_query_jitter():
    assert JUMP_S >= 1.0


# -- the report --------------------------------------------------------------------------------------


def test_report_has_every_section_and_is_written_as_readable_json(monitor, clock, tmp_path):
    key = read(monitor, track=Track(title="Only A Title", keys=("xesam:title",))).key
    monitor.select(key)
    answer(monitor, clock, key, 0.0)
    monitor.properties(key, {"track": song(2)})
    monitor.seeked(key, 30.0)
    monitor.failure(key, "Position", "org.freedesktop.DBus.Error.Timeout: late")
    monitor.vanished(key)
    capture = {"source": "System audio", "state": "running", "level_dbfs": -20.0}
    built = report.build(monitor, capture=capture, backend_name="test backend")
    for section in ("system", "summary", "players", "events", "polling", "errors", "privacy",
                    "selected_source", "selection_history", "track_change_evidence", "capture_at_export"):  # fmt: skip
        assert section in built
    assert built["selected_source"] == key
    player = built["players"][0]
    assert player["metadata"]["track_id_usable"] == "1 of 2"
    assert player["metadata"]["field_availability"]["album"] == "1 of 2"
    assert player["disappearances"] == 1
    # From a title without a track ID to another title with one: moderate, not strong.
    assert built["track_change_evidence"] == {"strong": 0, "moderate": 1, "weak": 0}
    assert {e["kind"] for e in built["events"]} >= {
        "discovered",
        "track_change",
        "seek",
        "disconnected",
        "error",
    }
    assert set(built["system"]) >= {
        "system",
        "python",
        "pyside6",
        "qt",
        "gmv",
        "media_session_backend",
    }
    assert not {"hostname", "host", "user", "username"} & set(built["system"])
    path = report.write(built, tmp_path)
    assert path.parent == tmp_path and path.name.startswith("media-session-")
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == report.FORMAT
    assert report.write(built, tmp_path) != path  # never overwrites


def test_reports_are_kept_outside_any_repository_on_linux(linux):
    folder = paths.media_reports_folder()
    assert folder == linux / ".local/share/GranularMusicVisualizer/media-session-reports"
    assert paths.REPOSITORY not in folder.parents


def test_reports_from_a_windows_checkout_go_to_the_ignored_evidence_folder(windows):
    folder = paths.media_reports_folder()
    assert folder == paths.REPOSITORY / "local-evidence" / "media-session"
    ignored = (paths.REPOSITORY / ".gitignore").read_text(encoding="utf-8").split()
    assert "local-evidence/" in ignored


def test_only_linux_has_a_media_session_backend(windows):
    assert host.media_sessions() is None
    backend, problem = open_backend()
    assert backend is None and "not available on Windows" in problem


def test_tests_never_read_the_real_session_bus(linux):
    pytest.importorskip("PySide6.QtDBus")
    from gmv.media.mpris import session_connection

    assert host.media_sessions() == "mpris"
    assert session_connection() == (None, "Media sessions are switched off (GMV_MEDIA_BUS=off).")
    assert open_backend()[0] is None


# -- what GMV captures ---------------------------------------------------------------------------------


def test_capture_summary_reads_the_engine_without_changing_it(tmp_path):
    from gmv.app.controller import SessionController, Settings

    controller = SessionController(tmp_path)
    pending = Settings(source="file", file=str(tmp_path / "song.wav"))
    stopped = controller.capture_summary(pending)
    assert (stopped["state"], stopped["live"], stopped["level_dbfs"]) == ("stopped", False, None)
    assert stopped["source"] == "song.wav"
    frame = SimpleNamespace(
        short_term_loudness_dbfs=-18.04, silence=False, sample_rate=48000, channels=2
    )
    controller.engine = SimpleNamespace(done=threading.Event(), state="running", detail="Capturing",
                                        latest=frame, error=None)  # fmt: skip
    controller.settings = Settings(source="system")
    running = controller.capture_summary(pending)
    assert running == {
        "source": "Default system output",
        "state": "running",
        "detail": "Capturing",
        "live": True,
        "level_dbfs": -18.0,
        "silent": False,
        "format": "48000 Hz, 2 channels",
    }
    assert Path(tmp_path).exists()
