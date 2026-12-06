# Gamepad navigation (Steam Deck)

Getting about the whole of Granular Music Visualizer with a game controller: on a Steam Deck
in Gaming Mode, its own buttons and sticks, with no mouse and no touch screen. The keyboard
and the mouse work as they did.

**This is a stacked phase.** The branch `feat/steam-deck-gamepad-navigation` starts from
`perf/steam-deck-optimization` (the Steam Deck performance phase, which itself starts from
Sonic Character phase D) and its pull request is against that branch, so that the two can be
tested together on the Deck. It reaches `main` only after the phases under it have.

**What has and has not been tested, in one place:** everything below was built and tested
with a stand-in controller and, on a real Steam Deck in Desktop Mode, with the real
controller library and the Deck's real screen. **Nobody has yet pressed a button on the
Deck with this running, and it has not been started in Gaming Mode.** That is the owner's
test, at the end of this document.

## The controls

| Steam Deck control | What it does |
|---|---|
| D-pad, left stick | Move the focus to the next control that way. On a slider, left and right change it |
| A | Press, tick, open or choose what has the focus. On a number: change it with the D-pad, then A again. On a text field: ask Steam for its keyboard |
| B | Back: close the menu or list, else the dialog, else the window (Colors, the Sonic Character Monitor), else Settings. With nothing to go back from, nothing |
| Y | The focused control's own menu, where it has one (a colour swatch of your own: remove it) |
| Right stick | Scroll what the focus is in |
| L1 / R1 | Previous / next tab of Settings (or of any window that has tabs) |
| L2 / R2 | Page up / page down |
| Start (☰) | Open or close Settings, from the main window |

X is not used. The Steam button and the Quick Access (…) button are never acted on, and
Steam + X (Steam's keyboard) is left to Steam. B never stops capture and never closes the
application: capture stops only when A is pressed on Stop.

Settings → Input shows whether a gamepad is detected and which, has "Gamepad navigation"
(on by default) to switch it off, and "Show the controls", which opens this table as a
window. While a gamepad is in use the word "Gamepad" shows in the top bar. Nothing else is
drawn on the visualizer.

## The input library, and why

**SDL's GameController interface, through the SDL library the system already has**
(`gmv/gamepad/sdl.py`, by `ctypes`). No package was added to the project.

- It is what Steam Input is made for. In Gaming Mode Steam shows a program one virtual
  gamepad carrying the Deck's controls in the layout chosen for it, hides the physical
  device, and tells SDL so through the environment it starts the program with. Reading SDL
  is reading what Steam intends the program to see.
- SDL names every controller's buttons and axes the same way (A, B, the D-pad, the left
  stick, the triggers), whatever the device. Nothing in GMV knows a device path, an event
  code or a controller's name.
- SteamOS ships it (`libSDL2-2.0.so.0`: SDL 3 through its SDL 2 interface, version 2.32.70
  on the Deck used here), and so do the current desktop distributions, so there is nothing
  to install and nothing to package.
- Qt's own gamepad module is not part of Qt 6 or of PySide6-Essentials. A Python binding
  package (PySDL2, pygame) would add a dependency to wrap the dozen functions used here.

Where there is no SDL library (Windows, unless one is beside the program or the optional
`pysdl2-dll` package is installed), Settings → Input says so and everything else works.
`GMV_SDL_LIBRARY` names a library to use instead.

### On a Steam Deck outside Gaming Mode

SDL can also read the Deck's controls directly, beside Steam. That is switched off
(`SDL_JOYSTICK_HIDAPI_STEAMDECK=0`): in Desktop Mode Steam turns the same presses into arrow
keys, Enter, Escape and mouse movement, and a program that read them directly as well would
act on every press twice. So:

- **Started by Steam** (Gaming Mode, or a Steam shortcut in Desktop Mode): the gamepad is
  Steam's virtual one, and this navigation is used.
- **Started from the desktop's menu in Desktop Mode:** no gamepad is listed. The Deck's
  controls arrive as keys from Steam's desktop layout, and the keyboard navigation here
  (arrows on buttons, Enter, Escape, Tab) is what they drive.

`GMV_GAMEPAD_DECK_DIRECT=1` reads the Deck's controls directly, for a Deck with no Steam
running.

## How it works

Three parts, none of which touches capture, analysis or drawing (`src/gmv/gamepad/`):

| Part | What it does |
|---|---|
| `sdl.SdlPads` | The first attached game controller, read without waiting. A controller that goes away is let go of at once (no stale handle); the next one that appears, the same one back or the one Steam made in its place, is opened |
| `manager.Reader`, `manager.GamepadManager` | A thread of its own asks the library for the state: 60 times a second while the controller is in use, 20 once it has rested three seconds, twice a second while there is none (which is how one is found). Only a changed state is passed to the interface's thread. The manager there runs a timer only while something is held that acts as time passes |
| `mapping.Mapper` | Buttons and sticks to actions. A press counts once. Directions repeat after 0.42 s, then every 0.12 s, one step per update however late. The left stick counts as pushed beyond 0.6 and let go below 0.4; the right stick is at rest within 0.25. What is already down when input starts, when the window in front changes or when the application comes back to the front counts for nothing until let go |
| `navigation.Navigator`, `navigation.FocusRing` | One navigator for every window, dialog and menu Qt shows. Acts on what is in front: an open menu or list first, then a modal dialog, then the window |

**Where a direction leads.** Left and right stay in the row. Up and down go to the nearest
control in line; a control off to the side that lies wholly between is taken first, so that
nothing can be stepped over and left unreachable. Controls scrolled out of sight in the same
scroll area count and are scrolled into view; nothing hidden, disabled or out of sight ever
gets the focus. After scrolling with the stick, if the focused control has left the view the
focus moves to the nearest one showing.

**The focus ring.** A bright amber frame, three pixels, round whatever has the focus; cyan
while a number is being changed. It appears with the first controller or keyboard-navigation
input (that first press only shows it) and goes when the mouse is used. The current row of a
drop-down list or a menu is drawn in solid cyan (it was not distinguishable before, for the
keyboard either).

**Focus when things open and close.** The application starts on Start. Opening Settings
puts the focus on its first control; closing it gives the focus back to where it was.
Dialogs open on their default button and give the focus back when they close; a window or
dialog that comes to the front with no focused control gets one.

**File dialogs.** While a gamepad is in use, file dialogs are Qt's own instead of the
system's: the system's belongs to another program, which a controller here cannot reach.
Without a gamepad the system's dialog is used as before.

**Text.** A on a text field asks Steam for its on-screen keyboard (only when Steam started
the program); Steam + X does the same. Nothing of GMV's own was made for typing.

**Keyboard.** Unchanged, with two additions that the controller's navigation shares: arrow
keys on a button or tick box move the focus by where things are, and Enter presses the
focused button as Space does. Sliders, drop-downs, text fields and radio buttons keep their
own arrow keys.

## What is covered

| Window or dialog | Reached by directions alone | Operated |
|---|---|---|
| Main window: top bar (instrument layers, sections, Expressive, Character, Start/Stop, Settings) | all | yes |
| Settings: every section, with every fold open (129 controls with the top bar) | all | tick boxes, sliders, numbers, drop-downs, text fields, the lanes menu, folds, colour swatches |
| Colors window (themes, effects list, colour grid, picker) | all 66 | themes, the effects list, numbers, swatches; delete with its confirmation |
| Sonic Character Monitor | both controls | the window choice, Close, B |
| Gamepad controls window | Close | A, B |
| File dialog (Qt's): places, folder list, name, type, buttons | all | walk the list, open a file, cancel |
| Colour dialog (Qt's, for Radiant's palette) | all but the two pointer-only fields | the colour grids, numbers, #rrggbb, OK, Cancel |
| Confirmations and name prompts (Qt's) | all | A on a button, B as cancel |

Not operable with a controller, and why:

- **Dragging the upper edge of a section** (Timeline, Details, Notes) to resize it: pointer
  only. The sections are shown and hidden with their buttons, and Settings has Reset layout.
- **The colour field and the hue bar** of the Colors window and of Qt's colour dialog:
  pointer only. The hue, saturation, value, red, green, blue numbers and the #rrggbb field
  beside them set the same colour.
- **"Open folder"** (Sessions) asks the system's file manager, another program.
- **The excerpt review tool** (`gmv-review`) is a separate desktop program and was not
  part of this work.

## Cost

Measured on the Steam Deck, the real application full screen on its own panel replaying the
generated session with Classic and Sonic Character (the renderer nearest its limit: 88 of 90
frames a second), 30 s each, twice:

| | Frames a second | Frame interval p95 / p99 (ms) | Window CPU (% of a core) |
|---|---|---|---|
| No gamepad support at all | 86.8, 87.7 | 13.8 / 16.4, 13.4 / 14.6 | 113, 115 |
| Gamepad support on, Steam's virtual gamepad attached and at rest | 86.7, 86.4 | 13.5 / 14.9, 13.6 / 15.1 | 119, 120 |
| Settings open and scrolled all the time by the program, no gamepad support (the control) | 58.0, 58.0 | 23.0 / 24.1, 23.0 / 24.1 | 106, 104 |
| Settings open, a controller in constant use (a direction every 0.15 s, the right stick scrolling throughout) | 77.5, 77.0 | 17.0 / 22.4, 17.4 / 22.5 | 119, 118 |

A controller at rest costs no frames that can be told from the difference between two
identical runs, and about five hundredths of one core. Using Settings while a renderer at
its limit draws costs frames with or without a controller: it is the window repainting
Settings as it scrolls, which the last two rows show from both sides (the automatic frame
rate stepped down to 45 in all four of those runs, as it is meant to, and comes back by
itself). The navigation's own work in the last row was 1.3 s of 30 s, about 1.5 ms a step.

Two things were found by measuring and changed before these figures: a filter on the whole
application (called for every paint and timer event) and a read that made some twenty calls
into the library each cost about one frame a second at rest. The navigator now hears only
the windows' key and mouse presses, and a read makes two calls unless something happened.

Reading the controller: 0.05 ms a read at rest, 0.17 ms when the whole state is asked for,
on its own thread. Nothing runs per frame.

## Validation

**Automated tests.** `tests/test_gamepad_input.py` (33: buttons, directions and their
repeat, the stick's dead zone, triggers, scrolling, what is held across a change of window,
the manager and its thread, the reader's cadence, SDL through a stand-in) and
`tests/test_gamepad_navigation.py` (27: every window listed above, driven through the real
manager and navigator). The whole suite on the Deck: 803 passed, 12 failed, 3 skipped;
`ruff check` passes.

Of the 12, one was a regression of this work (an existing test of the weights dialog, which
calls the file dialog in a way the first version of the gamepad change no longer matched);
it was corrected, so that without a gamepad the file dialog is called exactly as before, and
that test file passes. The other 11 are the failures the performance branch already has on
this Deck, unchanged: seven that assume a faster processor (`test_visualizer.py` 2,
`test_app.py` 1, `test_platform_app.py` 2 to 4), three that count Python's own helper
process as a leftover worker (`test_remote.py`), two graphics-card thresholds
(`test_radiant_smoke.py`). See STEAM_DECK_PERFORMANCE.md.

**Simulated input.** Every navigation result above comes from a stand-in controller: states
fed to the real manager, mapper and navigator, driving the real windows offscreen. The SDL
reader is tested against a stand-in for the library (detection by kind, removal, the one made
in its place, a library that will not start or is not there).

The same stand-in controller was run against the real application **inside a nested
Gamescope** on the Deck's desktop (`gamescope -W 1280 -H 800 -- …`; Gamescope is the
compositor Gaming Mode uses, and GMV chose Qt's X11 plugin there as designed). The Sonic
Character Monitor, the Colors window, the controls dialog and a drop-down list each came to
the front, took the navigation, and gave the focus back to the control they were opened
from. This is Gamescope on the desktop, not Gaming Mode, and not a real controller.

**Real hardware (Steam Deck OLED, SteamOS, Desktop Mode, docked, on mains).**

- The system's SDL (2.32.70) loads, starts on the reader's thread and lists controllers as
  designed: nothing when started outside Steam; "Steam Virtual Gamepad" with the variable
  Steam sets for what it starts; "Steam Deck Controller" with `GMV_GAMEPAD_DECK_DIRECT=1`.
  Its state reads (buttons up, sticks centred).
- The application starts and runs with the reader, full screen on the Deck's panel; the
  focus ring, the highlighted list row and the Input section were looked at in pictures
  taken from the running window at 1280×800.
- The cost figures above.

**Not validated:**

- **No button was pressed.** The Deck had no keyboard or mouse attached and nobody at its
  controls during this work; real presses, repeat timing in the hand and stick feel are
  untested.
- **Gaming Mode.** Not started there: detection of the Deck's controls through Steam Input,
  how Gamescope shows the second windows and the dialogs, Steam's keyboard on a text field,
  the Steam and Quick Access buttons, disconnecting and reconnecting.
- **Other controllers**, Windows, and a desktop Linux PC.

## Known limitations

- In Desktop Mode, started from the menu, the Deck's controls are Steam's keys and mouse,
  not this navigation (see above).
- A controller connected to a desktop PC while Steam is running may be given a desktop
  layout by Steam as well, and then presses act twice. Settings → Input switches gamepad
  navigation off.
- On the Deck's panel Settings is a little too narrow for some rows: the "Choose…" buttons
  and the right edge of some fields are cut off (and the ring with them). This is so on the
  branch this one starts from, was not changed here, and they work when focused.
- Rows of a menu with tick boxes close the menu when chosen, as with the mouse.
- "Pick Screen Color" in Qt's colour dialog needs a pointer.

## The owner's test

On the Steam Deck. Expect about fifteen minutes. Nothing here needs a mouse or the touch
screen once GMV is in the Steam library; adding it there does (step 1).

**Before: put this branch in the Steam library (Desktop Mode, once).** The installed GMV is
not touched. In Steam: Games → Add a Non-Steam Game to My Library, tick **GMV gamepad test
(branch)** in the list, Add Selected Programs. Then Return to Gaming Mode. (That entry starts
`scripts/steam_launch.sh` of this checkout; on the Deck used for this work it was added to
the application menu as `~/.local/share/applications/gmv-gamepad-test.desktop`, which can be
deleted when the test is over. On another machine, add `scripts/steam_launch.sh` with
Browse.) What the program says when started from Steam is in
`~/.cache/gmv-steam-launch.log`, with the controller variables Steam set.

**In Gaming Mode:**

1. Start music in something first (so there is sound to capture). In the Library, under
   Non-Steam, start **GMV gamepad test (branch)**. **Expect:** GMV opens full screen.
2. Press the D-pad once. **Expect:** an amber frame appears round **Start**. Nothing starts.
3. D-pad left and right along the top bar. **Expect:** the frame moves one button at a time,
   stops at each end. Press **A** on Vocals: the vocals layer hides; A again: it is back.
4. Press **Start (☰)**. **Expect:** Settings slides in, the frame is on Capture. The word
   "Gamepad" is in the top bar.
5. D-pad down through Settings to the bottom, then **R1** and **L1**. **Expect:** the list
   scrolls to keep the frame in view; R1 and L1 jump from section to section. Try the
   **right stick** (scrolls) and **L2 / R2** (page).
6. In Visualizer: **A** on Layout, D-pad to the other choice (it turns solid cyan), **A**.
   **Expect:** the picture changes. Open it again and press **B**: it closes, nothing changes.
7. On Smoothing: D-pad **left / right**. **Expect:** the slider moves. On "Show beats…":
   **A** ticks and unticks it.
8. In Advanced, on the first number of "Window / hop (ms)": **A** (the frame turns cyan),
   D-pad up twice, down twice, **A** (amber again). **Expect:** the number goes up by two and
   back, and the D-pad moves the focus again afterwards.
9. On "Band edges": **A**. **Expect:** Steam's keyboard opens (if not: Steam + X). Type a
   character, delete it, close the keyboard.
10. In Audio source set Capture to "Audio file", go right to **Choose…**, **A**. **Expect:**
    a file window. Move about in it with the D-pad, **B** to cancel. Set Capture back.
11. In Input: **A** on "Show the controls". **Expect:** the list of controls; **B** closes it.
12. In Appearance: **A** on "Customize colors…". **Expect:** the Colors window. Move about,
    **B** closes it and you are back in Settings.
13. **B**. **Expect:** Settings closes, the frame is back on the top bar. **B** again:
    nothing happens.
14. Go to **Start**, **A**. **Expect:** the visualizer follows the music. Open Settings,
    change something, close it. **Expect:** the picture and sound never stutter and capture
    keeps running. Go to **Character**, **A**: the monitor opens; **B** closes it.
15. Go to **Stop**, **A**. **Expect:** it stops.
16. Press the **Steam** button and the **…** button. **Expect:** Steam's own menus, as with
    any game, and GMV carries on when they close.
17. Exit GMV from the Steam menu, start it again. **Expect:** the same: step 2 works.
18. If you can: in the … menu or Controller settings, reorder or disconnect the controller
    and reconnect it while GMV runs. **Expect:** navigation works again without restarting.

**In Desktop Mode** (keyboard and mouse): start GMV from the same Steam entry or from a
terminal, and use it as you normally do. **Expect:** nothing different with the mouse; Tab
moves between controls as before; no frame appears until you press Tab or an arrow key.

**Please report:** which step, if any, did not do what "Expect" says; anything the focus
could not reach or got lost on; whether the frame is easy to see at arm's length; whether
the repeat when holding a direction feels too slow or too fast; and whether sound or picture
stuttered at any point.

## In the combined build: Settings as tabs

In `test/latest-combined` (this work joined with the Song Profile Editor line, which has
Settings as a full page of tabs) each section of Settings is a tab. There **L1 / R1** go to the
previous or next tab, with the focus on its first control; on the tab bar, **left / right**
also change tabs, and **down** goes into the tab. Settings appears at once instead of sliding
in, and opens on the tab it was last on. The navigator never stops on a tab page itself, only
on its tab bar and controls. `tests/test_gamepad_navigation.py` checks every control of every
tab is reached by directions alone. Steps 4 and 5 of the manual test above describe the old
single list.
