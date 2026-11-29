"""The Song Profile window and its place in the application, with offscreen Qt and a media
monitor fed by hand: no D-Bus, no player, no audio hardware."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from test_media_model import Clock, answer, read, song

from gmv.app.song_profile import GUTTER, SongProfileWindow, clock_text
from gmv.media.monitor import MediaMonitor
from gmv.media.service import MediaService
from gmv.profiles.manager import SongProfiles

KEY = "org.mpris.MediaPlayer2.a"


@pytest.fixture(scope="module")
def app():
    from gmv.app.window import application

    return application()


@pytest.fixture
def editor(app):
    clock = Clock()
    monitor = MediaMonitor(clock=clock, wall=lambda: 1_700_000_000.0)
    service = MediaService(monitor, opener=lambda: (None, ""))
    profiles = SongProfiles(monitor, wall=lambda: 1_700_000_000.0)
    window = SongProfileWindow(profiles, service)
    window.resize(1180, 720)
    window.show()
    yield window, profiles, monitor, clock
    window.close()
    window.deleteLater()


def playing(monitor, clock, profiles, track=None, position=10.0, seconds=4.0):
    read(monitor, KEY, track=track or song(1), position=position)
    monitor.select(KEY)
    answer(monitor, clock, KEY, position)
    for _ in range(round(seconds / 0.02)):
        clock.advance(0.02)
        profiles.shape(0.4)


def drag(view, start_s, end_s, lane=1):
    y = int(view.lanes()[lane].center().y())
    begin, finish = QPoint(int(view.x_of(start_s)), y), QPoint(int(view.x_of(end_s)), y)
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=begin)
    QTest.mouseMove(view, QPoint((begin.x() + finish.x()) // 2, y))
    QTest.mouseMove(view, finish)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=finish)


def test_with_nothing_selected_it_says_what_to_do(editor):
    window, profiles, monitor, clock = editor
    window.refresh()
    assert window.song.text() == "No song yet" and "Media source" in window.artist.text()
    assert window.sources.count() == 1 and not window.label.isEnabled()
    read(monitor, KEY, track=song(1))
    window.refresh()
    assert window.sources.count() == 2 and profiles.current is None  # listed, never chosen for you
    # Choosing the player here is the person's selection, the same one the diagnostic shows.
    window.sources.setCurrentIndex(1)
    window.choose_source()
    assert monitor.selected == KEY and profiles.current is not None


def test_the_song_its_position_and_its_timeline_are_shown(editor):
    window, profiles, monitor, clock = editor
    playing(monitor, clock, profiles, position=95.0)
    window.refresh()
    assert window.song.text() == "Song 1" and "Example Artist" in window.artist.text()
    assert "Example Album" in window.artist.text()
    assert "1:39" in window.facts.text() and "3:20" in window.facts.text()  # position / length
    assert "Playing" in window.facts.text() and "GMV came in at 1:35" in window.hint.text()
    assert window.timeline.playhead == pytest.approx(99.0, abs=0.1)
    assert window.timeline.extent() == 200.0
    assert "detected 40%" in window.now.text() and "custom none" in window.now.text()
    assert not window.grab().toImage().isNull()
    # Paused: the playhead stays.
    monitor.properties(KEY, {"status": "Paused"})
    clock.advance(5)
    window.refresh()
    assert window.timeline.playhead == pytest.approx(99.0, abs=0.1) and "Paused" in window.facts.text()


def test_a_section_is_drawn_selected_edited_and_removed_with_the_mouse_and_the_panel(editor):
    window, profiles, monitor, clock = editor
    playing(monitor, clock, profiles)
    window.refresh()
    view, profile = window.timeline, profiles.current.profile
    drag(view, 40.0, 70.0)
    assert len(profile.sections) == 1
    section = profile.sections[0]
    assert section.start == pytest.approx(40.0, abs=0.5) and section.end == pytest.approx(70.0, abs=0.5)
    assert view.section == section.id and window.label.isEnabled()
    assert "Section 0:4" in window.section_title.text()
    # The panel: intensity, label, transition, exact bounds.
    window.intensity_box.setValue(85)
    assert profile.get(section.id).intensity == pytest.approx(0.85)
    window.label.setText("chorus")
    window.set_label()
    window.transition.setCurrentIndex(window.transition.findData("immediate"))
    window.set_transition()
    window.start.setValue(42.5)
    window.end.setValue(66.0)
    window.set_bounds()
    found = profile.get(section.id)
    assert (found.label, found.transition, found.start, found.end) == ("chorus", "immediate", 42.5, 66.0)
    # Moving it and resizing it with the mouse.
    drag(view, 50.0, 70.0)
    assert profile.get(section.id).start == pytest.approx(62.5, abs=0.6)
    assert profile.get(section.id).length == pytest.approx(23.5, abs=0.01)
    drag(view, profile.get(section.id).end, 120.0)
    assert profile.get(section.id).end == pytest.approx(120.0, abs=0.6)
    # A second one cannot overlap the first.
    drag(view, 130.0, 100.0)
    assert len(profile.sections) == 2 and profile.sections[1].start >= profile.sections[0].end
    # Reset to automatic keeps the place; delete removes it.
    view.select(section.id)
    window.reset_section()
    assert profile.get(section.id).intensity is None and "automatic" in window.section_title.text()
    window.delete_section()
    assert profile.get(section.id) is None and view.section is None
    assert window.grab().toImage().isNull() is False


def test_split_at_the_playhead_merge_undo_and_redo(editor):
    window, profiles, monitor, clock = editor
    playing(monitor, clock, profiles, position=50.0, seconds=2.0)
    window.refresh()
    profile = profiles.current.profile
    drag(window.timeline, 30.0, 90.0)
    first = profile.sections[0].id
    window.refresh()
    assert window.split.isEnabled()
    window.split_section()
    assert [round(s.start) for s in profile.sections] == [30, 52]
    window.timeline.select(first)
    window.merge_section()
    assert len(profile.sections) == 1 and profile.sections[0].end == pytest.approx(90.0, abs=0.5)
    window.undo()
    assert len(profile.sections) == 2
    window.undo()
    assert len(profile.sections) == 1
    window.undo()
    assert profile.sections == [] and not window.undo_button.isEnabled()
    window.redo()
    assert len(profile.sections) == 1 and window.redo_button.isEnabled()


def test_influence_and_the_switch_apply_to_the_song_that_plays(editor):
    window, profiles, monitor, clock = editor
    playing(monitor, clock, profiles, position=10.0, seconds=1.0)
    window.refresh()
    profile = profiles.current.profile
    profile.add(0.0, 200.0, intensity=1.0, transition="immediate")
    clock.advance(0.02)
    assert profiles.shape(0.4) == pytest.approx(1.0)
    window.influence.setValue(50)
    clock.advance(0.02)
    assert profile.influence == 0.5 and profiles.shape(0.4) == pytest.approx(0.7)
    assert window.influence_text.text() == "50%"
    window.enabled.setChecked(False)
    clock.advance(0.02)
    assert profiles.shape(0.4) == 0.4
    window.enabled.setChecked(True)
    window.refresh()
    assert "effective" in window.now.text()


def test_a_new_track_is_followed_and_the_old_playback_stays_available(editor):
    window, profiles, monitor, clock = editor
    playing(monitor, clock, profiles)
    window.refresh()
    profiles.current.profile.add(20.0, 40.0, intensity=0.9)
    monitor.properties(KEY, {"track": song(2)})
    answer(monitor, clock, KEY, 0.2)
    window.refresh()
    assert window.song.text() == "Song 2" and window.occurrences.count() == 2
    assert "playing now" in window.occurrences.itemText(0) and "over" in window.occurrences.itemText(1)
    # Looking at the one that is over: its sections are there, and editing it is harmless.
    window.occurrences.setCurrentIndex(1)
    window.choose_occurrence()
    assert window.song.text() == "Song 1" and window.timeline.playhead is None
    assert "over" in window.hint.text() and len(window.profile.sections) == 1
    window.timeline.select(window.profile.sections[0].id)
    window.intensity_box.setValue(100)
    clock.advance(0.02)
    assert profiles.shape(0.3) == 0.3
    # It stays on the one chosen while another song goes on playing.
    window.refresh()
    assert window.song.text() == "Song 1"
    window.occurrences.setCurrentIndex(0)
    window.choose_occurrence()
    assert window.song.text() == "Song 2" and window.follow


def test_a_possible_replay_is_said_and_new_occurrence_starts_one(editor):
    window, profiles, monitor, clock = editor
    playing(monitor, clock, profiles, position=60.0)
    monitor.seeked(KEY, 0.1)
    window.refresh()
    assert "New occurrence" in window.hint.text() and window.new_button.isEnabled()
    window.new_occurrence()
    assert len(profiles.occurrences) == 2 and profiles.current.manual
    assert window.viewed is profiles.current and window.occurrences.count() == 2


def test_unknown_length_gives_a_timeline_that_grows(editor):
    from gmv.media.model import Track

    window, profiles, monitor, clock = editor
    playing(monitor, clock, profiles, track=Track(title="Live stream", keys=("xesam:title",)), position=0.0)
    window.refresh()
    assert "length unknown" in window.facts.text() and window.timeline.extent() == 60.0
    monitor.seeked(KEY, 400.0)
    clock.advance(0.02)
    profiles.shape(0.4)
    window.refresh()
    assert window.timeline.extent() >= 430.0
    assert clock_text(None) == "–:––" and clock_text(75.25) == "1:15.2" and GUTTER > 0


def test_closing_and_reopening_keeps_everything(editor):
    window, profiles, monitor, clock = editor
    playing(monitor, clock, profiles)
    profiles.current.profile.add(20.0, 40.0)
    window.close()
    assert not window.timer.isActive()
    for _ in range(50):  # the song goes on while the window is closed
        clock.advance(0.02)
        profiles.shape(0.4)
    window.show()
    window.refresh()
    assert window.timer.isActive() and window.song.text() == "Song 1"
    assert len(window.profile.sections) == 1 and profiles.current.timeline.observed_s >= 4.5


def test_the_application_has_one_media_service_for_the_editor_and_the_diagnostic(app, tmp_path):
    from gmv.app.window import MainWindow

    main = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    main.view.timer.stop()
    main.poller.stop()
    main.show()
    try:
        assert main.view.state.profiles is main.song_profiles
        assert not main.media.started  # nothing is read until one of the two is opened
        main.profile_button.click()
        assert main.profile_window.isVisible() and main.media.started
        assert main.profile_window.monitor is main.media.monitor
        main.show_media_sessions()
        assert main.media_window.monitor is main.media.monitor is main.song_profiles.monitor
        # A selection made in one is the selection of the other.
        read(main.media.monitor, KEY, track=song(1))
        main.media.monitor.select(KEY)
        main.profile_window.refresh()
        assert main.profile_window.sources.currentData() == KEY
        assert main.song_profiles.current is not None
        # Closing and reopening the editor leaves the profiles and the visualizer alone.
        main.profile_window.close()
        QTest.keyClick(main, Qt.Key.Key_P)
        assert main.profile_window.isVisible() and len(main.song_profiles.occurrences) == 1
    finally:
        main.close()
    assert main.profile_window is None and main.media_window is None
    assert main.view.state.profiles is None
