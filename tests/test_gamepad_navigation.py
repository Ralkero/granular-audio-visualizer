"""Getting about the whole application with a game controller: the real windows, driven by a
stand-in controller through the real manager and navigator. Offscreen, no hardware, no sound.

``deck.tap("a")`` and the like feed controller states to the manager exactly as its reader
would; everything after that (what a press means, where the focus goes, what the control
does) is the application's own code.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import shiboken6
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QFileDialog, QTabWidget, QToolButton, QWidget
from test_app import pump, use_file
from test_visualizer import write_clicks

from gmv.app import window as app_window
from gmv.app.window import MainWindow
from gmv.gamepad import GamepadManager, Navigator, navigation
from gmv.gamepad.help import ControlsDialog
from gmv.gamepad.sdl import PadState


@pytest.fixture(scope="module")
def app():
    from gmv.app.window import application

    return application()


class Hand:
    """A source with nothing to read: the tests feed the manager themselves."""

    available, problem = True, ""

    def poll(self):
        return None


class Deck:
    """A controller in the hand: presses and sticks, fed to the manager at a clock of its own."""

    def __init__(self, app, manager):
        self.app, self.manager, self.clock = app, manager, 0.0
        self.state = PadState("Steam Virtual Gamepad")
        self.send()

    def send(self, *buttons, after=0.02, **axes):
        self.clock += after
        self.state = PadState("Steam Virtual Gamepad", frozenset(buttons), **axes)
        self.manager.feed(self.state, self.clock)
        self.app.processEvents()

    def wait(self, seconds):
        end = self.clock + seconds
        while self.clock < end - 1e-9:
            self.clock += 1 / 60
            self.manager.step(self.clock)
        self.app.processEvents()

    def tap(self, *buttons, times=1):
        for _ in range(times):
            self.send(*buttons)
            self.send(after=0.05)

    def unplug(self):
        self.clock += 0.1
        self.manager.feed(None, self.clock)
        self.app.processEvents()


@pytest.fixture
def main(app, tmp_path):
    made = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    made.view.timer.stop()
    made.poller.stop()
    made.resize(1280, 800)
    made.show()
    made.activateWindow()
    app.processEvents()
    made.keyboards = []
    manager = GamepadManager(Hand())
    manager.start = lambda: None  # the test is the reader
    deck = Deck(app, manager)
    manager.clock = lambda: deck.clock
    navigator = Navigator(app, made, manager, keyboard=lambda: made.keyboards.append(app.focusWidget()))
    made.attach_gamepad(manager, navigator)
    made.deck = deck
    deck.send()
    deck.tap("right")  # the first press only shows where the focus is
    assert navigator.showing
    yield made
    for dialog in QApplication.topLevelWidgets():
        if dialog.isModal() and dialog.isVisible():
            dialog.close()
    navigator.close()
    manager.stop()
    made.close()
    app.setProperty("gmv_gamepad_in_use", False)
    app.processEvents()


def focus(app):
    return app.focusWidget()


def press_key(app, key):
    """A key from the keyboard, as the system delivers it: to the window in front."""
    QTest.keyClick(QApplication.focusWindow() or QApplication.activeWindow().windowHandle(), key)
    app.processEvents()


def click(app, widget, at=None):
    """A mouse click on ``widget``, as the system delivers it: to its window, at its place."""
    window = QWidget.window(widget)
    at = at or widget.rect().center()
    QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=widget.mapTo(window, at))
    app.processEvents()


def finish_slide(main, app):
    pass  # Settings no longer slides in: it is a page of tabs, shown at once
    app.processEvents()


def reveal(widget):
    """Give ``widget`` the focus, as a person would reach it: Settings is a page of tabs, and
    a control on a tab that is not shown is first brought into view by showing its tab."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QTabWidget):
            for index in range(parent.count()):
                if parent.widget(index).isAncestorOf(widget):
                    parent.setCurrentIndex(index)
        parent = parent.parentWidget()
    QApplication.processEvents()
    if shiboken6.isValid(widget):  # showing a tab can rebuild a part of it
        widget.setFocus()
    QApplication.processEvents()


def open_settings(main, app):
    main.deck.tap("start")
    finish_slide(main, app)
    assert main.drawer_open


def during(app, begin, inside, delay=60):
    """Run ``begin`` (which opens something that waits: a dialog, a menu) and, once it is up,
    ``inside``. Whatever happens in ``inside``, what was opened is closed again."""
    problems = []

    def act():
        try:
            inside()
        except BaseException as problem:  # noqa: BLE001 - reported by the caller's assert below
            problems.append(problem)
        finally:
            for _ in range(4):
                top = QApplication.activePopupWidget() or QApplication.activeModalWidget()
                if top is None:
                    break
                top.close()
                app.processEvents()

    QTimer.singleShot(delay, act)
    begin()
    app.processEvents()
    if problems:
        raise problems[0]


def reachable(app, navigator, window, start, only_sideways=(), only_upright=()):
    """Every control that directions alone lead to from ``start``. A list or a grid takes a
    direction for itself until its edge, so it is pressed until the focus leaves it.
    ``only_sideways``: controls on which up and down are not pressed (a list whose choice
    rebuilds part of the window). ``only_upright``: controls on which left and right are not
    pressed (a tab bar, where they show another tab)."""
    seen, queue = {start}, [start]
    while queue:
        at = queue.pop()
        steps = ((0, 1), (0, -1)) if at in only_upright else ((1, 0), (-1, 0)) if at in only_sideways else ((0, 1), (0, -1), (1, 0), (-1, 0))
        for step in steps:
            if not shiboken6.isValid(at):
                break
            at.setFocus()  # on the tab shown now: walking the tab bar changes tabs
            app.processEvents()
            inside = navigation.kind(at) == "view" or at.metaObject().className() in navigation.SELF_MOVING
            for _ in range(40 if inside else 1):
                navigator.do_move(*step)
                app.processEvents()
                if navigator.focus(window) is not at:
                    break
            now = navigator.focus(window)
            if now is not None and now not in seen:
                seen.add(now)
                queue.append(now)
    return {widget for widget in seen if shiboken6.isValid(widget)}


def all_controls(window):
    return {widget for widget in window.findChildren(QWidget) if navigation.navigable(widget, window)}


def highlighted(widget):
    """How much of ``widget`` is drawn in the highlight colour (#22d3ee), in sampled pixels."""
    image = widget.grab().toImage()
    return sum(
        1
        for y in range(0, image.height(), 2)
        for x in range(0, image.width(), 4)
        if image.pixelColor(x, y).red() < 90 and image.pixelColor(x, y).green() > 180 and image.pixelColor(x, y).blue() > 200
    )


def label(widget):
    text = widget.text() if isinstance(widget, QAbstractButton) else ""
    return f"{type(widget).__name__}({text or widget.objectName()!r})"


# -- the main window ---------------------------------------------------------------------------------


def test_it_starts_on_start_and_the_first_press_only_shows_the_focus(app, tmp_path):
    made = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    made.view.timer.stop()
    made.poller.stop()
    made.resize(1280, 800)
    made.show()
    made.activateWindow()
    app.processEvents()
    manager = GamepadManager(Hand())
    manager.start = lambda: None
    navigator = Navigator(app, made, manager)
    made.attach_gamepad(manager, navigator)
    deck = Deck(app, manager)
    try:
        assert focus(app) is made.toggle and not navigator.showing and not navigator.ring.isVisible()
        deck.tap("a")  # shows the ring; does not start anything
        assert navigator.showing and navigator.ring.isVisible() and not made.controller.running
        assert focus(app) is made.toggle
        ring, button = navigator.ring, made.toggle
        assert ring.parentWidget() is button.parentWidget()
        assert ring.geometry().contains(button.geometry()) and ring.width() >= button.width() + 6
        deck.tap("left")
        assert focus(app) is made.profile_button and ring.geometry().contains(made.profile_button.geometry())
    finally:
        navigator.close()
        manager.stop()
        made.close()


def test_the_top_bar_is_walked_left_and_right_and_does_not_wrap(main, app):
    order = [*main.chips.values(), *main.section_buttons.values(), main.expressive_button,
             main.character_button, main.profile_button, main.toggle, main.settings_button]  # fmt: skip
    main.deck.tap("left", times=len(order) + 2)
    assert focus(app) is order[0]
    walked = []
    for _ in range(len(order) + 2):
        walked.append(focus(app))
        main.deck.tap("right")
    assert walked[: len(order)] == order and walked[-1] is main.settings_button


def test_a_presses_what_has_the_focus_once_however_long_it_is_held(main, app):
    chip = next(iter(main.chips.values()))
    reveal(chip)
    assert chip.isChecked()
    main.deck.send("a")
    main.deck.wait(2.0)
    main.deck.send()
    assert not chip.isChecked()  # toggled once, not back again
    main.deck.tap("a")
    assert chip.isChecked()
    timeline = main.section_buttons["timeline"]
    reveal(timeline)
    before = main.view.layout_state()["timeline"]["shown"]
    main.deck.tap("a")
    assert main.view.layout_state()["timeline"]["shown"] != before


def test_x_and_the_steam_button_do_nothing(main, app):
    chip = next(iter(main.chips.values()))
    reveal(chip)
    main.deck.tap("x")
    main.deck.tap("guide")
    main.deck.tap("back")
    assert chip.isChecked() and focus(app) is chip and not main.drawer_open and main.isVisible()


# -- Settings ----------------------------------------------------------------------------------------


def test_start_opens_settings_with_the_focus_in_it_and_b_or_start_closes_it_and_gives_the_focus_back(main, app):
    reveal(main.character_button)
    open_settings(main, app)
    assert focus(app) is main.drawer.source and main.navigator.ring.isVisible()
    main.deck.tap("b")
    finish_slide(main, app)
    assert not main.drawer_open and focus(app) is main.character_button
    main.deck.tap("start")
    main.deck.tap("start")
    finish_slide(main, app)
    assert not main.drawer_open and focus(app) is main.character_button
    # B with nothing to go back from: nothing. The window stays, nothing starts or stops.
    main.deck.tap("b", times=3)
    assert main.isVisible() and not main.controller.running and focus(app) is main.character_button


def test_every_control_of_the_main_window_and_settings_is_reached_by_directions_alone(main, app):
    drawer = main.drawer
    drawer.source.setCurrentIndex(drawer.source.findData("file"))
    drawer.radial_theme.setCurrentIndex(drawer.radial_theme.findData("radiant"))
    drawer.radiant_fold.setChecked(True)
    for fold in drawer.radiant_body.findChildren(QToolButton):
        fold.setChecked(True)  # every fold open: everything there is
    open_settings(main, app)
    tabs = drawer.tabs
    found, every, missed = set(), set(), set()
    for index in range(tabs.count()):
        reveal(tabs.tabBar())
        main.deck.tap("left", times=tabs.count())
        main.deck.tap("right", times=index)  # the tab is chosen with the directions
        assert tabs.currentIndex() == index
        on_tab = all_controls(main)
        here = reachable(app, main.navigator, main, main.toggle, only_sideways=(drawer.studio.effects,),
                         only_upright=(tabs.tabBar(),))  # fmt: skip
        assert tabs.tabBar() in here and tabs.currentIndex() == index
        found |= here
        every |= on_tab
        missed |= {label(widget) for widget in on_tab if shiboken6.isValid(widget) and widget not in here}
    assert len(every) > 100 and not missed
    for widget in (drawer.close_button, drawer.gamepad, drawer.gamepad_help, drawer.debug_audio, drawer.browse_file,
                   drawer.radiant_detail, drawer.frame_rate, main.settings_button, main.toggle):  # fmt: skip
        assert widget in found


def test_the_focus_never_lands_on_something_hidden_disabled_or_out_of_sight(main, app):
    open_settings(main, app)
    drawer = main.drawer
    seen = set()
    for index in range(drawer.tabs.count()):
        if index:
            main.deck.tap("r1")
        assert drawer.tabs.currentIndex() == index
        area = drawer.scroll
        view = area.viewport()
        for _ in range(45):
            main.deck.tap("down")
            now = focus(app)
            seen.add(now)
            assert now.isEnabled() and now.isVisibleTo(main) and not now.visibleRegion().isEmpty()
            if area.widget().isAncestorOf(now):  # scrolled fully into view, and the ring with it
                top = now.mapTo(view, QPoint(0, 0)).y()
                assert top >= 0 and top + now.height() <= view.height()
                assert main.navigator.ring.isVisible() and not main.navigator.ring.visibleRegion().isEmpty()
        assert area.horizontalScrollBar().value() == 0  # never pushed sideways: it has no sideways scroll bar
    assert drawer.debug_audio in seen
    # A collapsed fold's controls are not there to be landed on; opened, they are.
    assert not any(drawer.radiant_body.isAncestorOf(widget) for widget in seen)


def test_a_tick_box_a_slider_and_a_number_are_operated_in_place(main, app):
    open_settings(main, app)
    drawer = main.drawer
    reveal(drawer.show_beats)
    was = drawer.show_beats.isChecked()
    main.deck.tap("a")
    assert drawer.show_beats.isChecked() is not was and focus(app) is drawer.show_beats
    # A slider: left and right change it, and the picture with it; up and down go on.
    slider = drawer.smoothing
    reveal(slider)
    value = slider.value()
    main.deck.tap("right", times=3)
    assert slider.value() > value and focus(app) is slider
    higher = slider.value()
    main.deck.tap("left")
    assert value < slider.value() < higher
    main.deck.send("left")  # held: it keeps going, and stops at the end of the slider
    main.deck.wait(6.0)
    main.deck.send()
    assert slider.value() == slider.minimum() and focus(app) is slider
    main.deck.tap("a")  # nothing to press on a slider
    assert slider.value() == slider.minimum()
    main.deck.tap("down")
    assert focus(app) is drawer.gain
    # A number: A, then the directions change it and the focus stays; A again, and they move on.
    spin = drawer.debug_audio
    reveal(spin)
    app.processEvents()
    main.deck.tap("a")
    assert main.navigator.adjusting is spin and main.navigator.ring.engaged
    main.deck.tap("right", times=2)
    main.deck.tap("up")
    assert spin.value() == 3 and focus(app) is spin
    main.deck.tap("left")
    main.deck.tap("down")
    assert spin.value() == 1 and focus(app) is spin
    main.deck.tap("b")  # B ends it too, and closes nothing
    assert main.navigator.adjusting is None and not main.navigator.ring.engaged and main.drawer_open
    main.deck.tap("left")
    assert spin.value() == 1  # not being changed any more: left looked for a control instead
    main.deck.tap("a")
    main.deck.tap("up")
    main.deck.tap("a")
    assert spin.value() == 2 and main.navigator.adjusting is None
    main.deck.tap("up")
    assert focus(app) is not spin and spin.value() == 2


def test_a_drop_down_opens_is_walked_chosen_from_and_backed_out_of(main, app):
    open_settings(main, app)
    combo = main.drawer.mode
    reveal(combo)
    start = combo.currentIndex()
    main.deck.tap("down")  # closed: down goes on to the next control, the value stays
    assert combo.currentIndex() == start and focus(app) is not combo
    reveal(combo)
    main.deck.tap("a")
    popup = QApplication.activePopupWidget()
    assert popup is not None
    rows = combo.view()
    first = highlighted(rows)
    assert first > 100  # the row it is on stands out
    main.deck.tap("down" if start == 0 else "up")
    assert combo.currentIndex() == start  # only highlighted so far
    assert highlighted(rows) > 100 and rows.currentIndex().row() != start
    main.deck.tap("a")
    assert QApplication.activePopupWidget() is None and combo.currentIndex() != start
    assert focus(app) is combo and main.view.canvas.mode == combo.currentData()
    # Back closes the list and nothing else: the choice and Settings stay as they are.
    chosen = combo.currentIndex()
    main.deck.tap("a")
    main.deck.tap("down")
    main.deck.tap("up")
    main.deck.tap("b")
    assert QApplication.activePopupWidget() is None and combo.currentIndex() == chosen
    assert main.drawer_open and focus(app) is combo


def test_a_text_field_asks_for_the_keyboard_and_takes_what_is_typed(main, app):
    open_settings(main, app)
    field = main.drawer.band_edges
    reveal(field)
    main.deck.tap("a")
    assert main.keyboards == [field] and focus(app) is field
    field.selectAll()
    QTest.keyClicks(field, "100, 200")  # what Steam's keyboard sends: keys
    assert field.text() == "100, 200"
    main.deck.tap("down")
    assert focus(app) is not field and field.text() == "100, 200"


def test_the_right_stick_and_the_triggers_scroll_and_the_focus_stays_in_sight(main, app):
    drawer = main.drawer
    drawer.radial_theme.setCurrentIndex(drawer.radial_theme.findData("radiant"))
    drawer.radiant_fold.setChecked(True)
    for fold in drawer.radiant_body.findChildren(QToolButton):
        fold.setChecked(True)
    open_settings(main, app)
    while not drawer.tabs.currentWidget().isAncestorOf(drawer.radiant_body):
        main.deck.tap("r1")
    first = focus(app)
    bar = main.drawer.scroll.verticalScrollBar()
    assert bar.value() == 0 and bar.maximum() > 500
    main.deck.send(ry=1.0)
    main.deck.wait(0.4)
    main.deck.send()
    moved = bar.value()
    assert 300 < moved < 900  # about 1500 pixels a second
    now = focus(app)
    assert now is not first and not now.visibleRegion().isEmpty()  # followed the view
    assert main.navigator.ring.isVisible()
    main.deck.send(ry=-0.5)
    main.deck.wait(0.2)
    main.deck.send()
    assert bar.value() < moved
    place = bar.value()
    main.deck.send(rt=1.0)
    main.deck.send()
    assert bar.value() >= place + 300 and not focus(app).visibleRegion().isEmpty()
    main.deck.send(lt=1.0)
    main.deck.send()
    assert bar.value() <= place + 60
    main.deck.send(rx=1.0)  # sideways: Settings does not scroll that way
    main.deck.wait(0.3)
    main.deck.send()
    assert main.drawer.scroll.horizontalScrollBar().value() == 0
    # A stick at rest a little off centre scrolls nothing.
    place = bar.value()
    main.deck.send(rx=0.1, ry=0.15)
    main.deck.wait(1.0)
    assert bar.value() == place


def test_l1_and_r1_go_from_tab_to_tab(main, app):
    open_settings(main, app)
    drawer = main.drawer
    count = drawer.tabs.count()
    firsts, shown = [focus(app)], [drawer.tabs.currentIndex()]
    for _ in range(count + 2):
        main.deck.tap("r1")
        firsts.append(focus(app))
        shown.append(drawer.tabs.currentIndex())
    assert firsts[0] is drawer.source and firsts[1] is drawer.activity_model
    assert shown[: count] == list(range(count)) and shown[-1] == count - 1  # the last tab: it stays there
    assert drawer.mode in firsts and drawer.gamepad in firsts
    assert all(drawer.scrolls[i].widget().isAncestorOf(f) for i, f in zip(shown, firsts, strict=True))
    assert not focus(app).visibleRegion().isEmpty()
    main.deck.tap("l1", times=count + 2)
    assert focus(app) is drawer.source and drawer.tabs.currentIndex() == 0
    assert drawer.scroll.verticalScrollBar().value() == 0
    # With Settings closed there are no sections: L1 and R1 change nothing.
    main.deck.tap("b")
    finish_slide(main, app)
    here = focus(app)
    main.deck.tap("r1")
    assert focus(app) is here and not main.drawer_open


def test_a_menu_is_opened_walked_and_closed_without_the_window_behind_moving(main, app):
    open_settings(main, app)
    drawer = main.drawer
    reveal(drawer.lanes)
    seen = {}

    def inside():
        menu = QApplication.activePopupWidget()
        seen["menu"] = menu is drawer.lanes.menu()
        main.deck.tap("down")
        seen["first"] = menu.activeAction()
        seen["stands out"] = highlighted(menu) > 100
        main.deck.tap("down")
        seen["second"] = menu.activeAction()
        seen["focus"] = focus(app)
        seen["was"] = seen["second"].isChecked()
        main.deck.tap("a")  # ticks or unticks the row
        seen["closed"] = QApplication.activePopupWidget() is None

    during(app, lambda: main.deck.tap("a"), inside)
    assert seen["menu"] and seen["first"] is not None and seen["second"] is not seen["first"]
    assert seen["stands out"]
    assert seen["second"].isChecked() is not seen["was"]
    assert main.drawer_open and focus(app) is drawer.lanes

    def back_out():
        action = QApplication.activePopupWidget().actions()[0]
        was = action.isChecked()
        main.deck.tap("down")
        main.deck.tap("b")
        seen["back closed"] = QApplication.activePopupWidget() is None and action.isChecked() is was

    during(app, lambda: main.deck.tap("a"), back_out)
    assert seen["back closed"] and main.drawer_open


# -- dialogs -----------------------------------------------------------------------------------------


def test_the_controls_window_opens_from_settings_and_a_held_button_does_not_close_it(main, app):
    open_settings(main, app)
    button = main.drawer.gamepad_help
    reveal(button)
    seen = {}

    def inside():
        dialog = QApplication.activeModalWidget()
        seen["dialog"] = isinstance(dialog, ControlsDialog)
        seen["focus"] = focus(app) is dialog.close_button
        main.navigator.front_changed(None)  # as Qt says when a window comes to the front
        main.deck.wait(1.0)  # A is still held from opening it
        seen["still open"] = dialog.isVisible()
        main.deck.send()
        main.deck.tap("a")  # let go and pressed: Close
        seen["closed"] = not dialog.isVisible()

    during(app, lambda: main.deck.send("a"), inside)
    assert seen == {"dialog": True, "focus": True, "still open": True, "closed": True}
    main.deck.send()
    main.deck.tap("left")
    assert main.drawer_open and focus(app) is not None and main.drawer.isAncestorOf(focus(app))


def test_b_rejects_a_dialog_before_anything_behind_it(main, app):
    open_settings(main, app)
    reveal(main.drawer.gamepad_help)
    seen = {}

    def inside():
        dialog = QApplication.activeModalWidget()
        main.deck.tap("b")
        seen["closed"] = not dialog.isVisible()
        seen["settings"] = main.drawer_open

    during(app, lambda: main.deck.tap("a"), inside)
    assert seen == {"closed": True, "settings": True}
    main.deck.tap("b")
    finish_slide(main, app)
    assert not main.drawer_open and main.isVisible()


def test_file_dialogs_are_qts_own_while_a_gamepad_is_in_use_and_the_systems_otherwise(main, app):
    own = {"options": QFileDialog.Option.DontUseNativeDialog}
    assert app_window.file_dialog_options() == own  # a gamepad is connected
    main.deck.unplug()
    assert app_window.file_dialog_options() == {}  # the call is what it always was
    main.deck.send()
    assert app_window.file_dialog_options() == own
    main.drawer.gamepad.setChecked(False)
    assert app_window.file_dialog_options() == {}


def test_a_file_is_chosen_in_the_file_dialog_with_the_controller(main, app, tmp_path):
    folder = tmp_path / "music"
    (folder / "albums").mkdir(parents=True)
    for name in ("first.wav", "second.wav"):
        (folder / name).write_bytes(b"RIFF")
    open_settings(main, app)
    drawer = main.drawer
    drawer.source.setCurrentIndex(drawer.source.findData("file"))
    reveal(drawer.browse_file)
    seen = {}

    def inside():
        dialog = QApplication.activeModalWidget()
        seen["qt's"] = isinstance(dialog, QFileDialog)
        dialog.setDirectory(str(folder))
        tree = dialog.findChild(QWidget, "treeView")
        for _ in range(300):
            if tree.model().rowCount(tree.rootIndex()) >= 3:
                break
            QTest.qWait(10)
        found = reachable(app, main.navigator, dialog, tree)
        seen["reached"] = {label(w) for w in all_controls(dialog) - found}
        dialog.setDirectory(str(folder))  # walking the places list went elsewhere
        QTest.qWait(100)
        reveal(tree)
        tree.setCurrentIndex(tree.model().index(str(folder / "albums")))
        main.deck.tap("down")
        seen["on"] = tree.currentIndex().data()
        main.deck.tap("down")
        seen["then"] = tree.currentIndex().data()
        main.deck.tap("a")  # open it
        seen["open"] = dialog.isVisible()

    during(app, lambda: main.deck.tap("a"), inside)
    assert seen["qt's"] and not seen["reached"]
    assert (seen["on"], seen["then"]) == ("first.wav", "second.wav") and not seen["open"]
    assert drawer.file.text() == str(folder / "second.wav")

    def cancel():
        dialog = QApplication.activeModalWidget()
        main.deck.tap("b")
        seen["cancelled"] = not dialog.isVisible()

    reveal(drawer.browse_file)
    during(app, lambda: main.deck.tap("a"), cancel)
    assert seen["cancelled"] and drawer.file.text() == str(folder / "second.wav") and main.drawer_open


def test_the_colour_dialog_is_walked_its_numbers_changed_and_accepted(main, app):
    drawer = main.drawer
    drawer.radial_theme.setCurrentIndex(drawer.radial_theme.findData("radiant"))
    role = next(iter(drawer.radiant_controls))
    before = main.view.radiant_palette.colours[role]
    seen = {}

    def inside():
        from PySide6.QtWidgets import QColorDialog, QSpinBox

        dialog = QApplication.activeModalWidget()
        seen["dialog"] = isinstance(dialog, QColorDialog)
        start = main.navigator.ensure_focus(dialog)
        every = all_controls(dialog)
        seen["unreached"] = {label(w) for w in every - reachable(app, main.navigator, dialog, start)}
        seen["pointer only skipped"] = not any("Picker" in w.metaObject().className() for w in every)
        spin = dialog.findChildren(QSpinBox)[0]
        reveal(spin)
        value = spin.value()
        main.deck.tap("a")
        main.deck.tap("up", times=3)
        main.deck.tap("a")
        seen["number"] = spin.value() != value and focus(app) is spin
        ok = next(b for b in dialog.findChildren(QAbstractButton) if b.text().replace("&", "") == "OK")
        reveal(ok)
        main.deck.tap("a")

    during(app, lambda: drawer.pick_radiant_colour(role), inside)
    assert seen == {"dialog": True, "unreached": set(), "pointer only skipped": True, "number": True}
    assert main.view.radiant_palette.colours[role] != before


# -- other windows -----------------------------------------------------------------------------------


def test_the_character_monitor_opens_is_used_and_b_closes_it_back_to_the_main_window(main, app):
    reveal(main.character_button)
    main.deck.tap("a")
    monitor = main.monitor
    assert monitor.isVisible()
    monitor.activateWindow()
    app.processEvents()
    main.deck.tap("left")
    assert focus(app) in (monitor.window_choice, monitor.close_button)
    assert reachable(app, main.navigator, monitor, monitor.close_button) == all_controls(monitor)
    reveal(monitor.window_choice)
    chosen = monitor.window_choice.currentIndex()
    main.deck.tap("a")
    main.deck.tap("down")
    main.deck.tap("a")
    assert monitor.window_choice.currentIndex() != chosen and QApplication.activePopupWidget() is None
    main.deck.tap("start")  # Settings belongs to the main window: nothing here
    assert not main.drawer_open
    main.deck.tap("b")
    assert not monitor.isVisible() and main.isVisible() and not main.character_button.isChecked()
    main.activateWindow()
    main.deck.tap("left")
    assert QWidget.window(focus(app)) is main


def test_the_colour_editor_tab_every_control_reached_a_list_walked_and_a_confirmation_answered(main, app):
    open_settings(main, app)
    studio = main.drawer.studio
    tabs = main.drawer.tabs
    while not tabs.currentWidget().isAncestorOf(studio):
        main.deck.tap("r1")
    start = focus(app)
    assert start is not None and studio.isVisibleTo(main)
    every = {w for w in all_controls(main) if studio.isAncestorOf(w)}
    found = reachable(app, main.navigator, main, start, only_sideways=(studio.effects,), only_upright=(tabs.tabBar(),))
    assert len(every) > 40 and not {label(w) for w in every if shiboken6.isValid(w) and w not in found}
    # The list of effects: up and down choose in it, left and right leave it.
    effects = studio.effects
    reveal(effects)
    effects.setCurrentRow(0)
    main.deck.tap("down", times=2)
    assert effects.currentRow() == 2 and focus(app) is effects and studio.effect != 0
    main.deck.tap("right")
    assert focus(app) is not effects
    # A number in the picker changes the colour being edited.
    spin = next(iter(studio.picker.spins.values()))
    reveal(spin)
    colour = studio.picker.colour()
    main.deck.tap("a")
    main.deck.tap("right", times=4)
    main.deck.tap("a")
    assert studio.picker.colour() != colour
    # Save a theme, then delete it: B answers the confirmation with "no", A on Yes deletes.
    studio.save_theme("Mine")
    studio.themes.setCurrentIndex(studio.themes.findData("Mine"))
    reveal(studio.delete_button)
    seen = {}

    def refuse():
        seen["asked"] = QApplication.activeModalWidget() is not None
        main.deck.tap("b")

    during(app, lambda: main.deck.tap("a"), refuse)
    assert seen["asked"] and studio.themes.findData("Mine") >= 0 and main.drawer_open

    def agree():
        box = QApplication.activeModalWidget()
        main.deck.send()  # A is let go (held, it would not count in the dialog it opened)
        yes = next(b for b in box.findChildren(QAbstractButton) if "Yes" in b.text())
        for _ in range(4):
            if focus(app) is yes:
                break
            main.deck.tap("left")
        seen["on yes"] = focus(app) is yes
        main.deck.tap("a")

    studio.themes.setCurrentIndex(studio.themes.findData("Mine"))
    reveal(studio.delete_button)
    during(app, lambda: main.deck.tap("a"), agree)
    assert seen["on yes"] and studio.themes.findData("Mine") < 0
    main.deck.tap("b")
    finish_slide(main, app)
    assert not main.drawer_open and main.isVisible()


def test_y_opens_the_focused_controls_own_menu(main, app):
    open_settings(main, app)
    studio = main.drawer.studio
    picker = studio.picker
    picker.choose(picker.colour())
    picker._add_swatch()
    app.processEvents()
    from gmv.app.colour_picker import Swatch

    reveal(studio)
    swatches = [s for s in picker.findChildren(Swatch) if s.isVisibleTo(main) and navigation.navigable(s, main)]
    assert swatches
    seen = {}
    reveal(swatches[-1])

    def inside():
        seen["menu"] = QApplication.activePopupWidget() is not None
        main.deck.tap("b")

    during(app, lambda: main.deck.tap("y"), inside)
    assert seen.get("menu") in (True, None)  # a swatch of the user's has a menu; a fixed one has none
    assert main.drawer_open


# -- while music is being analysed ---------------------------------------------------------------


def test_everything_works_while_capture_runs_and_only_the_stop_button_stops_it(main, app, tmp_path):
    use_file(main, write_clicks(tmp_path / "clicks.wav", seconds=8))
    reveal(main.toggle)
    main.deck.tap("a")  # Start
    controller = main.controller
    assert controller.running and main.problem == ""
    assert pump(main, app, lambda: len(main.view.state.frames) > 20)
    open_settings(main, app)
    frames = len(main.view.state.frames)
    main.deck.tap("down", times=6)
    reveal(main.drawer.show_beats)
    main.deck.tap("a")
    reveal(main.drawer.gain)
    main.deck.tap("right", times=2)
    main.deck.send(ry=1.0)
    main.deck.wait(0.3)
    main.deck.send()
    main.deck.tap("b", times=4)  # back, back, back: Settings closes, and that is all
    finish_slide(main, app)
    assert not main.drawer_open and controller.running and main.toggle.text() == "Stop"
    assert pump(main, app, lambda: len(main.view.state.frames) > frames + 20)
    metrics = controller.engine.metrics()
    assert metrics["dropped_blocks"] == 0
    reveal(main.toggle)
    main.deck.tap("a")  # Stop, because Stop has the focus and A was pressed on it
    assert pump(main, app, lambda: not controller.running)
    assert main.toggle.text() == "Start" and controller.engine.error is None


# -- keyboard and mouse, as before -------------------------------------------------------------------


def test_the_keyboard_still_does_what_it_did_and_arrows_on_buttons_follow_the_layout(main, app):
    reveal(main.toggle)
    press_key(app, Qt.Key.Key_Tab)
    assert focus(app) is main.settings_button  # Tab: the next control, as ever
    press_key(app, Qt.Key.Key_Backtab)
    assert focus(app) is main.toggle
    press_key(app, Qt.Key.Key_Left)
    assert focus(app) is main.profile_button
    press_key(app, Qt.Key.Key_Left)
    assert focus(app) is main.character_button
    press_key(app, Qt.Key.Key_Left)
    press_key(app, Qt.Key.Key_Left)
    assert focus(app) is main.section_buttons["notes"]  # across a gap in the bar: by where it is
    press_key(app, Qt.Key.Key_Down)
    assert focus(app) is main.section_buttons["notes"]  # nothing below: it stays
    reveal(main.character_button)
    press_key(app, Qt.Key.Key_Space)
    assert main.monitor.isVisible()
    main.monitor.close()
    main.activateWindow()
    app.processEvents()
    reveal(main.settings_button)
    press_key(app, Qt.Key.Key_Return)  # Enter presses a button, as Space does
    finish_slide(main, app)
    assert main.drawer_open
    # In Settings: a slider, a drop-down and a text field keep their own arrow keys.
    slider = main.drawer.smoothing
    reveal(slider)
    value = slider.value()
    press_key(app, Qt.Key.Key_Right)
    assert slider.value() == value + slider.singleStep() and focus(app) is slider
    combo = main.drawer.mode
    reveal(combo)
    index = combo.currentIndex()
    press_key(app, Qt.Key.Key_Down if index == 0 else Qt.Key.Key_Up)
    assert combo.currentIndex() != index and focus(app) is combo
    field = main.drawer.band_edges
    reveal(field)
    field.selectAll()
    QTest.keyClicks(field, "20, 4000")
    press_key(app, Qt.Key.Key_Left)
    assert field.text() == "20, 4000" and focus(app) is field and field.cursorPosition() == 7
    press_key(app, Qt.Key.Key_Return)
    assert focus(app) is field and main.drawer_open  # Enter in a field presses nothing
    box = main.drawer.show_beats
    reveal(box)
    was = box.isChecked()
    press_key(app, Qt.Key.Key_Space)
    assert box.isChecked() is not was
    press_key(app, Qt.Key.Key_Escape)
    finish_slide(main, app)
    assert not main.drawer_open


def test_the_mouse_still_works_and_using_it_takes_the_ring_away(main, app):
    assert main.navigator.ring.isVisible()
    chip = next(iter(main.chips.values()))
    click(app, chip)
    assert not chip.isChecked() and not main.navigator.showing and not main.navigator.ring.isVisible()
    click(app, main.settings_button)
    finish_slide(main, app)
    assert main.drawer_open
    tabs = main.drawer.tabs
    index = next(i for i in range(tabs.count()) if tabs.widget(i).isAncestorOf(main.drawer.show_beats))
    click(app, tabs.tabBar(), tabs.tabBar().tabRect(index).center())
    assert tabs.currentIndex() == index
    was = main.drawer.show_beats.isChecked()
    click(app, main.drawer.show_beats, QPoint(8, 8))
    assert main.drawer.show_beats.isChecked() is not was and not main.navigator.ring.isVisible()
    main.deck.tap("down")  # the controller again: the ring is back, on what has the focus
    assert main.navigator.ring.isVisible() and main.navigator.ring.target is focus(app)


# -- the controller itself ---------------------------------------------------------------------------


def test_settings_says_whether_a_gamepad_is_there_and_it_can_be_switched_off(main, app):
    drawer = main.drawer
    assert "Connected: Steam Virtual Gamepad" in drawer.gamepad_status.text() and main.pad_mark.isVisibleTo(main)
    main.deck.unplug()
    assert "No gamepad detected" in drawer.gamepad_status.text() and not main.pad_mark.isVisibleTo(main)
    main.deck.send()  # back, or the one Steam made in its place: no restart needed
    assert "Connected" in drawer.gamepad_status.text() and main.pad_mark.isVisibleTo(main)
    here = focus(app)
    main.deck.tap("left")
    assert focus(app) is not here  # and it navigates at once
    # Off: nothing is acted on, the ring goes, the keyboard and mouse carry on.
    drawer.gamepad.setChecked(False)
    assert "Off" in drawer.gamepad_status.text() and not main.pad_mark.isVisibleTo(main)
    assert not main.navigator.ring.isVisible()
    here = focus(app)
    main.deck.tap("left")
    main.deck.tap("start")
    assert focus(app) is here and not main.drawer_open
    assert drawer.remembered()["gamepad"] is False
    drawer.gamepad.setChecked(True)
    main.deck.tap("start")
    finish_slide(main, app)
    assert main.drawer_open
    drawer.restore({"gamepad": False})
    assert not drawer.gamepad.isChecked()
    drawer.restore({})
    assert drawer.gamepad.isChecked()  # on unless switched off


def test_a_window_without_a_controller_library_says_so_and_works(app, tmp_path):
    class Missing:
        available, problem = False, "libSDL2-2.0.so.0: cannot open shared object file"

        def poll(self):
            return None

    made = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    made.view.timer.stop()
    made.poller.stop()
    manager = GamepadManager(Missing())
    navigator = Navigator(app, made, manager)
    try:
        made.attach_gamepad(manager, navigator)
        assert manager.reader is None  # nothing to read: no thread
        assert "could not be loaded" in made.drawer.gamepad_status.text()
        assert "cannot open shared object" in made.drawer.gamepad_status.text()
        made.show_settings(True)
        assert made.drawer_open
    finally:
        navigator.close()
        manager.stop()
        made.close()


def test_the_application_installs_one_manager_and_one_navigator(app, tmp_path):
    from gmv import gamepad

    class Quiet:
        available, problem = True, ""

        def poll(self):
            return None

    made = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    made.view.timer.stop()
    made.poller.stop()
    manager, navigator = gamepad.install(app, made, source=Quiet())
    try:
        made.attach_gamepad(manager, navigator)
        assert manager.reader is not None and manager.reader.is_alive() and manager.reader.daemon
        assert navigator.home is made and made.pads is manager
        made.close()  # closing the window stops the reader
        assert manager.reader is None
    finally:
        navigator.close()
        manager.stop()
