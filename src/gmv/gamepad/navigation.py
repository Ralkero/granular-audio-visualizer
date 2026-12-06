"""Getting about the interface without a mouse: which control has the focus, where a
direction leads from it, and what accept, back and the rest do to whatever has it. No SDL
here: actions come as tuples (``mapping``), from a controller or from a test.

One navigator serves the whole application: every window, dialog and menu Qt shows,
whoever made it. It acts on what is in front, most immediate first:

1. an open menu or drop-down list (Qt's "popup"): directions move in it, accept chooses,
   back closes it;
2. else a modal dialog: back rejects it;
3. else the window in front. Back asks that window's ``gamepad_back()`` if it has one (the
   main window closes its Settings drawer and does nothing else), and closes any other
   window that is not the main one. Back never stops capture and never ends the application.

**Directions.** A slider takes left and right for itself and a list takes what moves its
current item; everything else, and those at their limits, moves the focus to the nearest
control that way (``pick``). A number (spin box) takes all four between two presses of A,
with the ring in another colour meanwhile; otherwise directions pass over it like anything
else, so numbers side by side are not a trap. Controls scrolled out of sight in the same scroll area
count, and are scrolled into view when they get the focus; nothing invisible or disabled
ever gets it.

**The focus ring** (``FocusRing``) is a bright frame round the control that has the focus.
It shows from the first controller or keyboard-navigation input and goes when the mouse is
used, so a mouse user sees what they always saw.

**Cost.** Nothing here runs per frame. The navigator hears the key and mouse presses of the
application's windows and Qt's notices that the focus or the window in front changed; it
is not asked about painting or timers.

Windows can take part by having any of ``gamepad_back()``, ``gamepad_menu()`` and
``gamepad_section(step)``; each returns True when it has dealt with the action.
"""

import os
from time import perf_counter

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QProcess, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QContextMenuEvent, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractScrollArea,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QRadioButton,
    QScrollArea,
    QScrollBar,
    QStyledItemDelegate,
    QTabBar,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QWidget,
)

RING, RING_SHADE = QColor("#ffd24a"), QColor(5, 6, 10, 220)
RING_ENGAGED = QColor("#22d3ee")  # while a number is being changed with the directions
RING_WIDTH, RING_MARGIN = 3, 4
ALIGN = 2.5  # how much a sideways step costs against a step in the direction asked for
SCROLL_SPEED = 1500.0  # pixels a second with the right stick pushed all the way
SLIDER_STEPS = 20  # a slider goes from end to end in about this many presses
SELF_MOVING = ("QWellArray", "QColorWell")  # Qt's own colour grids: they take the arrows
# Parts of Qt's colour dialog that only a pointer can use. Its numbers and its #rrggbb field
# set the same colour, so navigation passes these by instead of stopping on them.
POINTER_ONLY = ("QtPrivate::QColorPicker", "QtPrivate::QColorLuminancePicker", "QColorPicker", "QColorLuminancePicker")
ARROWS = {(0, -1): Qt.Key.Key_Up, (0, 1): Qt.Key.Key_Down, (-1, 0): Qt.Key.Key_Left, (1, 0): Qt.Key.Key_Right}
ARROW_KEYS = {key: direction for direction, key in ARROWS.items()}


def top(widget):
    """The window ``widget`` is in. Asked of ``QWidget`` itself: a widget of this application
    may have an attribute called ``window`` of its own (the Settings drawer has)."""
    return QWidget.window(widget)


def kind(widget):
    """What sort of control ``widget`` is, for what a direction or accept does to it."""
    if isinstance(widget, QAbstractSpinBox):
        return "spin"
    if isinstance(widget, QComboBox):
        return "combo"
    if isinstance(widget, QScrollBar):
        return "bar"
    if isinstance(widget, QAbstractSlider):
        return "slider"
    if isinstance(widget, QAbstractItemView):
        return "view"
    if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit)):
        return "text"
    if isinstance(widget, QAbstractButton):
        return "button"
    if isinstance(widget, QTabBar):
        return "tabs"
    return "other"


def a_control(widget, window):
    """Is ``widget`` the kind of thing navigation goes to, in ``window``? What does not
    change while it lives: a widget of that window which takes the focus by Tab and is
    something to operate."""
    if widget is window or top(widget) is not window:
        return False
    if not (widget.focusPolicy() & Qt.FocusPolicy.TabFocus):
        return False
    # A tab page as such is nothing to operate (its tab bar is), and it covers its whole tab.
    if isinstance(widget, (QScrollBar, QTabWidget, FocusRing)) or widget.metaObject().className() in POINTER_ONLY:
        return False
    parent = widget.parentWidget()
    if isinstance(parent, (QAbstractSpinBox, QComboBox)):
        return False  # the text field inside a spin box or an editable drop-down: part of it
    # A scroll area as such is nothing to operate: its contents are. Lists and text are.
    return not (isinstance(widget, QAbstractScrollArea) and kind(widget) == "other")


def usable_now(widget, window):
    """Can ``widget`` be used at this moment: enabled, shown, and of some size?"""
    return widget.isEnabled() and widget.isVisibleTo(window) and widget.width() >= 2 and widget.height() >= 2


def navigable(widget, window):
    """Can ``widget`` have the focus by navigation, in ``window``?"""
    return a_control(widget, window) and usable_now(widget, window)


def scroll_area_of(widget):
    """The nearest scroll area ``widget`` is scrolled by, or None."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea) and parent.widget() is not None and parent.widget().isAncestorOf(widget):
            return parent
        parent = parent.parentWidget()
    return None


def bring_into_view(area, widget, above=24, below=56):
    """Scroll ``area`` so that ``widget`` shows, with a little of what is above and below
    it. Only in the directions ``area`` lets its user scroll: a list of settings that has
    no sideways scroll bar is not pushed sideways because a row is a little too wide."""
    view = area.viewport()
    at = QRect(widget.mapTo(view, QPoint(0, 0)), widget.size())
    for bar, low, high, span in (
        (area.verticalScrollBar(), at.top() - above, at.bottom() + below, view.height()),
        (area.horizontalScrollBar(), at.left() - above, at.right() + above, view.width()),
    ):
        if bar is area.horizontalScrollBar() and area.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
            continue
        if low < 0 or high - low > span:
            bar.setValue(bar.value() + low)
        elif high > span:
            bar.setValue(bar.value() + high - span)


def in_view(widget):
    """Is any of ``widget`` showing (not scrolled or clipped out of sight)?"""
    return not widget.visibleRegion().isEmpty()


def place(widget, window):
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())


CONTROLS_FOR_S = 5.0  # how long a window's list of controls is kept
_focusable = {}  # window -> (when listed, its controls)


def focusable(window):
    """The controls of ``window`` (``a_control``), whatever their state at the moment.
    Listing every widget of a window takes milliseconds, which is too long to do at every
    step of a held direction, so the list is kept for a few seconds; whether each is shown
    and enabled is asked when it is used."""
    now = perf_counter()
    listed = _focusable.get(window)
    # Listed again when the list is old, and at once when something on it has been deleted:
    # a part of the window was rebuilt, and what replaced it is not on the list.
    if listed is None or now - listed[0] > CONTROLS_FOR_S or not all(map(shiboken6.isValid, listed[1])):
        for known in [known for known in _focusable if not shiboken6.isValid(known)]:
            del _focusable[known]
        widgets = [widget for widget in window.findChildren(QWidget) if a_control(widget, window)]
        listed = _focusable[window] = (now, widgets)
    return listed[1]


def candidates(window, current=None):
    """The controls of ``window`` navigation may go to from ``current``: every navigable one
    that is in view, and those scrolled out of sight in the scroll area ``current`` is in."""
    area = scroll_area_of(current) if current is not None else None
    found = []
    for widget in focusable(window):
        if widget is current or not usable_now(widget, window):
            continue
        if in_view(widget) or (area is not None and scroll_area_of(widget) is area):
            found.append(widget)
    return found


def pick(origin, direction, places):
    """Of ``places`` (pairs of something and its rectangle), the one a step in ``direction``
    from the rectangle ``origin`` leads to, or None. It must lie that way (its centre beyond
    the origin's).

    Left and right stay in the row: only what is level with the origin, at least in part.
    Up and down prefer what is in line with the origin (nearest first, a sideways offset
    costing ``ALIGN`` times as much as distance), with one exception: something off to the
    side that lies wholly between the origin and that choice is taken first. Without it a
    control that sits alone between two rows of another column (a fold's button between two
    groups of settings) would be stepped over from both sides and reachable from nowhere.
    With nothing in line, the nearest of what is off to the side."""
    dx, dy = direction
    level, aside_of = [], []  # (cost, gap, far edge, item): level with the origin, and not
    for item, rect in places:
        if dx:
            ahead = (rect.center().x() - origin.center().x()) * dx
            gap = (rect.left() - origin.right()) if dx > 0 else (origin.left() - rect.right())
            size = rect.width()
            aside = max(0, rect.top() - origin.bottom(), origin.top() - rect.bottom())
            centre = abs(rect.center().y() - origin.center().y())
        else:
            ahead = (rect.center().y() - origin.center().y()) * dy
            gap = (rect.top() - origin.bottom()) if dy > 0 else (origin.top() - rect.bottom())
            size = rect.height()
            aside = max(0, rect.left() - origin.right(), origin.left() - rect.right())
            centre = abs(rect.center().x() - origin.center().x())
        if ahead <= 0 or (dx and aside > 0):  # behind, or left/right but not in the same row
            continue
        gap = max(0, gap)
        entry = (gap + ALIGN * aside + 0.02 * centre + 0.001 * ahead, gap, gap + size, item)
        (aside_of if aside else level).append(entry)
    if not level:
        return min(aside_of, key=lambda entry: entry[0])[3] if aside_of else None
    best = min(level, key=lambda entry: entry[0])
    # Something off to the side that lies wholly between here and there would be stepped
    # over, and might then be reachable from nowhere: it comes first.
    between = [entry for entry in aside_of if entry[2] <= best[1]]
    return min(between, key=lambda entry: (entry[1], entry[0]))[3] if between else best[3]


def plain_rows(combo):
    """Have ``combo`` draw the rows of its list the ordinary way. A drop-down's own way of
    drawing them takes no notice of a style sheet's selection colours, and under this
    application's style sheet that leaves the row the keyboard or a controller is on looking
    like every other: nothing shows where you are. Rows drawn the ordinary way are
    highlighted."""
    if type(combo.itemDelegate()) is not QStyledItemDelegate:
        combo.setItemDelegate(QStyledItemDelegate(combo))


def send_key(target, key):
    """A key press and release to ``target``, as from the keyboard. True if it was taken."""
    press = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(target, press)
    QApplication.sendEvent(target, QKeyEvent(QEvent.Type.KeyRelease, key, Qt.KeyboardModifier.NoModifier))
    return press.isAccepted()


def under_steam():
    """Was this program started by Steam (which then has an on-screen keyboard to offer)?"""
    return any(os.environ.get(name) for name in ("SteamGameId", "SteamAppId", "GAMESCOPE_WAYLAND_DISPLAY"))


def steam_keyboard():
    """Ask Steam for its on-screen keyboard. Steam + X does the same and always works; this
    only saves the reach. Nothing is asked of a Steam that did not start this program."""
    if under_steam():
        QProcess.startDetached("steam", ["steam://open/keyboard"])
        return True
    return False


class FocusRing(QWidget):
    """A frame round the control that has the focus. A child of that control's parent, so it
    scrolls and is clipped with it, takes no input, and is only a few pixels of paint when
    the focus moves: nothing is drawn per frame."""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.target = None
        self.engaged = False  # the control is taking the directions for itself
        self.hide()

    def set_engaged(self, engaged):
        self.engaged = engaged
        self.update()

    def follow(self, widget):
        if self.target is not None:
            try:
                self.target.removeEventFilter(self)
            except RuntimeError:  # it has been deleted
                pass
        self.target = widget
        if widget is None or widget.isWindow() or widget.parentWidget() is None:
            self.hide()
            self.setParent(None)
            return
        widget.installEventFilter(self)
        if self.parentWidget() is not widget.parentWidget():
            self.setParent(widget.parentWidget())
        self.fit()

    def fit(self):
        widget = self.target
        if widget is None or not widget.isVisible():
            self.hide()
            return
        room = self.parentWidget().rect()
        frame = widget.geometry().adjusted(-RING_MARGIN, -RING_MARGIN, RING_MARGIN, RING_MARGIN)
        self.setGeometry(frame.intersected(room))
        self.show()
        self.raise_()

    def eventFilter(self, watched, event):
        if watched is self.target and event.type() in (
            QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.ParentChange,
        ):  # fmt: skip
            QTimer.singleShot(0, self.refit)
        return False

    def refit(self):
        try:
            if self.target is not None and self.target.parentWidget() is self.parentWidget():
                self.fit()
            else:
                self.follow(self.target)
        except RuntimeError:  # the control has been deleted
            self.target = None
            self.hide()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inset = RING_WIDTH / 2 + 0.5
        frame = self.rect().adjusted(inset, inset, -inset, -inset)
        painter.setPen(QPen(RING_SHADE, RING_WIDTH + 2))
        painter.drawRoundedRect(frame, 7, 7)
        painter.setPen(QPen(RING_ENGAGED if self.engaged else RING, RING_WIDTH))
        painter.drawRoundedRect(frame, 7, 7)
        painter.end()


class Navigator(QObject):
    """See the module's text. ``home`` is the main window: what is in front when nothing
    else is, and the one window back never closes. ``manager`` (optional) is told to count
    nothing that is held when the window in front changes."""

    def __init__(self, app, home=None, manager=None, keyboard=steam_keyboard):
        super().__init__(app)
        self.app, self.home, self.manager, self.keyboard = app, home, manager, keyboard
        self.ring = FocusRing()
        self.showing = False  # the ring: on from navigation input, off when the mouse is used
        self.carry = [0.0, 0.0]  # parts of a pixel the right stick has scrolled
        self.settled = False  # the focus is being moved to something already in view
        self.recent = []  # the windows the focus has been in, latest last
        self.adjusting = None  # the number being changed with the directions (A on a spin box)
        self.handled = 0
        for window in app.allWindows():
            self.watch(window)
        app.focusChanged.connect(self.focus_changed)
        app.focusWindowChanged.connect(self.front_changed)
        if manager is not None:
            manager.action.connect(self.handle)

    def close(self):
        """Stop taking part: for an application that goes on without this navigator."""
        for window in self.app.allWindows():
            window.removeEventFilter(self)
        self.app.focusChanged.disconnect(self.focus_changed)
        self.app.focusWindowChanged.disconnect(self.front_changed)
        if self.manager is not None:
            self.manager.action.disconnect(self.handle)
        self.ring.follow(None)
        self.ring.deleteLater()

    # -- what is in front ------------------------------------------------------------------------

    def popup(self):
        return QApplication.activePopupWidget()

    def window(self):
        """The window navigation is in: a modal dialog, else the active window, else the one
        the focus was last in, else home."""
        found = QApplication.activeModalWidget() or QApplication.activeWindow() or self.last_window() or self.home
        return top(found) if found is not None else None

    def last_window(self):
        """The window the focus was most recently in that is still showing, or None."""
        for window in reversed(self.recent):
            try:
                if window.isVisible():
                    return window
            except RuntimeError:  # deleted
                pass
        return None

    def focus(self, window):
        """The control of ``window`` that has the focus, if it is one navigation may be on."""
        widget = window.focusWidget()
        while widget is not None and widget is not window:
            if navigable(widget, window):
                return widget
            widget = widget.parentWidget()  # e.g. the text field inside a spin box
        return None

    def first(self, window):
        """Where navigation starts in ``window``: the control marked as its start
        (``gamepad_start``), else the top-left one in view."""
        start = getattr(window, "gamepad_start", None)
        start = start() if callable(start) else start
        if start is not None and navigable(start, window):
            return start
        found = [widget for widget in candidates(window) if in_view(widget)]
        if not found:
            return None
        return min(found, key=lambda widget: (place(widget, window).top() // 24, place(widget, window).left()))

    def give(self, widget):
        widget.setFocus(Qt.FocusReason.TabFocusReason)
        self.reveal()

    def reveal(self):
        if not self.showing:
            self.showing = True
            self.focus_changed(None, QApplication.focusWidget())

    def conceal(self):
        self.showing = False
        self.ring.follow(None)

    def ensure_focus(self, window=None):
        """Give ``window`` (default: the one in front) a focused control if it has none."""
        window = window or self.window()
        if window is None or self.popup() is not None or not window.isVisible():
            return None
        current = self.focus(window)
        if current is None:
            current = self.first(window)
            if current is not None:
                current.setFocus(Qt.FocusReason.TabFocusReason)
        return current

    # -- events from Qt ----------------------------------------------------------------------------

    def watch(self, window):
        """Listen to the key presses and mouse presses of ``window`` (a ``QWindow``). Only
        those: this is the windows' own input, a few events a second at most, and not the
        painting and timers of every widget in them, which a filter on the application
        would be called for (measured: two frames a second of ninety on a Steam Deck)."""
        if window is not None:
            window.installEventFilter(self)  # installing it again changes nothing

    def eventFilter(self, _watched, event):
        kind_of = event.type()
        if kind_of == QEvent.Type.MouseButtonPress:
            if self.showing:
                self.conceal()
        elif kind_of == QEvent.Type.KeyPress and event.spontaneous():
            key, focused = event.key(), QApplication.focusWidget()
            if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                self.reveal()
            elif focused is None or self.popup() is not None:
                pass
            elif not isinstance(focused, QAbstractButton) or isinstance(focused, QRadioButton):
                pass
            elif key in ARROW_KEYS and event.modifiers() == Qt.KeyboardModifier.NoModifier:
                # The arrow keys on a button or a tick box move the focus the way they point
                # (Qt's own choice there goes by the order the controls were made in).
                # Everywhere else they keep what they have always done.
                self.reveal()
                self.step_focus(top(focused), focused, ARROW_KEYS[key])
                return True
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not isinstance(top(focused), QDialog):
                # Enter presses the button that has the focus, as Space does. (In a dialog Qt
                # does this itself; in a plain window it did nothing.)
                if event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier):
                    self.reveal()
                    focused.click()
                    return True
        return False

    def settle(self, window):
        try:
            if window.isVisible() and window.isActiveWindow():
                self.ensure_focus(window)
        except RuntimeError:  # closed and deleted in the meantime
            pass

    def focus_changed(self, _old, new):
        self.stop_adjusting()
        if new is None or not isinstance(new, QWidget):
            self.ring.follow(None)
            return
        window = top(new)
        if window.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog):
            self.recent = [known for known in self.recent if known is not window][-5:] + [window]
        widget = new
        while widget is not None and widget is not window and not navigable(widget, window):
            widget = widget.parentWidget()
        if widget is None or widget is window:
            self.ring.follow(None)
            return
        area = scroll_area_of(widget)
        if area is not None and not self.settled:
            bring_into_view(area, widget)
        self.ring.follow(widget if self.showing else None)

    def front_changed(self, window):
        # A dialog opened or closed, a menu dropped: what is held now was meant for what was
        # in front before.
        if self.manager is not None:
            self.manager.hold()
        if window is None:
            return
        self.watch(window)
        for widget in QApplication.topLevelWidgets():
            if widget.windowHandle() is window and widget.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog):
                if not isinstance(widget, (QMenu, FocusRing)):  # a window or dialog: it needs a focus
                    QTimer.singleShot(0, lambda widget=widget: self.settle(widget))

    # -- actions -----------------------------------------------------------------------------------

    def handle(self, action):
        self.handled += 1
        if QApplication.activeWindow() is None and self.popup() is None and self.home is not None:
            # Nothing of this application is in front although it is being used (a dialog has
            # just closed and the system has not said which window follows): the main one.
            front = QApplication.activeModalWidget() or self.last_window() or self.home
            if front.isVisible():
                front.activateWindow()
        name, arguments = action[0], action[1:]
        getattr(self, "do_" + name)(*arguments)

    def do_move(self, dx, dy):
        popup = self.popup()
        if popup is not None:
            send_key(QApplication.focusWidget() if popup.isAncestorOf(QApplication.focusWidget() or popup) else popup,
                     ARROWS[(dx, dy)])  # fmt: skip
            return
        window = self.window()
        if window is None:
            return
        current = self.focus(window)
        if current is None:
            current = self.first(window)
            if current is not None:
                self.give(current)
            return
        if not self.showing:  # the first press shows where the focus is; it moves nothing
            self.reveal()
            return
        if not self.adjust(current, dx, dy):
            self.step_focus(window, current, (dx, dy))

    def adjust(self, widget, dx, dy):
        """Let ``widget`` take the direction for itself. True if it did."""
        sort = kind(widget)
        if sort == "slider":
            along = dx if widget.orientation() == Qt.Orientation.Horizontal else -dy
            if along:
                step = max(widget.singleStep(), round((widget.maximum() - widget.minimum()) / SLIDER_STEPS))
                widget.setValue(widget.value() + along * step)
                return True
        elif sort == "spin":
            if widget is self.adjusting:  # A was pressed on it: every direction changes it
                widget.stepBy(dx - dy)
                return True
        elif sort == "view":
            before = widget.currentIndex()
            send_key(widget, ARROWS[(dx, dy)])
            return widget.currentIndex() != before
        elif sort == "tabs":
            if dx and 0 <= widget.currentIndex() + dx < widget.count():
                widget.setCurrentIndex(widget.currentIndex() + dx)
                return True
        elif sort == "other" and widget.metaObject().className() in SELF_MOVING:
            before = widget.grab().toImage()
            send_key(widget, ARROWS[(dx, dy)])
            return widget.grab().toImage() != before
        return False

    def step_focus(self, window, current, direction):
        origin = place(current, window)
        target = pick(origin, direction, [(widget, place(widget, window)) for widget in candidates(window, current)])
        if target is not None:
            self.give(target)
            return True
        area = scroll_area_of(current)
        if area is not None and direction[1]:  # nothing further that way: show what is there
            bar = area.verticalScrollBar()
            bar.setValue(bar.value() + direction[1] * bar.singleStep() * 3)
        return False

    def do_accept(self):
        popup = self.popup()
        if popup is not None:
            inside = QApplication.focusWidget()
            send_key(inside if inside is not None and popup.isAncestorOf(inside) else popup, Qt.Key.Key_Return)
            return
        window = self.window()
        current = self.ensure_focus(window) if window is not None else None
        if current is None:
            return
        if not self.showing:  # the first press shows where the focus is; it presses nothing
            self.reveal()
            return
        sort = kind(current)
        if sort == "spin":
            # A number takes the directions for itself between two presses of A: up and
            # right raise it, down and left lower it. Until then they move the focus, so a
            # number is never somewhere the focus cannot leave.
            if current is self.adjusting:
                self.stop_adjusting()
            else:
                self.adjusting = current
                self.ring.set_engaged(True)
        elif sort == "button":
            if isinstance(current, QToolButton) and current.menu() is not None:
                QTimer.singleShot(0, current.showMenu)
            else:
                current.click()
        elif sort == "combo":
            plain_rows(current)
            current.showPopup()
        elif sort == "text":
            self.keyboard()
        elif sort == "view":
            send_key(current, Qt.Key.Key_Return)
        elif sort == "other":
            send_key(current, Qt.Key.Key_Space)

    def stop_adjusting(self):
        if self.adjusting is not None:
            self.adjusting = None
            self.ring.set_engaged(False)

    def do_back(self):
        popup = self.popup()
        if popup is not None:
            send_key(popup, Qt.Key.Key_Escape)
            if popup.isVisible():
                popup.close()
            return
        if self.adjusting is not None:  # done with the number: back to moving about
            self.stop_adjusting()
            return
        window = self.window()
        if window is None:
            return
        modal = QApplication.activeModalWidget()
        if modal is not None:
            modal.reject() if isinstance(modal, QDialog) else modal.close()
            return
        back = getattr(window, "gamepad_back", None)
        if back is not None and back():
            return
        if window is not self.home and self.home is not None:
            window.close()

    def do_menu(self):
        if self.popup() is not None or QApplication.activeModalWidget() is not None:
            return
        window = self.window()
        menu = getattr(window, "gamepad_menu", None)
        if menu is not None:
            self.reveal()
            menu()

    def do_section(self, step):
        if self.popup() is not None:
            return
        window = self.window()
        if window is None:
            return
        section = getattr(window, "gamepad_section", None)
        if section is not None and section(step):
            self.reveal()
            return
        for bar in window.findChildren(QTabBar):
            if bar.isVisibleTo(window) and bar.isEnabled() and bar.count() > 1:
                bar.setCurrentIndex((bar.currentIndex() + step) % bar.count())
                return
        self.do_page(step)

    def scroll_target(self, window):
        """The scrollable thing the right stick and the page controls act on: the focused
        list or text, else the scroll area the focus is in, else the window's largest."""
        current = self.focus(window)
        if current is not None:
            if isinstance(current, QAbstractScrollArea):
                return current
            area = scroll_area_of(current)
            if area is not None:
                return area
        areas = [area for area in window.findChildren(QAbstractScrollArea)
                 if area.isVisibleTo(window) and top(area) is window
                 and area.verticalScrollBar().maximum() > area.verticalScrollBar().minimum()]  # fmt: skip
        return max(areas, key=lambda area: area.width() * area.height(), default=None)

    def do_page(self, step):
        popup = self.popup()
        if popup is not None:
            send_key(QApplication.focusWidget() or popup, Qt.Key.Key_PageDown if step > 0 else Qt.Key.Key_PageUp)
            return
        window = self.window()
        target = self.scroll_target(window) if window is not None else None
        if target is None:
            return
        if kind(target) == "view":
            send_key(target, Qt.Key.Key_PageDown if step > 0 else Qt.Key.Key_PageUp)
            return
        bar = target.verticalScrollBar()
        bar.setValue(bar.value() + step * max(bar.pageStep() - 40, 40))
        self.keep_focus_in_view(window, target)

    def do_scroll(self, x, y, seconds):
        if self.popup() is not None:
            return
        window = self.window()
        target = self.scroll_target(window) if window is not None else None
        if target is None:
            return
        sideways = target.horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        for index, (amount, bar) in enumerate(((x, target.horizontalScrollBar()), (y, target.verticalScrollBar()))):
            if index == 0 and not sideways:
                continue
            self.carry[index] += amount * SCROLL_SPEED * seconds
            whole = int(self.carry[index])
            if whole:
                self.carry[index] -= whole
                bar.setValue(bar.value() + whole)
        self.keep_focus_in_view(window, target)

    def keep_focus_in_view(self, window, area):
        """After scrolling: if the focused control has gone out of sight, the focus goes to
        the nearest control that is showing, so that it is never somewhere unseen."""
        current = self.focus(window)
        if current is None or in_view(current) or scroll_area_of(current) is not area:
            return
        view = QRect(area.viewport().mapTo(window, QPoint(0, 0)), area.viewport().size())
        showing = [widget for widget in candidates(window) if scroll_area_of(widget) is area and in_view(widget)]
        if not showing:
            return
        was = place(current, window).center().y()
        edge = view.top() if was < view.center().y() else view.bottom()
        nearest = min(showing, key=lambda widget: abs(place(widget, window).center().y() - edge))
        self.settled = True  # no scrolling back to it: it is in view where it is
        try:
            nearest.setFocus(Qt.FocusReason.OtherFocusReason)
        finally:
            self.settled = False
        self.reveal()

    def do_context(self):
        if self.popup() is not None:
            return
        window = self.window()
        current = self.focus(window) if window is not None else None
        if current is not None and self.showing:
            centre = current.rect().center()
            event = QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, centre, current.mapToGlobal(centre))
            QApplication.sendEvent(current, event)
