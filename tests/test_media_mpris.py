"""The MPRIS backend against stand-in players on a private D-Bus bus (``tests/fake_mpris.py``).

These are stand-in integration tests: a real ``dbus-daemon``, real QtDBus on both ends and
the real backend and monitor, but players of the test's own. No test touches the session
bus or a real player."""

import json
from pathlib import Path

import pytest
import shiboken6
from fake_mpris import (
    FakePlayer,
    PrivateBus,
    available,
    deferred_deletes,
    metadata,
    settle,
    wait_for,
)

pytestmark = pytest.mark.skipif(bool(available()), reason=available() or "available")

from gmv.media.model import STRONG, UNAVAILABLE  # noqa: E402
from gmv.media.monitor import MediaMonitor  # noqa: E402

SPOTIFY_LIKE = "org.mpris.MediaPlayer2.fakespotify"


@pytest.fixture
def bus(app):
    private = PrivateBus()
    yield private
    private.close()


@pytest.fixture
def media(bus):
    from gmv.media.mpris import MprisBackend

    backend = MprisBackend(bus.connect("gmv-media"), poll_s=0.2)
    monitor = MediaMonitor()
    started = []

    def start():
        backend.start(monitor)
        started.append(True)
        return backend, monitor

    yield start
    if started:
        backend.stop()


def kinds(monitor, key=None):
    return [e.kind for e in monitor.events if key is None or e.player == key]


def event(monitor, kind, key=None):
    return wait_for(
        lambda: next(
            (e for e in monitor.events if e.kind == kind and (key is None or e.player == key)), None
        )
    )


def test_players_running_before_gmv_are_discovered_with_their_metadata(bus, media):
    player = FakePlayer(bus, "fakespotify", "Fake Spotify", status="Paused", position_us=48_000_000,
                        meta=metadata(trackid_as="string")).start()  # fmt: skip
    backend, monitor = media()
    assert event(monitor, "first_read", SPOTIFY_LIKE)
    wait_for(lambda: monitor.players[SPOTIFY_LIKE].identity)
    found = monitor.players[SPOTIFY_LIKE]
    assert found.identity == "Fake Spotify" and found.status == "Paused"
    track = found.track
    assert (track.title, track.artists, track.album, track.length) == (
        "First Song",
        ("Example Artist",),
        "Example Album",
        200.0,
    )
    assert track.track_id == "/org/example/track/1" and track.track_id_usable
    assert "string" in track.track_id_note  # Spotify's way, noted
    assert found.capabilities["CanSeek"] is True and found.rate == 1.0
    assert monitor.estimate(SPOTIFY_LIKE)[0] == pytest.approx(48.0, abs=0.05)
    assert monitor.selected is None
    player.quit()


def test_a_player_starting_after_gmv_and_several_at_once(bus, media):
    backend, monitor = media()
    settle(0.1)
    assert monitor.players == {}
    first = FakePlayer(bus, "first", "First", status="Playing").start()
    second = FakePlayer(
        bus, "second", "Second", status="Playing", meta=metadata(track="9", title="Other")
    ).start()
    assert event(monitor, "first_read", first.service) and event(
        monitor, "first_read", second.service
    )
    assert wait_for(
        lambda: monitor.players[first.service].owner and monitor.players[second.service].owner
    )
    assert monitor.players[first.service].owner != monitor.players[second.service].owner
    assert event(monitor, "ambiguous")
    assert monitor.selected is None and "No source is selected" in monitor.ambiguity()
    for player in (first, second):
        player.quit()


def test_disappearance_and_reconnection_keep_the_selection(bus, media):
    player = FakePlayer(bus, "fakespotify", status="Playing").start()
    backend, monitor = media()
    assert event(monitor, "first_read")
    monitor.select(SPOTIFY_LIKE)
    player.quit()
    assert event(monitor, "disconnected")
    assert monitor.players[SPOTIFY_LIKE].status_text() == "Disconnected"
    assert SPOTIFY_LIKE not in backend.links
    again = FakePlayer(
        bus, "fakespotify", status="Paused", meta=metadata(track="5", title="Fifth")
    ).start()
    assert event(monitor, "reconnected")
    assert wait_for(lambda: monitor.players[SPOTIFY_LIKE].read)
    assert monitor.selected == SPOTIFY_LIKE
    assert monitor.players[SPOTIFY_LIKE].track.title == "Fifth"
    assert monitor.evidence_counts()["strong"] == 0  # a new appearance is not a track change
    again.quit()


def test_status_metadata_and_track_id_changes_are_followed(bus, media):
    player = FakePlayer(bus, "fakespotify", status="Stopped").start()
    backend, monitor = media()
    assert event(monitor, "first_read")
    player.change(PlaybackStatus="Playing")
    assert event(monitor, "started")
    player.change(PlaybackStatus="Paused")
    assert event(monitor, "paused")
    player.change(PlaybackStatus="Playing")
    assert event(monitor, "resumed")
    player.change(Metadata=metadata(track="2", title="Second Song"))
    changed = event(monitor, "track_id")
    assert (
        changed.evidence == STRONG
        and "Second Song" in changed.after
        and "First Song" in changed.before
    )
    player.change(Metadata=metadata(track="2", title="Second Song", album="Deluxe"))
    assert event(monitor, "metadata")
    player.change(Metadata=metadata(track=None, title="Third Song"))
    assert event(monitor, "track_change").evidence == "moderate"
    player.change(PlaybackStatus="Stopped", Metadata={})
    assert event(monitor, "stopped") and event(monitor, "no_track")
    order = [k for k in kinds(monitor, SPOTIFY_LIKE) if k not in ("resync", "seek")]
    assert order[:9] == ["discovered", "first_read", "started", "paused", "resumed", "track_id",
                         "metadata", "track_change", "no_track"]  # fmt: skip
    player.quit()


def test_a_new_track_sent_in_pieces_over_d_bus_is_one_change(bus, media):
    player = FakePlayer(bus, "fakespotify", status="Playing").start()
    backend, monitor = media()
    assert event(monitor, "first_read")
    # As a browser did on real playback: the new ID, then the title, then the artist, each
    # in a signal of its own.
    player.change(Metadata=metadata(track="2"))
    player.change(Metadata=metadata(track="2", title="Second Song"))
    player.change(Metadata=metadata(track="2", title="Second Song", artists=("Other Artist",)))
    assert wait_for(lambda: kinds(monitor, SPOTIFY_LIKE).count("late_details") == 2)
    assert kinds(monitor, SPOTIFY_LIKE).count("track_id") == 1
    assert "track_change" not in kinds(monitor, SPOTIFY_LIKE)
    assert monitor.evidence_counts() == {"strong": 1, "moderate": 0, "weak": 0}
    player.quit()


def test_missing_metadata_and_a_player_with_no_track(bus, media):
    bare = FakePlayer(bus, "bare", properties={"PlaybackStatus": "Stopped", "Metadata": {}}).start()
    partial = FakePlayer(bus, "partial", status="Playing",
                         meta=metadata(track=None, artists=None, album="", length_us=2**63 - 1)).start()  # fmt: skip
    backend, monitor = media()
    assert event(monitor, "first_read", bare.service) and event(
        monitor, "first_read", partial.service
    )
    nothing = monitor.players[bare.service]
    assert nothing.track.empty and nothing.track.label() == UNAVAILABLE
    assert {"Rate", "Position", "CanSeek"} <= nothing.missing
    some = monitor.players[partial.service].track
    assert some.title == "First Song" and some.artists == () and some.album is None
    assert not some.track_id_usable and some.length is None and "live stream" in some.length_note
    assert some.describe() == f"First Song [ID {UNAVAILABLE}]"
    for player in (bare, partial):
        player.quit()


def test_seeked_signals_and_unannounced_seeks(bus, media):
    player = FakePlayer(bus, "fakespotify", status="Playing", position_us=10_000_000).start()
    backend, monitor = media()
    assert event(monitor, "first_read")
    monitor.select(SPOTIFY_LIKE)
    wait_for(lambda: monitor.players[SPOTIFY_LIKE].replies >= 2)
    player.seek(120_000_000)
    signalled = event(monitor, "seek")
    assert signalled.note == "Seeked signal"
    assert monitor.estimate(SPOTIFY_LIKE)[0] == pytest.approx(120.0, abs=0.1)
    settle(0.5)
    player.jump(30_000_000)  # no Seeked signal: the next query finds it
    assert wait_for(lambda: monitor.players[SPOTIFY_LIKE].seeks_found == 1)
    assert monitor.estimate(SPOTIFY_LIKE)[0] == pytest.approx(30.0, abs=0.3)
    player.quit()


def test_position_is_polled_and_resynchronized_against_a_fast_clock(bus, media):
    """A player whose clock runs 2% fast, asked five times a second: the estimate is pulled
    back on every answer, so the error stays near 2% of one interval."""
    player = FakePlayer(bus, "fakespotify", status="Playing", speed=1.02).start()
    backend, monitor = media()
    assert event(monitor, "first_read")
    monitor.select(SPOTIFY_LIKE)
    wait_for(lambda: monitor.players[SPOTIFY_LIKE].replies >= 12, timeout=5)
    found = monitor.players[SPOTIFY_LIKE]
    assert found.failures == {} and found.resyncs >= 12
    assert found.drift_ms.count >= 8
    assert found.max_drift_ms < 40  # 2% of 0.2 s is 4 ms; event-loop jitter is the rest
    assert not {"seek", "position_reset", "track_id", "track_change"} & set(kinds(monitor))
    estimate = monitor.estimate(SPOTIFY_LIKE)[0]
    assert estimate == pytest.approx(player.position() / 1e6, abs=0.05)
    player.quit()


def test_a_player_that_misbehaves_never_stops_gmv(bus, media):
    odd = FakePlayer(bus, "odd", status="Playing").start()
    odd.fail_position("org.freedesktop.DBus.Error.NotSupported", "no position here")
    backend, monitor = media()
    assert event(monitor, "first_read", odd.service)
    monitor.select(odd.service)
    assert wait_for(lambda: monitor.players[odd.service].failures.get("Position", 0) >= 2)
    # Wrong types for every signal: logged, never fatal.
    odd.emit("org.mpris.MediaPlayer2.Player", "Seeked", "not a number")
    odd.emit(
        "org.freedesktop.DBus.Properties",
        "PropertiesChanged",
        "org.mpris.MediaPlayer2.Player",
        "oops",
        [],
    )
    odd.change(
        PlaybackStatus=7,
        Metadata={"mpris:trackid": 42, "xesam:title": ["a", "list"], "mpris:length": "long"},
    )
    assert wait_for(lambda: len([e for e in monitor.errors if e["player"] == odd.service]) >= 4)
    settle(0.2)
    track = monitor.players[odd.service].track
    assert (
        track.title is None
        and not track.track_id_usable
        and "unexpected type" in track.track_id_note
    )
    assert "unexpected type" in track.length_note
    assert monitor.players[odd.service].status is None  # not taken as a status
    odd.quit()


def test_invalidated_properties_are_read_again(bus, media):
    player = FakePlayer(bus, "fakespotify", status="Playing").start()
    backend, monitor = media()
    assert event(monitor, "first_read")
    player.set(Metadata=metadata(track="3", title="Third"))
    player.emit(
        "org.freedesktop.DBus.Properties",
        "PropertiesChanged",
        "org.mpris.MediaPlayer2.Player",
        {},
        ["Metadata"],
    )
    assert event(monitor, "track_id").after.startswith("Third")
    player.quit()


def test_stopping_the_backend_disconnects_everything(bus, media):
    player = FakePlayer(bus, "fakespotify", status="Playing").start()
    backend, monitor = media()
    assert event(monitor, "first_read")
    socket_folder = Path(backend.decoder.folder)
    assert socket_folder.is_dir() and backend.decoder.decoded >= 2  # both readings went through it
    backend.stop()
    count = monitor.total_events
    player.change(PlaybackStatus="Paused")
    player.quit()
    settle(0.3)
    assert monitor.total_events == count and backend.links == {}
    assert not socket_folder.exists()  # the decoder's socket leaves nothing behind


def test_the_window_shows_the_sessions_and_exports_a_report(bus, media, tmp_path, monkeypatch):
    from gmv import paths
    from gmv.app.media_window import MediaSessionsWindow

    monkeypatch.setattr(paths, "media_reports_folder", lambda: tmp_path / "reports")
    player = FakePlayer(bus, "fakespotify", "Fake Spotify", status="Playing").start()
    other = FakePlayer(bus, "browser", "Browser", status="Paused").start()
    backend, monitor = media()
    capture = {"source": "System audio (PipeWire)", "state": "running", "detail": "Capturing",
               "live": True, "level_dbfs": -18.0, "silent": False}  # fmt: skip
    window = MediaSessionsWindow(monitor, backend, "", capture=lambda: capture)
    window.show()
    assert wait_for(
        lambda: len(monitor.players) == 2 and all(p.read for p in monitor.players.values())
    )
    window.refresh()
    assert window.sessions.topLevelItemCount() == 2
    assert "none selected" in window.source.text()
    row = window.rows[SPOTIFY_LIKE]
    window.sessions.setCurrentItem(row)
    window.use_button.click()
    assert monitor.selected == SPOTIFY_LIKE
    window.refresh()
    assert "★ GMV source" in row.text(0) and "Fake Spotify" in window.source.text()
    assert window.fields["title"].text() == "First Song"
    assert window.fields["album"].text() == "Example Album"
    assert "says Playing and GMV hears sound" in window.capture_hint.text()
    assert window.log.topLevelItemCount() == len(monitor.events)
    window.sessions.setCurrentItem(window.rows[other.service])
    window.refresh()
    assert "NOT GMV'S SOURCE" in window.details_heading.text()
    assert monitor.selected == SPOTIFY_LIKE  # looking at another session changes nothing
    window.export()
    written = json.loads(window.last_report.read_text(encoding="utf-8"))
    assert written["selected_source"] == SPOTIFY_LIKE
    assert written["capture_at_export"]["level_dbfs"] == -18.0
    assert {p["bus_name"] for p in written["players"]} == {SPOTIFY_LIKE, other.service}
    window.shutdown()
    assert window.backend is None
    deferred_deletes()
    assert not shiboken6.isValid(window)  # deleted from the event loop, not left to exit
    for each in (player, other):
        each.quit()


def test_the_main_window_opens_the_diagnostic_and_closes_it_with_itself(bus, tmp_path, monkeypatch):
    from gmv import host
    from gmv.app.window import MainWindow

    monkeypatch.setattr(host, "system", lambda: "linux")
    monkeypatch.setenv("GMV_MEDIA_BUS", bus.address)
    player = FakePlayer(bus, "fakespotify", status="Playing").start()
    main = MainWindow(session_root=tmp_path, remember=False, discover_sources=False)
    main.poller.stop()
    main.view.timer.stop()
    assert main.media_window is None  # nothing is read until the window is opened
    main.drawer.media_sessions.click()
    window = main.media_window
    assert window is not None and window.isVisible() and window.backend is not None
    assert wait_for(
        lambda: SPOTIFY_LIKE in window.monitor.players and window.monitor.players[SPOTIFY_LIKE].read
    )
    capture = window.capture()
    assert capture["state"] == "stopped" and capture["live"] is False
    window.close()  # closing the window keeps reading
    main.drawer.media_sessions.click()
    assert main.media_window is window and window.backend is not None
    main.close()
    assert window.backend is None and not window.isVisible() and main.media_window is None
    deferred_deletes()
    assert not shiboken6.isValid(window)
    player.quit()
