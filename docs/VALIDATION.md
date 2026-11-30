# Validation and measurements — 2026-11-03

Environment: Windows 11 Home build 26300, AMD Ryzen 9 5950X, Python 3.14.3. Live system capture used a Sound BlasterX G6 output at 48 kHz / eight channels. The application and tests used CPU processing only. Playback was already running in a browser; it was not restarted, rerouted, paused or modified for these tests. No raw live audio was saved.

## Live measurements

| Run | Duration | Feature frames | Audio drops | DSP p95 | Estimated capture-center → publication p95 | Sampled process RSS |
|---|---:|---:|---:|---:|---:|---:|
| System, initial logging test | 12 s | 593 | 0 | 1.87 ms | 29.56 ms | 57.96 MB |
| System, longer run | 120 s | 5,994 | 0 | 1.85 ms | 30.05 ms | 58.32 MB; peak 58.42 MB |
| Browser process tree | 10 s | 484 | 0 (including native queue) | 1.41 ms | 29.26 ms | 48.72 MB, Python only |
| System + optional delayed HPSS | 15 s | 744 | 0 | 1.88 ms | 30.77 ms | 118.53 MB |

Long-run statistics retain the last 4,096 feature frames, approximately 82 seconds; counters cover the whole session. Last sampled Python process CPU was 20.3% of one core for the 120-second run (not 20.3% of the whole 32-thread machine). Sampling is once per second. Native helper CPU/RSS is not included in the Python process metrics. These short runs establish an initial baseline, not long-duration reliability or a universal performance guarantee.

The optional HPSS run completed seven two-second chunks: processing median 59.25 ms, p95 60.50 ms, max 60.57 ms. Audio evidence is published after the chunk is available, so delay is approximately two seconds plus processing/queue time. This is a spectral harmonic/percussive balance estimate, **not neural stem separation**.

### Timing limits

Measured: Python queue delay, DSP duration, estimated capture-center age, bus publication timestamps and session resource samples. Not measured: acoustic/DAC presentation delay, calibrated output-device latency, future renderer or display latency. The tested system backend uses callback-anchored sample timestamps because PortAudio's ADC timestamp was unusable; process capture supplied WASAPI QPC timestamps. No sub-30 ms physical end-to-end synchronization claim is made. Window length is 46.44 ms and hop is 20 ms; half-window accumulation is included in center-age estimates.

### Process isolation

A simultaneous six-second comparison captured an inactive Steam process tree and the system mix. Steam-target frames had peak 0.0, while system frames reached 0.04635 full scale with current browser playback. A separate browser-target capture produced live nonzero features. This verifies exclusion of that unrelated browser playback in the tested configuration; it is not a comprehensive multiple-player isolation or Spotify test.

### Desktop verification

The actual Windows control-center window was inspected and operated. Start enabled capture, disabled source edits, displayed changing input/transient meters, source format, timestamped events and performance values. Stop returned to the ready controls and finalized logs. The initial GUI run showed zero audio/UI drops and roughly 116 MB process RSS. GUI performance includes Qt and its polling overhead and should not be compared directly to headless process RSS.

Final GUI smoke test also selected the browser process source and enabled delayed analysis: 2,206 feature frames, 22 advanced jobs, zero capture/UI/native drops and no errors. DSP p95 was 1.66 ms, estimated center-age p95 29.53 ms, and advanced job p95 42.99 ms for stereo input. Final process RSS was 208.46 MB (sampled peak 212.80 MB), including Qt and SciPy. Stop finalized the session, with debug recording confirmed off.

## Synthetic validation

Final automated suite: **30 tests passing**; Ruff checks pass; .NET Release build succeeds with zero warnings/errors. A Qt runtime smoke test covers native DLL/plugin availability in addition to core tests. Removing the initially installed full PySide bundle during dependency minimization removed shared Qt files in this development environment; reinstalling the locked Essentials/shiboken packages repaired it, and the actual window was relaunched successfully. Fresh setup installs only the Essentials package.

Automated tests cover source/bus contracts; bounded queues; slow-subscriber isolation; lossless file backpressure; exact file sample offsets and partial last blocks; 22.05/44.1/48/96 kHz tones; opposite-phase stereo; known RMS and band power; zero-crossing rate; silence/resumption; known onset times; synthetic 120 BPM tempo; intensity ordering; pipeline/session/replay consistency; malformed native packets; simulated device changes; format changes and gaps; startup failure; duration-capped opt-in debug recording; bounded slow advanced processing; and live overload accounting.

Pulse timing test: at least 21 of 23 known 0.5-second-spaced attacks must have a detected onset within 50 ms. Tone tests require centroid within 3 Hz of 1 kHz, known RMS within 1.5%, band mean-square power within 1%, and >99% of tracked energy in the expected band. These are fixture-specific assertions, not music-dataset precision/recall scores.

Reproducible CPU benchmark: `python scripts/benchmark.py --seconds 60`. A 60-second 48 kHz stereo fixture (tone, silence, 120 BPM bass pulses, opposite-phase channels) completed in **3.92 seconds**, about **15.3× real time**, with 2,998 feature frames, no drops, and DSP p95 **1.52 ms**. Fast offline queueing deliberately waits for space; its queue delay is not live capture latency. Logging was disabled for this isolated benchmark. Output lives in ignored `local-evidence/`.

## Hardware and musical validation still needed

- Spotify playback, pause/resume, process-tree identity, closure/restart, and multiple Spotify sessions.
- Actual USB unplug/replug and default-device switch while playing. Recovery control flow was fault-injection tested; no system playback settings were changed for validation.
- Other DACs, Bluetooth, HDMI, headphones/speakers, unusual driver channel layouts, exclusive-mode players and protected content.
- Longer runs, sustained background load, disk-full logging failures and helper-process resource profiling.
- An annotated, rights-cleared music corpus to measure onset/tempo/candidate precision and recall. Current browser audio demonstrates capture, not musical classification accuracy.
- Neural vocals/drums/bass/other separation: no Demucs weights were downloaded or benchmarked. The CPU HPSS timings must not be presented as Demucs performance.
- Linux/PipeWire capture implementation and validation.

Private session evidence is retained locally in `sessions/`; the public-safe source and documentation do not include audio, screenshots, app identifiers, process IDs or library metadata.

## 2026-11-15 addendum: system loopback clock

The callback-anchored PortAudio system backend lost whole 10 ms blocks without any counter or flag when a second engine ran in the same process (90 ms in 600 s; nine blocks), which is the drift reported in Phase 1.1. A native WASAPI loopback backend with per-packet QPC checks replaced it as the default when the helper is built: in the same paired 600 s configuration its timestamp-vs-arrival drift was 0.001 ms with zero drops, discontinuities and re-anchors, and estimated capture-center age p95 was 33.8 ms. See [Milestone 7](PHASE1_1_REPORT.md) for tables and limits. A second native run with the paired application audibly playing gave -0.017 ms drift, again with zero drops and discontinuities. This is one device and two runs; physical latency and physical device changes remain unmeasured/unrun. The "Timing limits" statement above about the system backend describes the PortAudio fallback only.

## 2026-11-24 addendum: Sonic Character, Phase A

Full results and limitations: [SONIC_CHARACTER.md](SONIC_CHARACTER.md). The three kinds of evidence, kept apart:

- **Automated tests** (`tests/test_character.py`, 41 tests): the measurements and their independence from level; normalisation at and beyond the anchors; missing and invalid values; each dimension; confidence; the three windows, single transients, real changes, silence, pauses, quiet captures; segments, stale messages, seeks and restarts; determinism across repeated runs, update intervals and reads; a live engine run against its own session log and the application's replay at two speeds; the diagnostic outputs. Full suite on CachyOS: 603 passed, 3 skipped, 3 failed. The three failures are the existing `tests/test_remote.py` ones (Python's multiprocessing resource tracker counted as a leftover worker), present on `main` before this phase; the baseline on `main` was 562 passed, 3 skipped, 3 failed.
- **Stand-in integration** (offline analysis of real recordings through the real analysis pass, CachyOS): 39 recordings used for calibration and 28 held out, each analysed a second time 20 or 10 dB quieter; both reference tracks of the brief, the second with the definitions already fixed (they measure alike as whole recordings: the main limitation found); one real recording put through the engine into a session and read back, identical to the direct analysis in all 8,559 frames; four older sessions recorded on Windows read back and correctly flagged as incomplete. Cost: 41 µs a frame beside 764 µs for the analysis pass.
- **Real-hardware validation: none.** Sonic Character has not been run during live playback, on Linux or Windows, and nobody has compared its values with what they hear. Not run on Windows at all: the code is plain Python and NumPy with no platform-specific part, but that is an expectation, not a test. The installed Arch package predates this phase and was left as it is; a wheel built from this branch contains the new package.

## 2026-11-28 addendum: Sonic Character, Phase B (live analysis and monitor)

Details: [SONIC_CHARACTER.md](SONIC_CHARACTER.md#phase-b-live-analysis-and-the-sonic-character-monitor). The three kinds of evidence, kept apart:

- **Automated tests** (`tests/test_character_live.py`, 25; `tests/test_character_monitor.py`, 12; generated frames and audio, offscreen): live and offline profiles identical for the same messages (also against `gmv character analyze` on the same file); batch sizes; history at sample times; pause, stop and restart; sessions, segments and restarts; empty input; low confidence; the bounded queue under a stalled worker; concurrent readers; clean shutdown; the monitor's display, redrawing and history; the visualizer's messages and state unchanged with the live analysis attached and with the monitor open. Full suite on CachyOS: 640 passed, 3 skipped, 3 failed; the three are the existing `tests/test_remote.py` failures (Python's multiprocessing resource tracker counted as a leftover worker on Linux), also present on Phase A's baseline (603 passed, 3 skipped, 3 failed). `ruff check` is clean.
- **Stand-in integration** (CachyOS, Ryzen 9 5950X, Python 3.14.10; the real engine at real-time pace on generated audio, in one process): with the live analysis 7.9–8.0% of one core against 7.2–7.4% without; analysis pass p95 1.08–1.11 ms with and 1.11–1.13 ms without; no dropped blocks or discontinuities in any run; 0 messages dropped by the live analysis, at most 8 waiting; memory 122.0 to 122.4 MB over 20 minutes of audio; the monitor's refresh and draw 3.4 ms, four times a second while open.
- **Real-hardware validation: first hands-on test, partial (2026-11-28).** The owner ran this branch on CachyOS with System audio (PipeWire) capture and the monitor open for about 23 minutes of real playback (70,301 frames, no dropped audio blocks, one capture gap handled as a new segment). On three familiar heavy, modern tracks the owner found force falling in a breakdown and returning after it, brightness steady while a vocal was audible, roughness matching throughout, density falling when the instruments stopped and left the vocal, and every value rising gradually through a calm opening; no major inaccuracy so far. Not yet covered: the pause test, the dropped-messages counter, a Long-window comparison of contrasting tracks, pace, regularity and dynamics, the visualizer with the monitor open. Not run on Windows. Details: SONIC_CHARACTER.md, "First hands-on test".

## 2026-11-28 addendum: Sonic Character, Phase C (character-responsive visuals)

Details: [SONIC_CHARACTER.md](SONIC_CHARACTER.md#phase-c-character-responsive-visuals). The three kinds of evidence, kept apart:

- **Automated tests** (`tests/test_character_visuals.py`, 24; `tests/test_character_renderers.py`, 12; one graphics-card test in `tests/test_radiant_plasma.py`; generated frames, offscreen): aggregation and coverage, stability, smoothness, determinism, each dimension's presentation property, intense against calm, the colour steps, every renderer drawing from the same response, picture-for-picture equality without it, the vocal layer only with a detected voice, the controls, and the shaders on the real graphics card. Full suite on CachyOS: 676 passed, 3 skipped, 4 failed. Three are the existing `tests/test_remote.py` failures on Linux. The fourth, `test_replay_runs_inside_the_same_window_with_original_times`, is the replay test already known to be timing-dependent on Linux (corrected in PR #1, which is not part of this stack); it failed once in the full run and passed 6 of 6 times alone. `ruff check` is clean.
- **Stand-in integration** (CachyOS, generated frames; `scripts/benchmark_character_visuals.py`): per frame at 1280×720, Spectrum bars 1.9 ms off and 1.6 ms on, Classic 3.9 and 4.5 ms, Radiant by QPainter 4.7 and 5.8 ms; Radiant on the RX 9070 XT with read-back 5.6 and 6.1 ms at 1920×1080, 9.6 and 10.2 ms at 2560×1440; the character's own work 95 µs per analysis frame. Pictures of each renderer without and with the character were made from the same generated moments and looked at; they are kept locally, not in the repository.
- **Real-hardware validation: none yet.** Nobody has watched character-responsive visuals during real playback. Not run on Windows.

## 2026-11-28 addendum: Sonic Character, Phase D (energy states, whole-picture effects, colours)

Details: [SONIC_CHARACTER.md](SONIC_CHARACTER.md#phase-d-energy-states-whole-picture-effects-and-colour-customization). The three kinds of evidence, kept apart:

- **Automated tests** (`tests/test_energy_states.py`, 24; `tests/test_colour_customization.py`, 22; one graphics-card test in `tests/test_radiant_plasma.py`; generated frames, offscreen): the five states and their thresholds, sudden entries and drops, hysteresis and the two waits, drum hits, rising faster than falling, determinism, `MusicalIntensity` left untouched, the response per state and by character, every renderer drawing the states differently with the plain picture unchanged, flashing limits, the colour configuration, themes and their protection, a restart and damaged saved data, hex/RGB/HSV agreement in the picker, live preview in the Colors window, and the whole-picture effects on the real graphics card. Full suite on CachyOS: 724 passed, 3 skipped, 3 failed; the three are the existing `tests/test_remote.py` failures on Linux. `ruff check` is clean.
- **Stand-in integration** (CachyOS, generated frames; `scripts/benchmark_energy_states.py`): per frame at 1280×720 with character-responsive visuals off, in Calm and in Explosive: Spectrum bars 1.5, 3.3 and 5.1 ms; Classic 3.5, 4.0 and 6.1 ms; Radiant by QPainter 4.9, 5.0 and 8.1 ms; the slowest frame during a change of state 8 to 10 ms. Radiant on the RX 9070 XT with read-back: 3.7, 4.1 and 4.1 ms at 1280×800; 6.3, 6.9 and 6.8 ms at 1920×1080; 10.6, 11.4 and 12.0 ms at 2560×1440. The energy states cost 5 µs per analysis frame. Python memory over 1,200 changes of state with colour edits rose by 0.8 MiB and levelled off. Pictures of every renderer in each of the five states were made from the same generated moment and looked at; they are kept locally, not in the repository.
- **Real-hardware validation: none yet.** Nobody has watched the energy states during real playback, so the six passages the task names (a quiet passage, a build, a moderate section, a heavy breakdown, a sudden entry, a sudden drop) have only been stood in for by generated frames. The Colors window has been driven by tests only, not by hand. Not run on Windows or on a Steam Deck.

## 2026-11-29 addendum: Steam Deck performance

Details: [STEAM_DECK_PERFORMANCE.md](STEAM_DECK_PERFORMANCE.md). The three kinds of evidence, kept apart:

- **Automated tests** (`tests/test_pacing.py`, 14; `tests/test_render_cost.py`, 14; the position pass in `tests/test_radiant_plasma.py`): the automatic frame rate's levels and when it steps; the onset waves as one picture against the same circles stroked; uniforms sent only when changed; the shared position pass; the noise guards; the unseen window. Whole suite on the Deck: 742 passed, 12 failed, 3 skipped; the 12 fail on the starting commit on the same machine as well (a slower CPU than the tests assume, Python's resource tracker counted as a leftover worker, two graphics-card thresholds).
- **Stand-in integration** (generated audio only; nothing captured, nothing played aloud): a generated 52 s band replayed through the real window, and read from a file at playing speed through the analysis process, the pipe and the window; shader pictures before and after compared off screen (largest difference 1 of 255).
- **Real-hardware validation** (one Steam Deck OLED, SteamOS Desktop Mode, its own 1280×800 90 Hz panel, docked, on mains): every timing in that document. Radiant 20 to 23 frames a second before, 42.5 (no Sonic Character) and a steady 30 (with it) after at full detail, a steady 45 at reduced detail; Spectrum bars and Classic with Sonic Character 81 to 84 before, 88 after; twenty minutes of the heaviest configuration with nothing dropped, no drift and flat memory. **Not validated:** real system-audio capture with music playing, Gaming Mode, on battery, without the dock, and the picture judged by its owner during real playback.

## 2026-11-29 addendum: gamepad navigation (Steam Deck)

Details: [STEAM_DECK_GAMEPAD.md](STEAM_DECK_GAMEPAD.md). Stacked on the Steam Deck performance phase. The three kinds of evidence, kept apart:

- **Automated tests** (`tests/test_gamepad_input.py`, 33; `tests/test_gamepad_navigation.py`, 27): what each button and stick means, repeat and dead zones, nothing counted that was held across a change of window; detection, removal and return of a controller through a stand-in for SDL; every control of the main window, Settings, the Colors window, the monitor, Qt's file and colour dialogs and the confirmations reached by directions alone and operated; focus given back when things close; capture left running by everything but A on Stop; the keyboard and mouse as before. Whole suite on the Deck: 803 passed, 12 failed (one a regression of this work, since corrected; eleven the performance branch's known failures on this machine), 3 skipped.
- **Simulated input** (a stand-in controller feeding the real manager, mapper and navigator): all of the navigation above, offscreen; and the same against the real application inside a nested Gamescope on the Deck's desktop, where the second windows, a dialog and a drop-down list came to the front, took the navigation and gave the focus back.
- **Real-hardware validation** (Steam Deck OLED, SteamOS Desktop Mode): the system's SDL loads and lists controllers as designed (none outside Steam, Steam's virtual gamepad with Steam's variable, the Deck's own with the override); the application runs with the reader; the focus ring and highlighted rows looked at on the Deck's 1280×800 panel; a controller at rest costs no measurable frames with a renderer at its limit (86.6 against 87.3 of 90). **Not validated: no button has been pressed on a real controller with this running, and it has not been started in Gaming Mode.** Steam's keyboard on a text field, the Steam and Quick Access buttons, and disconnecting and reconnecting are untested.
