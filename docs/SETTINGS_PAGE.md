# Settings as a full page of tabs

The settings were a 440-pixel drawer at the right edge with every section in one long column.
It had become cramped. Settings is now a page that fills the window below the top bar, with
one tab per section. Nothing was added to or removed from the settings themselves.

## What changed

- **Settings** in the top bar opens the page; the button then reads **Close settings**.
  **Close** on the page and **Esc** also return to the visualizer.
- Tabs, in the order the sections had: **Audio source**, **Analysis**, **Visualizer**,
  **Instrument layers**, **Sessions**, **Diagnostics**, **Advanced**. Each tab scrolls by
  itself when its content is taller than the window.
- The controls sit in a centred column at most 860 pixels wide, so they do not stretch across
  a wide screen. On a narrow window the tab bar scrolls.
- The page reopens on the tab it was left on (until GMV closes).
- The top bar stays visible and usable: status, instrument chips, Start/Stop, Apply.
- Opening the page never stops or restarts analysis, as before. Every control, saved setting
  and default is unchanged; settings saved by earlier versions load as before.

**A consequence to know:** the page covers the picture, where the drawer covered only its
right edge. A change on the Visualizer or Instrument layers tab applies at once, as before,
but is seen only after closing the page.

## Design

`gmv.app.window.SettingsDrawer` keeps its name, its `build_` methods and every control
attribute, so the rest of the code, the tests and the branches still in review keep working.
`heading(title)` used to add a heading row to the one form; it now opens a new tab (a scroll
area with its own `QFormLayout`) and points `self.form` at it, so a section's rows land on
its tab without the section changing. `drawer.tabs` is the `QTabWidget`; `drawer.forms` maps
each section title to its form. The slide animation is gone: the page is placed over the
visualizer view's geometry and follows the window's size.

A section added by another branch (a `build_` method that calls `heading`) becomes a tab by
itself. A branch that adds a control to an existing section adds it to that section's tab.

## Tests

- **Automated** (`tests/test_app.py`, offscreen Qt, no audio hardware): the seven tabs in
  order, each with its own controls and none empty; the page fills the window below the top
  bar and follows a resize; changing tab shows that section only; it reopens on the last tab;
  Esc closes it; opening, using and closing it during a running analysis leaves the analysis
  alone. `tests/test_platform_app.py` reads the source rows from the Audio source tab.
- **Full suite** (CachyOS): 562 passed, 3 skipped, 4 failed: the 3 known `tests/test_remote.py` failures on Linux and the known timing-dependent replay test in `tests/test_platform_app.py` (it passed 6 runs of 6 alone and in the run before; pull request #1 fixes it). `ruff check .` clean.
- **Rendered offscreen** at 1920×1080 and looked at (Visualizer and Instrument layers tabs):
  a stand-in for a screen, not a real one.
- **Real hardware:** not yet seen on a real screen by the owner.

## Known limits

- Built from `main`, so it shows main's seven sections. The sections and buttons of branches
  not yet merged (Sonic Character's Appearance, the Media sessions button) appear when those
  branches are merged or updated onto this one.
- No live preview of visual changes while the page is open (see above).
- Tab bar and content are not laid out differently for a handheld-sized screen.

## Manual test (the owner)

1. Launch GMV from this branch and click **Settings**: the page fills the window below the
   top bar, with seven tabs.
2. Click through every tab: each shows its own section, nothing is cut off, and long tabs
   scroll.
3. Start playback and capture, open Settings, change something on **Visualizer** (for example
   Layout), close with **Esc**: the picture shows the change and analysis never stopped.
4. Reopen Settings: it is on the tab you left.
5. Resize the window, and try full screen (F11): the page follows.
6. Close and reopen GMV: your settings are as you left them.

Report anything cramped, cut off, hard to find, or that you would rather see on another tab.
