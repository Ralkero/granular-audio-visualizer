# Steam Deck performance: baseline, changes, results

What Granular Music Visualizer costs on a Steam Deck, what was changed to make it cheaper,
and what was measured before and after. Everything here was measured on one Steam Deck; the
three kinds of evidence are kept apart in "Validation" below. The result files are in
`docs/evaluation/steam_deck/` (figures only: no audio, no session, no path, no track).

## The machine and how it was set up

| | |
|---|---|
| Device | Steam Deck OLED: AMD custom APU (4 cores / 8 threads, Radeon graphics, the driver's "vangogh" family), 16 GB shared memory, 1280×800 internal panel at 90 Hz |
| System | SteamOS (kernel 7.2.7-valve2 "neptune"), Mesa 26.1.2 `radeonsi`, OpenGL 4.6, KDE Plasma desktop session on Wayland (Desktop Mode) |
| GMV | Python 3.14.10, PySide6 / Qt 6.12, run from a checkout with its own environment; the installed package was not touched |
| Power | Docked and on mains the whole time (battery 97%, not charging), CPU governor `powersave`, energy preference `balance_performance`, 15 W package limit. All of these are the system's own settings: nothing was changed |
| Displays | The Deck's own panel (1280×800, 90 Hz) and an external 1920×1080 60 Hz display on the dock. Every figure below is the window full screen on the Deck's own panel unless it says otherwise |

Nothing was installed on the system and no system setting was changed: no power profile,
power limit, graphics clock, fan curve, refresh rate, audio routing or volume. Power is the
package power the graphics driver reports (`amdgpu` `power1_average`, the whole chip: CPU,
graphics and memory controller), read without privileges; it moves by about a watt between
identical runs, so small differences in it mean nothing. No sound was played aloud.

## How it was measured

| Tool | What runs | Evidence |
|---|---|---|
| `scripts/deck_fixture.py` | Makes the workload: a 52 s generated band (quiet, building, driving, dense, a sudden quiet, a sudden return) analysed at playing speed into a session. Fixed seeds: the same audio every time | - |
| `scripts/benchmark_deck.py` | Replays that session through the real window, full screen on the Deck's panel, one configuration after another, sampling the device (graphics load and clock, package power, temperature, fan, the process's CPU and memory). `--src` measures another checkout with the same script | Real hardware, generated workload, no capture or analysis running |
| `scripts/benchmark_live.py` | The whole application path: the generated audio file read at playing speed, analysed in the analysis process, sent over the pipe, drawn by the real window. Reports the worker's own figures and anything dropped on the way. `--live` captures the system's output instead | Real hardware; the capture device is stood in for by a file |
| `scripts/profile_radiant_passes.py` | Each Radiant shader pass alone, off screen at 1280×800, with a forced finish: the graphics card's time per pass in three states (plain, calm, explosive) | Real hardware, synthetic picture |
| `scripts/idle_probe.py` | The window with no session, playing, minimised, shown again | Real hardware |

Each replay figure is 40 s measured after 4 s of warm-up; the before/after matrix was run
twice per configuration and the two runs are averaged. "Before" is this branch's starting
commit run through the same scripts (`--src`); "after" is this branch. Both used the
owner's own layout: radial or bars, the Timeline section shown, Details and Notes hidden.

To repeat it on a Deck (Desktop Mode, from a checkout with its environment):

```bash
python scripts/deck_fixture.py /tmp/gmv-fixture          # prints the session's path
python scripts/benchmark_deck.py --session SESSION --out /tmp/gmv-results --repeats 2 -- --sections timeline
python scripts/benchmark_live.py --file /tmp/gmv-fixture/deck_band.wav --theme radiant --character --fullscreen --screen eDP
python scripts/profile_radiant_passes.py
```

### A correction made on the way

The first matrix replayed a session that had been analysed as fast as the machine could.
A replay gives messages back as far apart as they were published, so that session played
its 52 seconds in five and the benchmark then measured a picture with no music in it. The
whole-application benchmark showed the difference (the graphics card took 12 to 17 ms a
frame there, 9 ms in the replay). The fixture is now analysed at playing speed and both
matrices were run again; only those runs are reported here.

## Baseline: where the time went

Replay, full screen on the Deck's panel, music playing, before any change:

| Renderer | Frames a second (of 90) | Frame interval p95 / p99 / max (ms) | Paint p99 (ms) | Graphics card per frame (ms) | Window CPU (% of a core) | Package power (W) | Memory (MiB) |
|---|---|---|---|---|---|---|---|
| Spectrum bars | 90.0 | 12.8 / 13.7 / 23 | 7.2 | - | 72 | 4.3 | 251 |
| Spectrum bars, Sonic Character | 84.2 | 15.6 / 17.8 / 23 | 15.9 | - | 117 | 6.2 | 268 |
| Classic | 90.0 | 12.8 / 13.5 / 15 | 10.0 | - | 90 | 4.6 | 237 |
| Classic, Sonic Character | 81.1 | 16.9 / 19.2 / 29 | 17.4 | - | 122 | 6.6 | 272 |
| Radiant, CPU fallback | 87.9 | 13.1 / 14.4 / 17 | 12.7 | - | 130 | 7.4 | 239 |
| Radiant | 22.9 | 56.2 / 59.8 / 63 | 4.6 | 32.6 | 33 | 6.5 | 326 |
| Radiant, Sonic Character | 20.1 | 62.8 / 66.1 / 68 | 4.0 | 37.6 | 26 | 6.4 | 330 |
| Radiant, Sonic Character at full strength, multicolour | 20.1 | 63.5 / 67.1 / 70 | 4.2 | 37.8 | 26 | 6.5 | 331 |

Ranked, with the evidence:

1. **Radiant's shaders: the graphics card took 33 to 38 ms a frame.** Asked for 90 frames a
   second, the Deck drew 20 to 23, unevenly (every frame took longer than 33 ms with Sonic
   Character on). The per-pass profile (ms, plain / calm / explosive picture) was: whole
   frame 35.7 / 34.4 / 43.3; filaments 13.1 / 6.2 / 27.2; instruments 8.0 / 9.5 / 10.0;
   formations 8.1 / 9.0 / 9.9; smoke 6.3 / 7.6 / 13.7; plasma field 4.7 / 5.5 / 6.3; core
   4.3 / 5.1 / 5.3; bloom and composite 0.7 to 1.4. The cost is arithmetic (noise worked
   out for every pixel of every pass), not memory traffic: it goes with the number of
   pixels and the bloom is nearly free.
2. **No frame rate the machine could hold.** The window asked for 90 whatever the picture
   cost, so Radiant's frames came 42 to 70 ms apart instead of evenly at a lower rate.
3. **Sonic Character's onset waves in the QPainter renderers.** In dense passages up to
   about 150 antialiased circles were stroked one by one, 10 to 38 ms in the worst frames
   (measured in the first matrix: 23 to 25 frames over 33 ms in 40 s, the longest 51 to
   58 ms). With music throughout, paint p99 was 16 to 17 ms of an 11.1 ms frame and the
   rate fell to 81 to 84.
4. **A window nobody can see was still animated** at the display's rate.

Not bottlenecks, measured and left alone: message intake (0.3 ms a frame; the backlog never
passed 5 messages), the analysis (2.2 ms per 20 ms frame in its own process, about a
quarter of one core), memory (240 to 340 MiB, flat), and Spectrum bars and Classic without
Sonic Character, which already held 90.

## Changes

| Change | Where | Picture |
|---|---|---|
| **Radiant: noise is not worked out where it is multiplied by nothing.** Each effect lives in a zone and behind a mask; where the mask is exactly zero, or what it would add is under a fifth of one step of an 8-bit display (`FAINT`), the noise behind it is skipped | `themes/radiant_gpu/shaders/*.frag`, `*.glsl` | The same: largest difference 1 step of 255 against the old shaders in every state compared |
| **Radiant: the moved position once per frame.** The warp, turbulence and onset waves that move every pixel were worked out again by each of the six passes; a small first pass now stores them and the others read them | `shaders/position.frag`, `common.glsl`, `renderer.py` | The same |
| **Radiant: a shader is told a number only when it has changed** | `renderer.py` (`_set`) | The same |
| **QPainter onset waves as one picture.** More than six circles are drawn as one image from a table of colour by distance from the centre, instead of a stroke each | `visualizer/window.py` (`ring_profile`, `Canvas.draw_waves`) | To the eye the same; mean difference under 1.5 of 255 against the stroked circles (tested) |
| **An automatic frame rate the machine can hold.** The rate chosen from the display, half or a third of it while more than three frames in ten come late, and up again when the work fits. A machine that holds its rate never leaves the first level | `visualizer/pacing.py`, `visualizer/window.py` | What is drawn at a moment of the music does not depend on the frame rate |
| **Frame rate: "Half the automatic rate (less power)"**, in Settings | `app/window.py`, `visualizer/window.py` | Fewer frames, each the same |
| **Radiant: Detail, Full or Reduced**, in Settings. Reduced draws the scene at half size instead of 0.7 before the composite | `app/window.py`, `visualizer/window.py` | Reduced is a little softer. Full is the default and is what it was |
| **A window the system is not showing ticks ten times a second.** Messages are still taken in, in order; nothing is painted | `visualizer/window.py` | Current the moment it is shown |

Nothing was changed in capture or analysis, and no message is dropped or skipped to make
the display faster. Desktop machines: the shader and wave changes cost them nothing and
draw the same picture; the automatic rate only steps down on a machine that is not holding
the rate chosen from its display; the two new settings change nothing until chosen.

## Results

### Before and after (replay, music playing, the Deck's own panel)

| Renderer | Frames a second, before → after | Frame interval p95 (ms) | Frames over 33 ms | Graphics card per frame (ms) | Paint p99 (ms) | Window CPU (% of a core) | Package power (W) |
|---|---|---|---|---|---|---|---|
| Spectrum bars | 90.0 → 90.0 | 12.8 → 12.7 | none | - | 7.2 → 7.0 | 72 → 71 | 4.3 → 4.5 |
| Spectrum bars, Sonic Character | 84.2 → 88.6 | 15.6 → 13.0 | none | - | 15.9 → 12.5 | 117 → 107 | 6.2 → 5.2 |
| Classic | 90.0 → 90.0 | 12.8 → 12.8 | none | - | 10.0 → 10.3 | 90 → 91 | 4.6 → 4.6 |
| Classic, Sonic Character | 81.1 → 87.8 | 16.9 → 13.4 | none | - | 17.4 → 12.8 | 122 → 111 | 6.6 → 6.1 |
| Radiant, CPU fallback | 87.9 → 87.9 (see below) | 13.1 → 13.1 | none | - | 12.7 → 12.6 | 130 → 130 | 7.4 → 7.9 |
| Radiant | 22.9 → 42.5 | 56.2 → 26.4 | 94% → none | 32.6 → 12.0 | 4.6 → 3.9 | 33 → 50 | 6.5 → 5.9 |
| Radiant, Sonic Character | 20.1 → 36.0 | 62.8 → 34.5 | 100% → 21% | 37.6 → 13.8 | 4.0 → 4.0 | 26 → 40 | 6.4 → 5.9 |
| Radiant, Sonic Character at full strength | 20.1 → 35.0 | 63.5 → 34.6 | 100% → 33% | 37.8 → 14.5 | 4.2 → 3.9 | 26 → 38 | 6.5 → 5.8 |

Memory did not change (236 to 334 MiB, by renderer). Radiant's CPU use went up because it
now draws nearly twice as many frames.

Per-pass time on the graphics card after the shader work (ms, plain / calm / explosive):
whole frame 12.9 / 12.9 / 21.5 (was 35.7 / 34.4 / 43.3); smoke 5.4 / 6.5 / 11.8;
plasma field 3.4 / 4.5 / 5.3; formations 3.4 / 4.0 / 4.8; filaments 3.6 / 2.9 / 6.2;
instruments 2.1 / 2.8 / 3.5; core 1.8 / 2.6 / 3.6.

**What Radiant does now, and what it does not.** Without Sonic Character the automatic
rate settles at 45 and the Deck draws 42.5: the work a frame takes (about 23 ms with the
wait for the display) is just over a 22.2 ms frame, so about one frame in ten waits one
more refresh. With Sonic Character the dense passages take longer and the rate settles at
30 frames a second, which it holds (see the long run below); the 36 in the table is the
average of a run that began at 45 and stepped down. **Radiant does not reach 90 frames a
second on this machine at any detail tried, and at full detail it does not hold 45 with
Sonic Character on.**

**The CPU fallback** held 88 in one run of the matrix and was stepped down to 45 in the
other after something else held the machine up for a second (average of the two: 78). That
was a fault in the first version of the automatic rate: a renderer whose frames are a
little long but were being held could not get back up. The step up was corrected to allow
that and a test covers it. Three more runs afterwards held 88.4, 87.4 and 88.0 with no
change of level (p95 13.0 to 13.3 ms); the figure in the table is theirs. The disturbance
did not happen again in those runs, so the correction itself has been exercised by the
test only, not on the device.

### Radiant, Detail: Reduced (replay, music playing)

| Renderer | Frames a second | Frame interval p50 / p95 / p99 / max (ms) | Graphics card per frame p50 / p95 (ms) | Package power (W) |
|---|---|---|---|---|
| Radiant | 45.4 | 22.2 / 24.2 / 25.3 / 26.3 | 6.7 / 7.8 | 5.4 |
| Radiant, Sonic Character | 45.2 | 22.2 / 24.4 / 25.8 / 28.1 | 7.7 / 9.4 | 5.4 |
| Radiant, Sonic Character at full strength | 45.2 | 22.1 / 24.6 / 26.2 / 28.0 | 8.1 / 9.9 | 5.4 |

A steady 45 frames a second, every frame within 28 ms, in every Radiant mode. The picture
is a little softer (the scene is drawn at half the panel's size instead of 0.7 and
enlarged); screenshots of the two were compared by eye and nothing is missing or
misplaced.

### Fixed lower rates (replay, music playing)

| Renderer | 90 (automatic) | 45 | 30 |
|---|---|---|---|
| Spectrum bars: package power, window CPU | 4.5 W, 71% | 4.2 W, 41% | 3.9 W, 29% |
| Classic, Sonic Character | 6.1 W, 111% | 4.3 W, 68% | 4.0 W, 48% |
| Radiant, Sonic Character (full detail) | - | 6.1 W, 39.5 fps, uneven | 5.4 W, 30.0 fps, even (p95 35.3 ms) |

Half the frames is about 40% less of the window's CPU time for the QPainter renderers and
up to 2 W less package power. These are package power on mains over 40 s runs: they say
which way and roughly how much, not how many minutes of battery.

### The whole application path

The generated audio read at playing speed, analysed in the analysis process, drawn by the
window (45 s each):

| | Radiant | Radiant, Sonic Character | Classic, Sonic Character | Spectrum bars |
|---|---|---|---|---|
| Frames a second (rate settled at) | 41.4 (45) | 34.8 (30) | 87.9 (90) | 90.0 (90) |
| Analysis time per 20 ms frame, p50 / p95 (ms) | 2.2 / 3.3 | 2.2 / 3.0 | 1.9 / 2.8 | 2.1 / 2.9 |
| Capture blocks dropped | 0 | 0 | 0 | 0 |
| Capture queue, most ever waiting | 2 | 2 | 2 | 1 |
| Capture to publication, p50 / p95 (ms) | 29.7 / 30.9 | 29.5 / 30.4 | 29.2 / 30.2 | 29.4 / 30.3 |
| Messages dropped (pipe, window, logger) | 0 | 0 | 0 | 0 |
| Window CPU / analysis CPU (% of a core) | 49 / 23 | 38 / 22 | 110 / 19 | 70 / 21 |
| Window / analysis memory (MiB) | 328 / 187 | 333 / 187 | 281 / 187 | 252 / 187 |

The analysis is not short of time on this machine and drawing does not disturb it: nothing
was dropped anywhere with any renderer.

### Twenty minutes

The most demanding configuration, through the whole application path: Radiant at full
detail with Sonic Character, the generated band repeated for 20 minutes 30 seconds, read
at playing speed, analysed in the analysis process, drawn full screen on the Deck's panel,
sampled every 30 seconds (`twenty_minutes_after.json`).

| | |
|---|---|
| Frame rate | Settled at 30 in the first half minute and stayed: 30.0 frames a second in every 30 s sample after the first, no further change of level |
| Frame interval | p50 33.3, p95 35.3, p99 36.4 ms; the longest of 37,129 frames 50.2 ms |
| Graphics card per frame | 13 to 18 ms throughout, no drift |
| Capture blocks dropped; messages dropped | 0; 0 |
| Analysis time per frame; capture to publication | p50 2.1, p95 2.9 ms; p50 29.5, p95 30.4 ms, as in the short runs |
| Temperature (chip / CPU) | 61 / 63 °C at most, in the first minutes; 55 to 58 °C from the fifth minute on |
| Fan | 2,360 to 2,570 rpm, steady |
| Package power | 5.8 W on average |
| Analysis process memory | 187.1 to 187.4 MiB: flat |
| Window process memory | 331.8 to 344.7 MiB, rising evenly by 0.33 MiB every 30 s. That rise is the benchmark's own record of every frame's timings (about 350 bytes a frame for 37,129 frames); a five-minute run of the same configuration keeping only the window's usual 1,800 went from 327.7 to 328.9 MiB and was level for its last ninety seconds |

Nothing slowed down, heated up or fell behind over twenty minutes.

### Idle and unseen

On the Deck's panel (`scripts/idle_probe.py`, six seconds measured per phase):

| | Frames a second | Timer ticks a second | Window CPU (% of a core) | Graphics load |
|---|---|---|---|---|
| Open, no session | 4 | 4 | 3 | 0% |
| Playing (Radiant) | 44.7 | 44.7 | 75 | 45% |
| Playing, minimised | 0 | 10 | 4 | 0% |

Minimised, nothing is drawn and every message is still taken in (none dropped). A Wayland
desktop does not let a program bring its own minimised window back, so the return was not
measured by the probe; that the pace resumes on the next tick once the window is shown is
covered by a test, and bringing it back by hand is on the owner's list.

## Recommended on a Steam Deck

- **Spectrum bars or Classic, with or without Sonic Character:** leave Frame rate on
  Automatic. They hold 88 to 90 frames a second.
- **Radiant:** set Detail to **Reduced** for a steady 45 frames a second in every mode. At
  Full detail it is sharper and runs at 42 uneven frames a second without Sonic Character
  and a steady 30 with it.
- **On battery:** Frame rate "Half the automatic rate" (45 on the Deck's panel) takes about
  40% off the QPainter renderers' CPU time. Nothing switches by itself on battery: that
  could not be tested (see below), so it is a setting, not a behaviour.

## Validation

**Automated tests.** `tests/test_pacing.py` (14: the levels, stepping down and up, the
holds, a disturbance, a view that waits for the display) and `tests/test_render_cost.py`
(14: the waves as one picture against stroked circles, uniforms sent once, the position
pass, the noise guards, the unseen window). `tests/test_radiant_plasma.py` and `tests/plasma_gpu_probe.py`
know the position pass and its buffer. The whole suite on this Deck: 742 passed, 12 failed,
3 skipped (one more test, for the unseen window, was added afterwards and passes).
`ruff check` passes.

The twelve failures are the same tests that fail on this Deck on the starting commit
(checked by running them on an untouched copy of it); they were left alone:

- `test_visualizer.py` (2), `test_app.py` (1) and `test_platform_app.py` (2 to 4 of its file formats, varying from run to run):
  they expect one frame to take in a backlog that the 6 ms intake budget takes several
  frames to take in on this slower CPU. Nothing is skipped; the tests assume a faster machine.
- `test_remote.py` (3): they expect no Python child process left after the worker stops and
  find Python's own `multiprocessing` resource tracker, which Linux starts and Windows does
  not. Not a worker left behind.
- `test_radiant_smoke.py` (2): one expects exactly no difference in the smoke before a
  beat's wave arrives and finds 0.00003 of 255 on this graphics driver; one expects the
  smoke pass under 6.0 ms at 1920×1080 and measures 6.02 to 6.07 on this graphics card.

**Simulated or stand-in.** Every workload above is generated audio, replayed or read from
a file at playing speed. Shader pictures were compared before and after off screen
(largest difference 1 of 255).

**Real hardware.** All timings above are this Steam Deck drawing on its own panel in
Desktop Mode. Pictures were taken from the running window at eight moments of the generated
band (quiet, building, dense, the sudden quiet, the return) for Radiant at Full and Reduced
detail and for Classic, all with Sonic Character, and looked at: the smoke, formations,
bolts, onset waves, core and the colour change between passages are all there, and Reduced
is the same picture a little softer. Nobody has yet watched it with real music: that is
the owner's test.

## Not done, and what remains

- **Real system-audio capture was not measured.** No music was played during this work
  (nothing is played aloud by these tools, and the system's audio was not touched), so the
  PipeWire capture path with real playback is untested here. `benchmark_live.py --live`
  measures it while something is playing.
- **Gaming Mode (Gamescope) was not tested.** Everything is Desktop Mode.
- **On battery was not tested.** The Deck was docked and on mains throughout, so there is
  no battery discharge figure and no battery-life claim; package power on mains is the
  only power evidence.
- **Not docked was not tested.** An external display was attached throughout.
- **Radiant at 90 frames a second is out of reach** on this graphics card: at a scene scale
  of 0.5 the Deck drew 70 of 90 in the picture with no music, and it took 0.35 to reach 88.
- **Radiant at full detail with Sonic Character holds 30, not 45.** The smoke is now the
  largest pass. Making it cheaper without changing the picture was not found; drawing it at
  a lower resolution than the rest would be the next thing to try, and would need the
  picture judged again.
- **Frames are not locked to the display's refresh.** The window's timer and the display
  are separate clocks; an attempt to tie them gave uneven frames and was not kept.
- **Start-up time** (the analysis process starting, the shaders compiling on the first
  Radiant frame) was not measured.

## Recommended next

1. The owner's test on the Deck with real music (the steps are in the pull request), which
   is also the first measurement of real capture there: `benchmark_live.py --live` while
   something plays.
2. The same in Gaming Mode, and on battery away from the dock, with the battery's own
   discharge figure.
3. If Radiant at full detail should hold 45 with Sonic Character: the smoke pass at a lower
   resolution than the rest, judged by eye before it is adopted.
