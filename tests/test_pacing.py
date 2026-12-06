"""The automatic frame rate: levels that divide the display's rate, down when frames keep
coming late, up again only when there is room, and never for a single stall."""

import pytest

from gmv.visualizer import pacing
from gmv.visualizer.pacing import RateGovernor, levels


def run(governor, seconds, work, clock=0.0, interval=None, waited=False):
    """Feed frames for ``seconds``: each takes ``work`` seconds, after which the next frame
    waits for the display (``WAIT`` on average, as a view that is handed over at a refresh
    does) and for its own time. ``interval``: frames exactly this far apart instead.
    Returns (clock at the end, the rates it changed to)."""
    changes, end = [], clock + seconds
    while clock < end:
        gap = interval if interval is not None else max(1.0 / governor.rate, work + WAIT)
        clock += gap
        if waited:  # a view that waits for the display: its work time includes the wait
            changed = governor.frame(clock, gap, work + WAIT, pacing.ROOM_WAITED)
        else:
            changed = governor.frame(clock, gap, work)
        if changed is not None:
            changes.append(changed)
    return clock, changes


WAIT = 0.0055  # half a refresh of a 90 Hz display


def test_levels_divide_the_display_choice_and_stop_at_the_least():
    assert levels(90) == [90, 45, 30]
    assert levels(60) == [60, 30]
    assert levels(72) == [72, 36, 24]
    assert levels(144) == pytest.approx([144, 72, 48, 36, 28.8, 24])
    assert levels(30) == [30]
    assert levels(20) == [20]  # always one, even below the least


def test_a_machine_that_keeps_up_never_leaves_the_first_level():
    governor = RateGovernor(90)
    _clock, changes = run(governor, 120, work=0.005)
    assert changes == [] and governor.level == 0 and governor.rate == 90


def test_work_that_does_not_fit_steps_down_to_the_level_that_holds_it():
    governor = RateGovernor(90)
    # 13 ms of work a frame and the wait for the display: late for 90 a second (11.1 ms),
    # in time for 45 (22.2 ms).
    _clock, changes = run(governor, 30, work=0.013)
    assert changes == [45] and governor.rate == 45 and governor.steps_down == 1
    # 26 ms: late for 45 as well, in time for 30.
    governor = RateGovernor(90)
    _clock, changes = run(governor, 30, work=0.026)
    assert changes == [45, 30] and governor.rate == 30


def test_it_does_not_go_below_the_last_level():
    governor = RateGovernor(60)
    _clock, changes = run(governor, 60, work=0.2)
    assert changes == [30] and governor.rate == 30


def test_one_stall_or_a_few_late_frames_change_nothing():
    governor = RateGovernor(90)
    clock, changes = run(governor, 5, work=0.005)
    assert governor.frame(clock + 3.0, 3.0, 3.0) is None  # the system held everything up once
    clock, more = run(governor, 5, work=0.005, clock=clock + 3.0)
    for _ in range(10):  # ten late frames in a second of ninety
        clock += 0.022
        assert governor.frame(clock, 0.022, 0.02) is None
    _clock, last = run(governor, 5, work=0.005, clock=clock)
    assert changes == more == last == [] and governor.level == 0


def test_it_steps_up_again_only_when_the_work_fits_with_room():
    governor = RateGovernor(90)
    clock, _ = run(governor, 10, work=0.013)
    assert governor.rate == 45
    # Still 13 ms: more than an 11.1 ms frame. It stays, however long.
    clock, changes = run(governor, 300, work=0.013, clock=clock)
    assert changes == [] and governor.rate == 45
    # The picture gets cheaper (4 ms fits well inside 11.1 ms): back up after the hold.
    began = clock
    clock, changes = run(governor, pacing.HOLD_S + 5, work=0.004, clock=clock)
    assert changes == [90] and governor.steps_up == 1
    assert governor.changed_at - began < 3  # as soon as a second of frames showed the room


def test_it_holds_a_lower_level_for_a_while_before_trying_the_faster_one():
    governor = RateGovernor(90)
    clock, _ = run(governor, 6, work=0.013)
    down_at = governor.changed_at
    assert governor.rate == 45
    clock, changes = run(governor, 60, work=0.004, clock=clock)
    assert changes == [90] and governor.changed_at - down_at >= pacing.HOLD_S


def test_a_failed_attempt_doubles_the_wait_before_the_next_one():
    governor = RateGovernor(90)
    clock, _ = run(governor, 10, work=0.013)
    waits = []
    for _ in range(3):
        # At 45 the work looks small; at 90 the frames come late all the same (a display
        # that is waited for): the attempt fails every time.
        down_at = clock
        while governor.rate == 45:
            clock, _ = run(governor, 1, work=0.006, clock=clock)
        waits.append(clock - down_at)
        while governor.rate == 90:
            clock, _ = run(governor, 0.5, work=0.006, clock=clock, interval=0.02)
    assert waits[1] > waits[0] * 1.7 and waits[2] > waits[1] * 1.7
    assert governor.hold <= pacing.HOLD_MOST_S


def test_a_held_step_up_forgets_the_earlier_failures():
    governor = RateGovernor(90)
    clock, _ = run(governor, 10, work=0.013)
    governor.hold = 96.0
    clock, _ = run(governor, 100, work=0.004, clock=clock)
    assert governor.rate == 90
    clock, _ = run(governor, pacing.TRIAL_S + 2, work=0.004, clock=clock)
    assert governor.hold == pacing.HOLD_S


def test_another_display_starts_again_from_its_own_levels():
    governor = RateGovernor(90)
    run(governor, 10, work=0.013)
    governor.rebase(60)
    assert governor.levels == [60, 30] and governor.level == 0
    governor.level = 1
    governor.rebase(60)  # the same display again: nothing is forgotten
    assert governor.level == 1


def test_frames_without_a_known_work_time_never_step_up():
    governor = RateGovernor(90)
    clock, _ = run(governor, 10, work=0.013)
    while clock < 200:
        clock += 1 / 45
        assert governor.frame(clock, 1 / 45, None) is None
    assert governor.rate == 45


def test_the_first_seconds_of_a_window_are_not_judged():
    governor = RateGovernor(90)
    clock, changes = run(governor, pacing.START_S - 0.2, work=0.05)  # still being set up
    assert changes == [] and governor.level == 0
    clock, changes = run(governor, 20, work=0.004, clock=clock)
    assert changes == [] and governor.rate == 90
    governor.restart()  # shown again
    clock, changes = run(governor, pacing.START_S - 0.2, work=0.05, clock=clock)
    assert changes == []


def test_a_renderer_that_was_holding_the_faster_level_goes_back_to_it_after_a_disturbance():
    governor = RateGovernor(90)
    # 11.5 ms of an 11.1 ms frame, handed over without waiting for the display: frames a
    # little long, never late enough to count. It stays at 90.
    clock, changes = run(governor, 20, work=0.0115, interval=0.0117)
    assert changes == [] and governor.rate == 90
    while governor.rate == 90:  # the machine is held up for a few seconds
        clock, changes = run(governor, 0.1, work=0.030, clock=clock, interval=0.031)
    assert changes == [45]
    down_at = clock
    while governor.rate == 45 and clock - down_at < 60:
        clock, changes = run(governor, 0.1, work=0.0115, clock=clock, interval=1 / 45)
    assert governor.rate == 90 and clock - down_at < pacing.HOLD_S + 3
    clock, changes = run(governor, 60, work=0.0115, clock=clock, interval=0.0117)
    assert changes == []


def test_a_view_that_waits_for_the_display_stays_down_unless_its_work_fits_with_room():
    governor = RateGovernor(90)
    clock, changes = run(governor, 10, work=0.013, waited=True)
    assert changes == [45]
    # 16 ms and the wait: 21.5 ms of a 22.2 ms frame at 45 a second. Within 1.15 frame times
    # of 90 a second it is not, and nor within 0.95: it stays, however long.
    clock, changes = run(governor, 300, work=0.016, clock=clock, waited=True)
    assert changes == [] and governor.rate == 45
    # 7 ms and the wait (12.5 ms) would pass for a renderer that does not wait; here it must
    # fit in 0.95 of 11.1 ms, so it stays.
    clock, changes = run(governor, 300, work=0.007, clock=clock, waited=True)
    assert changes == [] and governor.rate == 45
    clock, changes = run(governor, 60, work=0.004, clock=clock, waited=True)
    assert changes == [90]
