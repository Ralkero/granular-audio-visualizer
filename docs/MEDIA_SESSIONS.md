# Media sessions: the MPRIS diagnostic (Linux)

A diagnostic milestone. GMV reads what the media players on the computer say they are
playing, through the standard Linux interface for it (MPRIS over the D-Bus session bus), and
shows how reliably it can identify and follow the media: metadata, track changes, playback
state and position. The aim is to decide whether a future Song Profile Editor is viable. It
is not that editor: no song profiles, segmentation, timelines, section editing, profile
storage or AI import and export were built.

GMV only reads. It never plays, pauses, skips, seeks or changes the volume of a player, uses
no Spotify Web API, login or private protocol, and records no audio. Capture, analysis,
Sonic Character and the visualizer are unchanged.

## Opening it

**Settings → Diagnostics → Media sessions…** opens a separate window. Players are read from
the first time it opens until GMV closes, so closing the window keeps its log. GMV reads
nothing from D-Bus until the window is first opened. It works while GMV visualizes; D-Bus
work is a few small asynchronous messages a second on the window's thread, away from capture
(which runs in its own process).

The window keeps three things apart, because they are different things:

- **Discovered sessions.** Every player that reports itself, each on its own row: player,
  status, what it says it is playing, bus name. Players that have closed stay, greyed, as
  *Disconnected*.
- **GMV's media source.** The one session you chose with **Use as GMV's media source**
  (★ in the list). GMV never chooses or switches it by itself, not even when another player
  starts. When several players play at once a red line says so and asks you to choose. A
  source that closes stays selected and is followed again if it returns under the same bus
  name (Spotify's is always `org.mpris.MediaPlayer2.spotify`).
- **What GMV is capturing.** The capture source, its state and the short-term level of the
  newest analysed frame, read from the engine as it already reports itself. Below it, one
  sentence compares that with the selected session (for example "says Playing and GMV hears
  sound. That agrees, but does not prove the sound is from it"). GMV cannot tell which
  program a sound comes from; there is no fingerprinting.

**Session details** shows the highlighted row (and says whether it is GMV's source): player,
bus name, status, title, artist, album, track ID, duration, estimated position, last
reported position and when it was answered, the last estimate error, rate, what the player
says it can do, the metadata keys it sent, when metadata last changed, when its position was
last asked for, the properties it does not provide, and the track changes seen at each level
of evidence. Anything missing reads *unavailable*, with the reason where there is one (a
track ID sent as a string, a length that is the "live stream" value, a value of the wrong
type).

**Event log**: every event with its time, player, before and after values, evidence and a
note: player discovered, first reading, reconnected, disconnected; playback started, paused,
resumed, stopped; metadata changed (same track), metadata sent again unchanged, no current
track; track ID changed, track changed by metadata, track details completed (the rest of a
change that arrived in pieces), position returned to the start; seek
detected (by the `Seeked` signal, or by a position query when the player sent none);
position resynchronized (when the estimate was 250 ms or more off); position not advancing;
rate and capability changes; selected source changed; several players playing; errors.

**Export report** writes a JSON file (below). **Open reports folder** opens its folder.

## What is read

For each name `org.mpris.MediaPlayer2.*` on the session bus:

| Interface | Read | Followed |
|---|---|---|
| `org.mpris.MediaPlayer2` | `Identity`, `DesktopEntry` (once, `GetAll`) | `PropertiesChanged` |
| `org.mpris.MediaPlayer2.Player` | `PlaybackStatus`, `Metadata`, `Position`, `Rate`, `CanControl`, `CanPlay`, `CanPause`, `CanSeek`, `CanGoNext`, `CanGoPrevious` (once, `GetAll`) | `PropertiesChanged` (properties named only in its invalidated list are read again), `Seeked` |
| the bus (`org.freedesktop.DBus`) | `ListNames`, `GetNameOwner` | `NameOwnerChanged` (players starting, closing and restarting) |

From `Metadata`: `xesam:title`, `xesam:artist`, `xesam:album`, `mpris:trackid`,
`mpris:length`, `xesam:url`; every key present and its type is kept for the report. A track
ID equal to `/org/mpris/MediaPlayer2/TrackList/NoTrack` is "no track". A length of zero, a
negative one or one of 2^62 µs or more (browsers send the largest 64-bit value for a live
stream) is not a length. A value of the wrong type is left out and noted, never guessed.

`Position` does not notify, so the position of GMV's source and of the highlighted session is
asked for about once a second (`Get`), and asked for at once after an event that moves it
(status change, track change, selection). A player whose position queries fail three times in
a row is asked only every tenth time.

## Track-change evidence

Classified, never over-claimed (`gmv.media.model.classify` and the monitor):

- **Strong**: the track ID changed (or a track ID appeared where there was no track).
- **Moderate**: the title or artist changed while there is no usable track ID, or while the
  track ID stayed the same (then the player's IDs are flagged as unreliable).
- **Weak**: the position returned to the start without a metadata change (by `Seeked` or
  found by a position query): a replay of the same track, or a seek to its start.

Not changes: the first metadata of a player (or of a reconnected one), the same metadata sent
again, metadata completed for the same track (album or length arriving late, a track ID
arriving after the title), and normal progress. Only metadata and returns to the start are
classified; a position that moves forward as expected never is.

**A change that arrives in pieces is counted once.** Players may send a new track's details
in several signals: on real playback a browser sent the new track ID first, with the old
title and artist, and the new title and then the new artist about 11 ms later, each in a
signal of its own. Within 1 s of a track change (`SETTLE_S`):

- a new title or artist under the same track ID (or, for a player without usable IDs, still
  none) is the rest of that change: logged as *Track details completed (same change)*, with
  before and after values, and not counted as evidence again;
- a new track ID that follows a title change which kept the old ID is the same change: logged
  as *Track ID changed*, and the change is counted once, as strong (the moderate count and the
  unreliable-ID flag of its first piece are taken back);
- a second new track ID is always a new track, however soon (skipping twice quickly counts
  twice); after *No current track*, what comes next is always a track of its own.

## Position estimate

Between answers the position is estimated from the last reported position, the rate and a
monotonic clock (`gmv.media.model.PositionClock`); each answer re-anchors it, taken to be true
halfway between question and answer. Pause freezes it, resume restarts it, `Seeked` and a
track change move it, a rate change re-anchors it, and it stays between 0 and the track's
length. Its error therefore never grows for longer than one query interval: on a simulated
player whose clock ran 1% fast, asked once a second for ten minutes, the estimate was never
more than 10.0 ms off, where without resynchronization it would have ended 6.0 s off; on a
stand-in player on a real bus running 2% fast, the drift at each answer was 20.0 ms median and
20.3 ms at most (2% of one second).

- An answer that differs from the estimate by more than 1 s with no event in between is a
  seek the player did not announce (or, near the start, a return to the start).
- An answer overtaken by an event (a `Seeked` that arrives while the question is on its way)
  is not used, because it may be from before the event; another question follows.
- The first answer after a track change or a (re)appearance is taken as it is: metadata often
  arrives a little after the track started.
- Four answers in a row giving the same position while the player says Playing are logged
  once as *position not advancing* (some players never update `Position`); such answers are
  never taken for returns to the start.
- Without an answer for 5 s, a running estimate is marked stale.

Drift statistics count only steady answers (the clock last anchored by an answer, not by an
event).

## The report

**Export report** writes `media-session-YYYYMMDD-HHMMSS.json`:

- on Linux, in a packaged build and in an installed package:
  `$XDG_DATA_HOME/GranularMusicVisualizer/media-session-reports/` (by default
  `~/.local/share/GranularMusicVisualizer/media-session-reports/`), outside every
  repository;
- on Windows from a checkout: `local-evidence/media-session/` in the repository, which git
  ignores (no Windows backend exists yet, so only a report saying so can be written there).

It names what was playing, so it stays on the computer: never commit or upload it. Nothing is
sent anywhere. Contents (`format` `gmv-media-session-diagnostic`, `version` 1):

- `summary`: plain sentences per player;
- `system`: system, platform, distribution, desktop and session type, Python, PySide6, Qt, GMV
  and backend versions (no host name, user name or device names);
- `monitoring`: start, duration, query interval; `selected_source` and `selection_history`;
- `players`: for each, identity, appearances and disconnections, status and track at export,
  metadata availability (how many updates had a usable track ID, title, artist, album,
  length), keys and value types seen, notes on track IDs and lengths, properties not
  provided, capabilities, rate, track-change evidence counts, and position figures (queries,
  answers, failures, overtaken answers, resynchronizations, answer latency, steady drift and
  its maximum, seeks signalled and found, position not advancing);
- `track_change_evidence`, `event_counts`, `events` (the log, up to the last 2,000),
  `polling` (all players together), `errors`, `capture_at_export`.

## Design

```
players ──D-Bus──▶ gmv.media.mpris.MprisBackend ──▶ gmv.media.monitor.MediaMonitor ◀── gmv.app.media_window
                         (QtDBus, Linux)              (platform-neutral, no Qt)          (reads, selects, exports)
                                                                                  ◀── SessionController.capture_summary
```

- `gmv.media.model` and `gmv.media.monitor` are platform-neutral and import no Qt or D-Bus.
  The monitor keeps one record per player (kept after it closes), the event log (bounded to
  2,000 entries; totals are counted separately), statistics and the selection.
- A backend has `name`, `start(monitor)`, `stop()` and `request_position(key)`, and calls the
  monitor's `appeared`, `vanished`, `identity`, `properties`, `seeked`, `query_sent`,
  `position` and `failure`. `gmv.media.mpris` is the Linux one. A Windows backend (Global
  System Media Transport Controls) would implement the same few methods and turn its
  `GlobalSystemMediaTransportControlsSession` values into `Track` values.
- `gmv.host.media_sessions()` says which backend a system has (`"mpris"` on Linux, none
  elsewhere); `gmv.media.open_backend()` builds it or says why there is none.
- `gmv.paths.media_reports_folder()` is where reports go.
- `SessionController.capture_summary()` reads the source, the engine's state and detail and
  the newest frame's level, changing nothing.
- The main window got one button (Settings → Diagnostics), the window is made the first time
  it is opened, and closing GMV stops the backend before anything else.
- `GMV_MEDIA_BUS=off` switches media sessions off; a D-Bus address names another bus. The
  tests set it to `off`, so no test reads the machine's real players.

### QtDBus from Python: four traps, and what avoids them

Found while building this; each is covered by a test.

1. **PySide6 cannot read a D-Bus dictionary** (`a{sv}`: property dictionaries and the
   `Metadata` inside them). It hands over a `QDBusArgument` whose reading functions it binds
   wrongly (they write, or abort the process). Qt itself can, for a slot typed `QVariantMap`.
   `Decoder` sends the value as a signal over a private peer-to-peer connection inside the
   process (a socket in `$XDG_RUNTIME_DIR`; nothing on the session bus; only this process's
   own end is served) to such a slot. Under a millisecond a round trip; a value that does not
   come back within 2 s fails, so nothing waits for it forever.
2. **A typed slot can end the process.** When a player sends a type that a slot typed with
   D-Bus types does not expect (an empty list arrives as `av` where `as` was declared), Qt
   aborts the whole program ("demarshalling function ... failed"). Every answer and signal
   from a player is therefore received as a whole `QDBusMessage` and its values are checked
   in Python; only values already checked to be dictionaries go to the decoder's typed slot.
   A player that sends a number for a status, a string for a position or a list for a title
   gets errors in the log, not a crash.
3. **Qt's D-Bus thread must never run Python.** It does in two cases: for a method call to an
   object exported from Python, and when a connection closes while a Python object is still
   connected to its signals (Qt then tells the object, from that thread). Python's
   interpreter lock is then taken on that thread: seen here as a crash in the garbage
   collector, and as a freeze when the window's thread was waiting for the D-Bus thread. So
   nothing is exported (the decoder uses a signal, not a method), and every Python receiver
   of D-Bus signals is deleted on the window's thread before its connection can close
   (`Receiver`, `destroy`, `MprisBackend.stop`).
4. **A parentless window left alive until Python's final clean-up** can be deleted twice
   there. The media window is deleted from Qt's event loop when GMV closes.

## Tests and results

Three kinds of evidence, kept apart.

**Automated tests** (no D-Bus, no player): `tests/test_media_model.py`, 35 tests. Evidence
classification (strong, moderate, unreliable IDs, completed metadata, repeats, case and
spacing, tracks appearing and disappearing); missing fields reading *unavailable*; the
position clock (run, pause, resume, rate, bounds); the monitor's events with before and after
values; track changes and metadata updates; metadata arriving after playback starts; a track
change sent in pieces (ID first, as the browser did; title first and ID after; title and
artist apart without IDs) counted once, while a quick second skip and a change after the
settling time still count; a player that reopens with the track it had (not a change) or
with another (a change); small `Seeked` signals correcting the clock without being logged;
manual
selection that never switches when another player starts, and the several-players warning;
disappearance and reconnection keeping the selection and giving no track-change evidence;
ten simulated minutes of a 1%-fast player with answers once a second (estimate never more
than 10.0 ms off, no event taken for a change); pause and resume; seeks without a signal;
returns to the start; `Seeked`; answers overtaken by events; the first answer after a late
track change; a position that does not advance (flagged once, never taken for returns to the
start); stale estimates and failures; the bounded log; the report's sections, its JSON and
that it never overwrites; the report folders on Linux and Windows and that `local-evidence/`
is ignored; no backend on Windows; that tests never read the real session bus; and the
capture summary.

**Stand-in integration** (a private `dbus-daemon`, real QtDBus on both ends, the real backend,
monitor and windows, and stand-in players each run as a program of their own:
`tests/fake_mpris.py`, `tests/fake_mpris_player.py`): `tests/test_media_mpris.py`, 13 tests.
Players running before GMV (with a Spotify-like string track ID); a player starting after
GMV and two at once (distinct connections, ambiguity flagged, nothing selected); disappearance
and reconnection; status changes in order; metadata, track-ID and metadata-only track changes;
a new track sent in three signals, as the browser did, giving one strong change;
an empty `Metadata` and a player with no position or rate, partial metadata and a live-stream
length; `Seeked` and an unannounced seek found by the next query; polling against a player
whose clock runs 2% fast (no failure, drift under 40 ms with event-loop jitter, nothing taken
for a change); a misbehaving player (failing position queries, wrong types in every signal)
that never stops GMV; invalidated properties read again; stopping the backend; the window
(list, selection, details, capture sentence, log, export) and the main window opening the
diagnostic and closing it with itself. The two media test files passed 8 runs in a row (42
tests each, about 7 s), and after the change for tracks sent in pieces 6 runs in a row (46
tests each). Measured separately, with answers once a second for 30 s, three
times: drift at each answer 20.0 ms median and at most 20.3 ms against a 2%-fast stand-in,
answers 5.2 ms after the question (the stand-in is a Python program; Spotify answered in
0.4 ms), no failures.

**Full suite** (CachyOS, Python 3.14.10, PySide6 6.12.0): 610 passed, 3 skipped, 3 failed.
The 3 failures are the known `tests/test_remote.py` failures on Linux (the multiprocessing
resource tracker; fixed outside this branch); the skips need ONNX Runtime and PyTorch.
`ruff check .` is clean.

**Real players (read only, CachyOS, KDE Plasma on Wayland, 2026-11-28).** The backend ran
against the real session bus several times for a few seconds, sending nothing but property
reads, with the Spotify desktop app and a Chromium-based browser running. It
discovered both, read both completely and answered every position query (about 0.4 ms each).
Then it watched them for 25 minutes, read only, with Spotify selected as the source and
nothing done to either player: 1,500 position queries to Spotify, all answered (0.40 ms
median, 5.1 ms at most), no failures, no errors. **Spotify stayed paused the whole time**, so
its position never moved: the zero drift measured says nothing about the estimate during
playback, and none of Spotify's track changes, seeks or status changes were seen. The
browser changed track once, by itself; that change came in three signals (track ID, then
title, then artist, within 11 ms) and was logged as three track changes, which led to the
rule above that counts such a change once. What the players exposed is in the next section.

**The owner's hands-on test (real hardware: CachyOS, the Spotify desktop app, GMV from
this branch, 2026-11-29).** The owner ran the 15 steps of the manual test below and
reported that all of them worked. GMV's own traces confirm that it ran from this branch for
about 7 minutes and that a 12-second System-audio capture was made at its end (sound at about
−21 dBFS, falling in its last two seconds, as step 15's pause would make it). No report was
exported, and the media-session log lives only while GMV is open, so GMV kept no record of
steps 1 to 14: their result rests on what the owner saw in the window. Not recorded: what
steps 8, 9 and 11 asked to note (whether *Track details completed* lines followed a skip,
what *previous* did, what replaying the same song logged), and any position-error figure
during real Spotify playback (step 4 was judged by eye).

**The owner's second session, with an exported report (real hardware, 2026-11-29; about 8½
minutes, Spotify as the source, the media code of this branch as it was before the two fixes
below).** From GMV's own report, not from what was seen:

- 369 position questions to Spotify while it was the source, 369 answers (1.9 ms median,
  19.6 ms at most), no failures, no errors.
- **Position precision during playback:** the estimate differed from Spotify's answer by
  0.29 ms median and 0.85 ms at the 95th percentile, over 353 steady answers. The largest
  difference, 501 ms, came once: in the second after a song ended by itself, the estimate
  (started from 0 when the new track's metadata arrived) was half a second ahead of what
  Spotify then reported; the next answer corrected it.
- **Track changes:** five real ones (one song ending by itself, skips, and a skip forward
  followed by one back), each a track-ID change with strong evidence; none arrived in pieces
  (no *Track details completed*).
- **Closing and reopening:** disconnected, then followed again 3.9 s later as the selected
  source, without choosing it.
- **Two flaws found, both fixed after this session:**
  - On reopening, Spotify said "no track" for a quarter of a second and then the track it
    had before closing; that was counted as a sixth, false, track change. The first track
    after a reopening is now compared with the track the player had when it closed: the same
    track is logged as *Metadata changed* ("the track it had before it closed"), not counted.
  - Spotify sent 12 `Seeked` signals; 10 of them moved the position by 0.2 s or less (around
    track changes and at the end of a song) and only 2 were seeks anyone made. A `Seeked`
    that lands within 0.25 s of the estimate (`SMALL_SEEK_S`) now corrects the clock and is
    counted (`small_seeks_not_logged`) but is not logged as a seek.
  The two fixes are covered by automated tests; they have not been seen again on real
  playback.
- Not in the report: a replay of the same song.

## What the players exposed (observed, read only)

**Spotify (desktop app, paused at the time):**

- `Metadata` keys: `mpris:trackid`, `mpris:length`, `mpris:artUrl`, `xesam:title`,
  `xesam:artist`, `xesam:albumArtist`, `xesam:album`, `xesam:discNumber`,
  `xesam:trackNumber`, `xesam:autoRating`, `xesam:url`.
- `mpris:trackid` is a **string** (`/com/spotify/track/<id>`), not the object path the MPRIS
  specification asks for; it is used anyway and noted.
- `mpris:length` is an unsigned 64-bit number of microseconds; artists are a list.
- `Position` was reported (not the zero older Spotify releases always sent); `Rate`,
  `MinimumRate` and `MaximumRate` are 1.0; `CanControl`, `CanPlay`, `CanPause`, `CanSeek`,
  `CanGoNext`, `CanGoPrevious` are all true; `LoopStatus`, `Shuffle` and `Volume` are present.

**The browser (Chromium-based, playing a video):** its track ID is a proper object path; its
length is the largest 64-bit value (no real length: shown *unavailable*, "a live stream?");
its album is an empty string (shown *unavailable*); it cannot seek, go next or go previous.
When its video changed by itself it sent the new track ID first, with the old title and
artist, then the new title, then the new artist, each in a signal of its own, within 11 ms;
with them came a `Seeked` signal to a position of more than six hours (its own report, for a
"live stream" without a length; logged as it came).

Seen by the owner on Spotify (2026-11-29, in the window; not recorded by GMV): discovery
after GMV started, pause and resume, seeks, next, previous and a track ending by itself each
as a strong track-ID change, closing and reopening, a second player alongside, and agreement
with the captured sound. Still not observed: what Spotify sends when the same song is
replayed, whether its track changes arrive in pieces, and how closely the estimated position
follows it while it plays.

## Limitations

- Linux only. No Windows backend (GSMTC) yet; the interface for one is in place.
- GMV cannot know which player produced the audio it captures. The capture sentence is a
  plausibility check (playing and sound, or silence), not proof.
- Only the selected and the highlighted session are asked for their position; others show the
  position from their last reading or `Seeked`.
- The selection is not remembered between runs.
- A single process that owns two MPRIS names exposes one object; both rows are shown, with a
  note that they share a connection.
- Track IDs are what each player makes of them. Spotify's change per track in its
  specification; whether the same track replayed keeps its ID was not recorded in the
  owner's test. Browsers may give one ID per tab or per page.
- Within 1 s of a track change, a new title or artist under the same track ID is taken as
  the rest of that change. A player without usable track IDs that really changes track twice
  within a second shows the second change as *Track details completed* (visible in the log,
  but not counted). A new track ID always counts.
- A `Seeked` that lands within 0.25 s of where the estimate already was is not logged as a
  seek; a deliberate seek that short is not shown.
- Seeks while paused are found only when the player announces them or when it is asked
  (once a second for the source and the highlighted session).
- The stand-in players cannot send an empty string list as `as` or a small number as `x`
  (PySide6 sends `av` and `i`); the backend reads values whatever their type.

## Manual test (the owner, CachyOS, Spotify)

Before starting: GMV running from this branch, Spotify closed. For each step, note what the
window shows; each step either works, fails or could not be tried. Nothing here counts as
passed until you have seen it.

1. **Launch GMV before Spotify.** Open Settings → Diagnostics → **Media sessions…**. Spotify
   must not be in the list (a browser may be).
2. **Open Spotify and play** a track.
3. **Spotify is discovered.** A *Spotify* row appears by itself within a second or two, with
   status *Playing*. Select it and click **Use as GMV's media source** (★ appears).
4. **Check the details**: title, artist, album, track ID (`/com/spotify/track/…`, noted as
   sent as a string) and duration are right; *Position (estimated)* moves like Spotify's own
   clock.
5. **Pause.** Status *Paused*; *Paused* in the log; the estimated position stops.
6. **Resume.** *Resumed* in the log; the position moves on from where it stopped.
7. **Seek forward, then back** with Spotify's bar. Each gives *Seek detected* in the log
   (note says "Seeked signal" or "found by a position query") and the position jumps there.
8. **Skip to the next track.** *Track ID changed*, evidence **strong**, before and after
   naming the two tracks; the position starts again near 0. (One or two *Track details
   completed* lines right after it are the same change arriving in pieces, not extra tracks;
   note if you see them.)
9. **Go back to the previous track.** Again *Track ID changed*, strong. (If Spotify restarts
   the current track instead, note what the log says.)
10. **Let a track end by itself.** The next one gives *Track ID changed*, strong, without a
    false seek.
11. **Replay the same track** (previous after a few seconds, or repeat one). Note whether the
    log says *Position returned to the start* (weak), *Track ID changed*, *Metadata sent
    again* or nothing.
12. **Close Spotify.** *Player disconnected*; the row turns grey *Disconnected* and stays
    selected.
13. **Reopen Spotify.** *Player reconnected*; it is GMV's source again without choosing it.
14. **A second player at the same time**, if available (a browser video or another music
    player): it gets its own row; when both play, the red line says several are playing, and
    GMV's source does not change by itself.
15. **The selected session matches the captured audio.** Start GMV's capture (System audio).
    With Spotify playing, *What GMV is capturing* shows a level and the sentence says it
    agrees; pause Spotify and the level drops and the sentence changes.

Then click **Export report** and keep the file (it stays on the computer) in case something
needs a closer look.

**Result (2026-11-29):** the owner reported all 15 steps as worked. No report was exported;
what that leaves unrecorded is under *Tests and results*.

## Is a Song Profile Editor viable?

**Viable, on the evidence so far: GMV knows which song Spotify is playing, when it starts,
and where in the song it is to within about a millisecond in steady playback.**

What the owner's test on Spotify showed, together with the tests: GMV finds Spotify by
itself, follows play, pause and resume, sees seeks, recognizes next, previous and a song
ending by itself as track-ID changes (strong evidence), follows Spotify through closing and
reopening, keeps a second player apart without switching its source, and agrees with the
sound it captures. That is what a Song Profile Editor needs to attach a profile to the right
song and to know when the song begins.

Measured in the owner's second session (above): the estimated position stayed within 0.3 ms
of Spotify's own (median; 0.85 ms at the 95th percentile), apart from one half-second
correction in the second after a song ended by itself. That is far finer than placing a
profile's sections needs. Spotify sent every track change whole.

Still open:

- **Replaying the same song.** If Spotify keeps the track ID, a replay is seen only as weak
  evidence (the position returning to the start). What it does has not been recorded.
- **The half second after a song ends by itself.** For about a second the estimate can be up
  to half a second ahead; an editor should take a track's start from the first position
  answer after the change, not from the moment the metadata arrives.
- The two fixes made after the second session have not been seen on real playback.

Limits that stay: Linux only until a Windows backend exists; GMV cannot prove that the sound
it captures comes from the player it follows; it relies on what each player reports.

**Recommended next step:** plan the Song Profile Editor. A replay of the same song can be
checked along the way with one more exported report.
