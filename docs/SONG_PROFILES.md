# Song Profile Editor, phase 1: live track profiles and section editing

While you listen normally, GMV follows the song the selected player is playing, builds a
timeline of the energy it detects, and lets you draw sections whose visual intensity you set.
Nothing is recorded, nothing is imported, and a listening session is never divided by hand.

Phase 1 keeps everything in memory for one run of GMV. No profile library, no reuse of a
profile the next time a song plays, no import or export: those are phase 2.

**Baseline.** This phase needs work that has not reached `main`: Sonic Character phases A to
D (pull requests #7, #14, #15, #16: the five energy states and the shared response), the
media sessions (#17) and the tabbed settings (#18). By the owner's decision it is built on
the combined branch `test/settings-tabs-combined`, which joins them; its pull request is
stacked on that branch and can reach `main` only after them.

## Using it

**Song profile** in the top bar (or **P**) opens the editor in a window of its own. Opening it
starts reading the media sessions if the Media sessions diagnostic has not already; the two
share one reader, one list of players and one selection.

- **Media source**: the player GMV follows. GMV never chooses or switches it; choosing it
  here or in the diagnostic is the same choice.
- **Playback**: every playback GMV followed since it started, newest first. The one playing
  is shown unless you pick another.
- **Header**: title, artist, album, position and length (or "length unknown"), status, the
  player, and how much of the song GMV heard. A yellow line says when GMV came in after the
  song had begun, when a replay is possible, when the player closed, and when the playback
  shown is over.
- **Timeline**, three lanes over the position in the track, with the playhead:
  - *Detected energy*: what GMV measured. Hatched where it did not hear the song.
  - *Custom sections*: your sections; a section's height is its intensity.
  - *Effective energy*: what the picture follows after sections and influence.
- **Editing**: drag across the timeline to make a section; drag a section to move it; drag an
  edge to resize it. The panel sets the selected section exactly: label, start and end,
  intensity 0–100%, transition (Immediate, Linear, Smooth, and its length), **Reset to
  automatic**, **Split at playhead**, **Merge with next**, **Delete** (also the Delete key).
  **Undo** and **Redo** (Ctrl+Z, Ctrl+Shift+Z) cover section changes.
- **Profile influence**, 0–100%, for the playback shown. **Apply profiles to the picture**
  switches every profile off without losing it.
- **New occurrence** starts a new playback of the song by hand.

Every change applies at once to the song that is playing. Capture and analysis are never
stopped or restarted. Editing a playback that is over changes nothing in the picture.

## Track occurrences

An *occurrence* is one continuous playback of a song (`profiles.model.Occurrence`). The
song's identity (track ID, title, artist, album, length) and the playback are separate:
playing a song twice gives two occurrences, each with its own timeline and sections.

`profiles.manager.SongProfiles` listens to the application's one `MediaMonitor` and follows
only the session a person selected. It uses the monitor's verdicts as they are:

| What the monitor reports | What happens |
|---|---|
| Track ID changed (strong) | The occurrence ends; a new one begins |
| Title or artist changed without a reliable ID (moderate) | The same |
| A change arriving in pieces (*Track details completed*, or an ID just after a title) | One new occurrence, its details completed |
| Position returned to the start, nothing else changed (weak) | Not a new occurrence: it is marked *possible replay* and the editor offers **New occurrence** |
| First reading of a player already playing | The first occurrence, beginning at the position the song is at |
| Metadata completed or sent again | Same occurrence, details updated |
| Seek, pause, resume | Same occurrence; the playhead moves or stays |
| Player closed | The occurrence is kept, marked interrupted |
| Player returns with the track it had | The same occurrence continues |
| Player returns with another track, or another source is selected | A new occurrence |
| No current track | The occurrence ends |

**Positions.** Each reading of the energy is filed under the position in the track,
estimated by the monitor's clock for the moment the audio frame arrived, not for the moment
it is handled: a slow display files the same values in the same places. After a track
change nothing is filed until the player has answered a position question for the new track
(on real playback the estimate ran half a second ahead for a second after a song ended by
itself): that first stretch is left unobserved. While paused, while the player is closed and
in replayed sessions nothing is filed.

**The timeline** (`profiles.model.Timeline`) holds four values per second of track, each the
average of the readings in its quarter second. A stretch that was not heard holds no value:
never zero, never a guess. Seeking leaves what was heard in place; hearing a stretch again
replaces it. Only these numbers and the player's metadata are kept, never audio.

## Detected, custom, effective

Four values, kept apart from the measurement to the picture:

- **detected**: `EnergyStates.detected`, the fast energy reading as measured. Unchanged by
  this phase, always computed, and what the timeline stores.
- **custom**: the target of the section the position is in (`Profile.target`), with how far
  inside its transition the position is (a weight 0..1).
- **influence**: the profile's setting, 0..1.
- **effective**: `detected + (custom − detected) × weight × influence`. Outside sections, in
  sections reset to automatic, and at influence 0 it is the detected energy itself.

Transitions take place inside the section's own ends: Immediate (none), Linear, or Smooth
(eased), over at most half the section. Two sections that touch go straight from one level
to the next, meeting halfway, without dipping back to automatic.

## How it reaches the picture

One hook. `EnergyStates.step` accepts a *shaper*: it is shown the detected energy and returns
the energy the five states follow. `VisualState` passes the song profiles as that shaper for
every audio frame. So:

- the five energy states, their blend and everything built from them in
  `CharacterResponse.respond` (the shared `Response` every renderer reads: Classic, Spectrum
  bars, Radiant on the GPU and its CPU fallback) follow the effective energy, with the
  states' own rise, hysteresis and easing unchanged;
- no renderer has profile logic of its own;
- the feature frames, `MusicalIntensity` and its references, instrument and vocal activity,
  events, and Sonic Character's measurements never see a profile. A quiet section lowers the
  broad level; a drum hit in it still arrives and is still drawn, at the size any calm
  passage would give it.

With no source selected, no section, influence 0 or the switch off, the shaper returns the
number it was given and the picture is exactly the automatic one.

## Files

- `src/gmv/profiles/model.py` (new): sections, profile, blending, history, timeline, occurrence.
- `src/gmv/profiles/manager.py` (new): occurrences from media events; `shape`.
- `src/gmv/media/service.py` (new): the one media-session reader of the application.
- `src/gmv/app/song_profile.py` (new): the editor window.
- `src/gmv/visualizer/energy.py`: `detected` beside `energy`; the optional shaper.
- `src/gmv/visualizer/state.py`: passes the profiles to the energy states.
- `src/gmv/app/window.py`: the service, the profiles, the **Song profile** button and P.
- `src/gmv/app/media_window.py`: can show the shared service instead of a reader of its own.
- `tests/test_song_profiles.py`, `tests/test_song_profile_window.py` (new).

No change to capture, the `FeatureFrame` schema, analysis, models or session logging. No new
dependency.

## Tests

Three kinds, kept apart.

**Automated** (no audio, no D-Bus, no player; the media monitor fed by hand with a clock of
the test's own): `tests/test_song_profiles.py`, 40 tests.

- Sections: creation cut to the room there is, no overlap, move, resize, delete, split,
  merge, intensity and transition validation, Immediate/Linear/Smooth, adjacent sections,
  automatic outside sections, influence at 0, 25, 50 and 100%, round trip as plain data,
  undo and redo, the length becoming known.
- Timeline: energy filed by track position, gaps kept empty, averaging, seeks.
- Occurrences: nothing followed until a source is selected; a song already playing; strong
  and moderate changes; a change in pieces; metadata completed; missing metadata and unknown
  length; pause and resume; seeks; a possible replay and the manual new occurrence; a player
  that closes and returns with its track or another; skips and the same song again; nothing
  filed before the first position answer after a change; another source selected.
- Effective energy: a section changes it only inside; editing applies at once; influence 0
  and the switch give the automatic value; an occurrence that is over changes nothing; frames
  are placed by their arrival time.
- Visual state: without a profile the energy states are exactly as before; with one, the
  states follow it while the detected energy, `MusicalIntensity`, the character, the frames
  and instrument activity are identical; the one `Response` carries the effective energy;
  the same frames give the same energy however they are bunched.

**Stand-in integration** (offscreen Qt, the real window and main window, a media monitor fed
by hand): `tests/test_song_profile_window.py`, 10 tests. The empty state and choosing a
source; header, position and timeline; drawing, selecting, moving, resizing a section with
the mouse and editing it in the panel; split, merge, undo, redo; influence and the switch;
a new track followed with the old playback still available and harmless to edit; possible
replay; unknown length; closing and reopening; and the main window sharing one media service
between the editor and the diagnostic.

**Full suite** (CachyOS): 823 passed, 3 skipped, 3 failed (the known `tests/test_remote.py` failures on Linux). `ruff check .` clean.

**Rendered offscreen** with a made-up song and inspected: a stand-in for a screen.

**Real hardware:** none yet. The editor has not been run with Spotify, real capture or a
real screen. Nothing in the manual test below has been done.

## Known limitations

- Linux only (MPRIS); the service is platform-neutral for a later Windows backend.
- Profiles live in memory: closing GMV loses them. A new occurrence of a song starts without
  the sections of the earlier one.
- The visual effect of a profile needs **Character-responsive visuals** on (the five energy
  states are drawn only then). With it off the editor still follows songs and records energy,
  and the effective energy is computed, but the picture does not show it.
- The detected energy shown is the energy-state reading, which starts each GMV session
  without knowing how loud the music gets; its first seconds read differently from later.
- A replay the player does not announce is not split automatically; the editor says so and
  offers **New occurrence**. What Spotify sends on a replay is still unrecorded.
- After a track change, up to about a second is left unobserved until the player's first
  position answer.
- The timeline is not zoomable; on a long track a short section is narrow (the Start and End
  boxes set it exactly).
- Sections lowered to a calm level make every reaction smaller, as in any calm passage; they
  do not single out instruments.
- Undo covers section changes and influence, not occurrences.
- Steam Deck: not run there. The collector does one small calculation per audio frame and the
  window redraws ten times a second with at most one point per pixel column.

## Manual test (the owner, CachyOS, Spotify)

Launch GMV from this branch, leave **Character-responsive visuals** on (Settings →
Visualizer; it is on unless you turned it off) and start capture. For each step note worked, failed or could not be tried.

1. Click **Song profile** (or press P): the editor opens and says to choose a media source.
2. Start playing a song in Spotify.
3. Under **Media source** choose Spotify.
4. The song's title, artist, album, length and position appear; the position follows
   Spotify's. If the song was already under way, a yellow line says where GMV came in.
5. Let it play: the blue *Detected energy* line grows at the playhead; the stretch before GMV
   came in stays hatched.
6. Drag across the timeline ahead of the playhead to make a section.
7. When the playhead is inside it, move **Intensity** between 0% and 100%: the yellow
   *Effective energy* line and the whole picture become calmer or more intense.
8. In a section set low, check that drum hits, attacks and instrument shapes still react.
9. Pause and resume in Spotify: the playhead stops and goes on.
10. Seek forward and backward: the playhead jumps; what was heard stays; no new playback.
11. Skip to the next song.
12. The new song appears by itself; the previous one is under **Playback**, with its
    sections, marked over.
13. Play the first song again: it appears as a new playback. If Spotify restarts a song
    without announcing it, the yellow line offers **New occurrence**; note which happened.
14. Close the editor and reopen it: everything is as you left it.
15. Watch for any stutter in the picture or interruption of capture while editing.

## Recommended for phase 2

- Store profiles by song identity and offer them when the song plays again.
- Export and import (the data is already plain and versioned).
- Zoom and scroll on the timeline, and snapping to changes in the detected energy.
- Carry a section over from an earlier occurrence of the same song.
- A Windows backend for the media service.
