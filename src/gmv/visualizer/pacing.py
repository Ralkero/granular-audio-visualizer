"""Which frame rate the machine can hold: the automatic rate, stepped down when frames keep
coming late and up again when there is room. No Qt here.

A rate a machine cannot hold is worse than a lower one it can. Asked for 90 frames a second
with 13 ms of work a frame, a 90 Hz display gets frames 17 to 22 ms apart, unevenly; asked
for 45 it gets one every 22.2 ms. So the automatic rate has levels: the rate chosen from the
display (``window.automatic_rate``), half of it, a third of it and so on, each still a whole
fraction of the display's rate, down to ``LEAST`` frames a second.

* **Down** when, over about a second of frames, more than ``LATE_SHARE`` of them came later
  than ``LATE`` times the frame's time. One late frame, or a stall, changes nothing.
* **Up** when the level has been held for ``HOLD_S`` seconds without a late frame in the
  last second and the work a frame takes is within ``ROOM`` times the faster level's frame
  time, nine frames in ten. ``ROOM`` is a little over one and well under ``LATE``: a renderer
  that was holding the faster level with frames now and then a little long (the QPainter
  ones on a Steam Deck: 11 to 12.5 ms of an 11.1 ms frame, 88 frames a second) goes back to
  it after something else held the machine up for a second, instead of staying at half. The
  work is measured from the start of a frame until its picture is handed over. Where the
  view waits for the graphics card and the display (Radiant) that wait is part of it and
  the work must fit in ``ROOM_WAITED`` of the faster frame time instead: there a level
  that is only nearly held gives uneven frames, and staying is better. If the faster
  level then fails within
  ``TRIAL_S`` seconds, the wait before the next attempt doubles, up to ``HOLD_MOST_S``: a
  rate that is nearly but not quite held is not tried over and over.
* Nothing is judged for ``START_S`` seconds after the window appears or the display
  changes: a window that is still being set up draws its first frames late whatever the
  machine.

A machine that holds the rate chosen from its display never leaves the first level, so
nothing changes for it. The governor only says which level; what is drawn at a moment of
audio time does not depend on the frame rate (see docs/RADIANT_PLASMA.md, "Frame rate").
"""

from collections import deque

LEAST = 24.0  # frames a second: no level below this
LATE = 1.3  # a frame is late when it comes after this many frame times
LATE_SHARE = 0.3  # share of late frames, over the window, that steps down
ROOM = 1.15  # times the faster level's frame time: the work may be this long to step up
ROOM_WAITED = 0.95  # the same, where the work includes the wait for the display
SETTLE_S = 0.5  # after a change of level, frames not judged
START_S = 3.0  # after the window appears, frames not judged
HOLD_S, HOLD_MOST_S = 12.0, 240.0  # at a lower level before trying the faster one
TRIAL_S = 4.0  # stepping down this soon after stepping up counts as a failed attempt


def levels(base, least=LEAST):
    """The rates the automatic choice may use: ``base`` divided by 1, 2, 3 ... while that is
    at least ``least``. Always at least one."""
    found = [float(base)]
    while base / (len(found) + 1) >= least:
        found.append(base / (len(found) + 1))
    return found


class RateGovernor:
    def __init__(self, base, least=LEAST):
        self.levels = levels(base, least)
        self.level = 0
        self.hold = HOLD_S
        self.changed_at = None  # clock of the last change of level
        self.judge_from = None  # clock from which frames count
        self.raised_at = None  # clock of the last step up, while it is on trial
        self.steps_down = self.steps_up = 0
        self._window = deque()

    @property
    def rate(self):
        return self.levels[self.level]

    def rebase(self, base, least=LEAST):
        """Another display: its levels, starting again from the first."""
        if levels(base, least) != self.levels:
            self.__init__(base, least)

    def restart(self):
        """The window has just appeared (again): its first frames are not judged."""
        self.changed_at = self.judge_from = None
        self._window.clear()

    def _change(self, level, clock):
        self.level, self.changed_at = level, clock
        self._window.clear()

    def frame(self, clock, interval, work=None, room=ROOM):
        """Note one drawn frame: ``clock`` in seconds (any steady clock), the time since the
        frame before it, and the time its work took if known (``room``: ``ROOM``, or
        ``ROOM_WAITED`` when that time includes the wait for the display). Returns the rate
        to draw at from now on when that has changed, otherwise None."""
        if self.changed_at is None:
            self.changed_at, self.judge_from = clock, clock + START_S
        if clock < self.judge_from or clock - self.changed_at < SETTLE_S and self.steps_down + self.steps_up:
            return None
        period = 1.0 / self.rate
        self._window.append((interval > LATE * period, work))
        size = max(20, round(self.rate))
        while len(self._window) > size:
            self._window.popleft()
        if len(self._window) < size:
            return None
        late = sum(1 for was_late, _work in self._window if was_late)
        if late > LATE_SHARE * size and self.level + 1 < len(self.levels):
            failed = self.raised_at is not None and clock - self.raised_at < TRIAL_S
            self.hold = min(HOLD_MOST_S, self.hold * 2) if failed else HOLD_S
            self.raised_at = None
            self.steps_down += 1
            self._change(self.level + 1, clock)
            return self.rate
        if self.raised_at is not None and clock - self.raised_at >= TRIAL_S:
            self.raised_at, self.hold = None, HOLD_S  # the faster level is being held
        if self.level > 0 and late == 0 and clock - self.changed_at >= self.hold:
            works = sorted(work for _late, work in self._window if work is not None)
            if len(works) >= size // 2 and works[int(len(works) * 0.9)] <= room / self.levels[self.level - 1]:
                self.raised_at = clock
                self.steps_up += 1
                self._change(self.level - 1, clock)
                return self.rate
        return None
