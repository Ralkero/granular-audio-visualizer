"""From what a controller's buttons and sticks are doing to what is meant: move, accept,
back and so on. No Qt and no SDL here; time is whatever clock the caller passes.

| Control | Action |
|---|---|
| D-pad, left stick | ``("move", dx, dy)``: one step, repeated while held |
| A | ``("accept",)`` |
| B | ``("back",)`` |
| Y | ``("context",)``: the focused control's own menu, where it has one |
| L1 / R1 | ``("section", -1)`` / ``("section", +1)`` |
| Left / right trigger | ``("page", -1)`` / ``("page", +1)``, repeated while held |
| Start | ``("menu",)`` |
| Right stick | ``("scroll", x, y, seconds)`` for as long as it is pushed |

X is not used. The Steam and Quick Access buttons are Steam's and never reach this program
as buttons to act on (``guide`` is read and ignored).

A press counts once, when the button goes down. A button that is already down when input
starts, or when ``hold()`` is called (the window in front changed, the application came back
to the front), counts for nothing until it has been let go: holding A across a dialog
opening does not press the dialog's button as well. Directions repeat after ``FIRST_S`` and
then every ``REPEAT_S``, at most one step per update however late the update is. A stick
counts as pushed beyond ``PUSHED`` and as let go below ``LET_GO``, so one that rests a little
off centre, or trembles at the edge, does nothing.
"""

FIRST_S, REPEAT_S = 0.42, 0.12  # held direction: the wait before the first repeat, then between
PAGE_FIRST_S, PAGE_REPEAT_S = 0.45, 0.22  # held trigger
PUSHED, LET_GO = 0.6, 0.4  # left stick and triggers as on/off, with room between the two
SCROLL_DEAD = 0.25  # right stick: within this of the centre it is at rest
STEP_MOST_S = 0.05  # longest time one scroll step stands for

PRESSES = {"a": ("accept",), "b": ("back",), "y": ("context",), "start": ("menu",),
           "l1": ("section", -1), "r1": ("section", 1)}  # fmt: skip
DPAD = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


class Mapper:
    def __init__(self):
        self.down = frozenset()  # buttons that were down at the last update
        self.blocked = set()  # down, and not counted until let go
        self.direction = (0, 0)
        self.direction_blocked = False
        self.repeat_at = 0.0
        self.stick = (0, 0)  # the left stick as a direction, with its hysteresis
        self.page = 0
        self.page_blocked = False
        self.page_at = 0.0
        self.triggers = [False, False]
        self.scrolling = False
        self.clock = None
        self.fresh = True  # nothing seen yet: what is down now is not a press

    @property
    def wants_time(self):
        """True while something is held that acts as time passes (a direction, a trigger,
        the right stick): the caller should keep calling ``update``."""
        return self.direction != (0, 0) or self.page != 0 or self.scrolling

    def hold(self):
        """Count nothing that is down now until it has been let go."""
        self.blocked |= set(self.down)
        self.direction_blocked = self.direction != (0, 0)
        self.page_blocked = self.page != 0

    def reset(self):
        """The controller went away: nothing is down, and the next one starts fresh."""
        self.__init__()

    def _stick_direction(self, x, y):
        held_x, held_y = self.stick
        limit_x = LET_GO if held_x else PUSHED
        limit_y = LET_GO if held_y else PUSHED
        on_x = (x > limit_x) - (x < -limit_x)
        on_y = (y > limit_y) - (y < -limit_y)
        if on_x and on_y:  # a diagonal: the way it leans more, and no change of mind at 45 degrees
            if held_x and not held_y or (not held_y and abs(x) >= abs(y)):
                on_y = 0
            else:
                on_x = 0
        self.stick = (on_x, on_y)
        return self.stick

    def update(self, state, clock):
        """The actions since the last update. ``state``: a ``PadState``, or None for no
        controller."""
        if state is None:
            self.reset()
            return []
        seconds = 0.0 if self.clock is None else max(0.0, min(STEP_MOST_S, clock - self.clock))
        self.clock = clock
        actions = []
        buttons = state.buttons
        if self.fresh:
            self.fresh = False
            self.blocked = set(buttons)
            self.down = buttons
            self.direction_blocked = self.page_blocked = True
        self.blocked &= buttons
        for name in sorted(buttons - self.down):
            if name in PRESSES and name not in self.blocked:
                actions.append(PRESSES[name])
        # Direction: the D-pad if any of it is down, else the left stick.
        pressed = [DPAD[name] for name in ("up", "down", "left", "right") if name in buttons]
        if pressed:
            wanted = self.direction if self.direction in pressed else pressed[0]
            self._stick_direction(state.lx, state.ly)
        else:
            wanted = self._stick_direction(state.lx, state.ly)
        if wanted == (0, 0):
            self.direction_blocked = False
        elif self.direction_blocked:
            pass
        elif wanted != self.direction:
            actions.append(("move", *wanted))
            self.repeat_at = clock + FIRST_S
        elif clock >= self.repeat_at:
            actions.append(("move", *wanted))
            self.repeat_at = max(self.repeat_at + REPEAT_S, clock + REPEAT_S / 2)
        self.direction = wanted
        # Triggers: page up and down.
        for index, value in enumerate((state.lt, state.rt)):
            self.triggers[index] = value > (LET_GO if self.triggers[index] else PUSHED)
        page = int(self.triggers[1]) - int(self.triggers[0])
        if page == 0:
            self.page_blocked = False
        elif self.page_blocked:
            pass
        elif page != self.page:
            actions.append(("page", page))
            self.page_at = clock + PAGE_FIRST_S
        elif clock >= self.page_at:
            actions.append(("page", page))
            self.page_at = max(self.page_at + PAGE_REPEAT_S, clock + PAGE_REPEAT_S / 2)
        self.page = page
        # Right stick: scrolling, for as long as it is pushed.
        size = (state.rx**2 + state.ry**2) ** 0.5
        self.scrolling = size > SCROLL_DEAD
        if self.scrolling and seconds > 0.0:
            scale = min(1.0, (size - SCROLL_DEAD) / (1.0 - SCROLL_DEAD)) / size
            actions.append(("scroll", state.rx * scale, state.ry * scale, seconds))
        self.down = buttons
        return actions
