"""Game-controller input: what the buttons and sticks mean (``mapping``), the manager and its
reader (``manager``), and reading through SDL (``sdl``) with a stand-in for the library. No
controller is needed, and none that is attached is read."""

import threading
from time import perf_counter, sleep

import pytest

from gmv.gamepad import mapping
from gmv.gamepad.manager import GamepadManager, Reader, settled
from gmv.gamepad.mapping import Mapper
from gmv.gamepad.sdl import AXES, BUTTONS, PadState, SdlPads


def pad(*buttons, **axes):
    return PadState("Test pad", frozenset(buttons), **axes)


class Play:
    """Feeds a mapper states at a clock of its own and collects what it says."""

    def __init__(self):
        self.mapper, self.clock, self.said = Mapper(), 0.0, []
        self.state = pad()
        self.send(pad())

    def send(self, state, after=0.0):
        self.clock += after
        self.state = state
        found = self.mapper.update(state, self.clock)
        self.said += found
        return found

    def wait(self, seconds, step=1 / 60):
        """Time passes with nothing changing, updated as the manager's timer would."""
        found, end = [], self.clock + seconds
        while self.clock < end - 1e-9:
            self.clock += step
            found += self.mapper.update(self.state, self.clock)
        self.said += found
        return found

    def press(self, *buttons, hold=0.05):
        found = self.send(pad(*buttons), after=0.02)
        found += self.wait(hold)
        return found + self.send(pad(), after=0.0)


# -- buttons ---------------------------------------------------------------------------------------


def test_each_button_means_one_thing_once_per_press():
    play = Play()
    assert play.press("a") == [("accept",)]
    assert play.press("b") == [("back",)]
    assert play.press("y") == [("context",)]
    assert play.press("start") == [("menu",)]
    assert play.press("l1") == [("section", -1)] and play.press("r1") == [("section", 1)]
    # Held for two seconds: still one press. No button repeats by being held.
    assert play.press("a", hold=2.0) == [("accept",)]


def test_x_the_steam_button_and_the_stick_clicks_do_nothing():
    play = Play()
    for name in ("x", "guide", "back", "left_stick", "right_stick"):
        assert play.press(name) == []
    assert "guide" in BUTTONS and "guide" not in mapping.PRESSES  # read, never acted on


def test_two_buttons_at_once_are_two_presses_and_releasing_one_is_nothing():
    play = Play()
    assert sorted(play.send(pad("a", "b"), after=0.02)) == [("accept",), ("back",)]
    assert play.send(pad("a"), after=0.02) == [] and play.send(pad(), after=0.02) == []


def test_what_is_already_down_when_input_starts_is_not_a_press():
    mapper = Mapper()
    assert mapper.update(pad("a", "down"), 0.0) == []  # held while the application started
    assert mapper.update(pad("a", "down"), 1.0) == []  # and still held: no repeat either
    assert mapper.update(pad(), 1.1) == []
    assert mapper.update(pad("a"), 1.2) == [("accept",)]


def test_a_button_held_across_a_change_of_window_does_not_press_again():
    play = Play()
    assert play.send(pad("a"), after=0.02) == [("accept",)]  # opens a dialog, say
    play.mapper.hold()  # the window in front changed
    assert play.wait(1.0) == []
    assert play.send(pad(), after=0.02) == []
    assert play.send(pad("a"), after=0.02) == [("accept",)]
    # Released and pressed again while the dialog is opening: one press, not two.
    play.mapper.hold()
    assert play.send(pad(), after=0.01) == [] and play.send(pad("b"), after=0.01) == [("back",)]


# -- directions ------------------------------------------------------------------------------------


def test_the_d_pad_moves_once_then_repeats_while_held():
    play = Play()
    assert play.send(pad("down"), after=0.02) == [("move", 0, 1)]
    assert play.wait(mapping.FIRST_S - 0.03) == []  # nothing until the first wait is over
    repeats = play.wait(0.05 + mapping.REPEAT_S * 5)
    assert 5 <= len(repeats) <= 6 and set(repeats) == {("move", 0, 1)}
    assert play.send(pad(), after=0.02) == [] and play.wait(1.0) == []


def test_each_direction_and_a_change_of_direction():
    play = Play()
    for name, step in (("up", (0, -1)), ("down", (0, 1)), ("left", (-1, 0)), ("right", (1, 0))):
        assert play.send(pad(name), after=0.02) == [("move", *step)]
        play.send(pad(), after=0.02)
    # Rolling from down to right without letting go: the new direction at once, once.
    play.send(pad("down"), after=0.02)
    assert play.send(pad("down", "right"), after=0.02) == []  # the first one held still leads
    assert play.send(pad("right"), after=0.02) == [("move", 1, 0)]


def test_a_late_update_gives_one_step_not_a_burst():
    play = Play()
    play.send(pad("down"), after=0.02)
    assert play.send(pad("down"), after=3.0) == [("move", 0, 1)]  # the interface was busy for 3 s
    assert play.send(pad("down"), after=0.01) == []


def test_the_left_stick_moves_like_the_d_pad_with_a_dead_zone():
    play = Play()
    assert play.send(pad(lx=0.3, ly=-0.2), after=0.02) == []  # resting off centre: nothing
    assert play.send(pad(ly=0.55), after=0.02) == []  # not far enough
    assert play.send(pad(ly=0.9), after=0.02) == [("move", 0, 1)]
    assert play.send(pad(ly=0.5), after=0.02) == []  # eased off a little: still held, no new step
    assert play.send(pad(ly=0.7), after=0.02) == []
    assert len(play.wait(mapping.FIRST_S + mapping.REPEAT_S)) >= 1  # and it repeats
    assert play.send(pad(ly=0.2), after=0.02) == []  # let go
    assert play.send(pad(ly=0.9), after=0.02) == [("move", 0, 1)]


def test_a_stick_trembling_at_the_edge_of_its_range_moves_once():
    play = Play()
    moves = []
    for value in (0.61, 0.58, 0.62, 0.57, 0.63, 0.59, 0.61):
        moves += play.send(pad(lx=value), after=0.01)
    assert moves == [("move", 1, 0)]


def test_a_diagonal_goes_the_way_it_leans_and_does_not_flip():
    play = Play()
    assert play.send(pad(lx=0.9, ly=0.7), after=0.02) == [("move", 1, 0)]
    assert play.send(pad(lx=0.75, ly=0.8), after=0.02) == []  # still the direction it had
    play.send(pad(), after=0.02)
    assert play.send(pad(lx=0.65, ly=-0.95), after=0.02) == [("move", 0, -1)]


def test_the_d_pad_wins_over_the_stick():
    play = Play()
    assert play.send(pad("up", lx=1.0), after=0.02) == [("move", 0, -1)]


# -- triggers and the right stick ------------------------------------------------------------------


def test_triggers_page_once_then_repeat_and_need_a_real_pull():
    play = Play()
    assert play.send(pad(rt=0.4), after=0.02) == []
    assert play.send(pad(rt=0.9), after=0.02) == [("page", 1)]
    assert play.wait(mapping.PAGE_FIRST_S - 0.05) == []
    assert play.wait(0.1 + mapping.PAGE_REPEAT_S) [:1] == [("page", 1)]
    play.send(pad(), after=0.02)
    assert play.send(pad(lt=1.0), after=0.02) == [("page", -1)]


def test_the_right_stick_scrolls_for_as_long_as_it_is_pushed_and_by_how_far():
    play = Play()
    assert play.send(pad(rx=0.1, ry=0.2), after=0.02) == [] and not play.mapper.wants_time
    play.send(pad(ry=1.0), after=0.02)
    assert play.mapper.wants_time
    full = play.wait(0.5)
    assert all(action[0] == "scroll" for action in full) and len(full) >= 25
    travelled = sum(action[2] * action[3] for action in full)
    assert travelled == pytest.approx(0.5, rel=0.1)  # half a second at full speed
    play.send(pad(ry=0.6), after=0.0)
    gentle = sum(action[2] * action[3] for action in play.wait(0.5))
    assert 0.15 < gentle < 0.3  # proportionally slower
    play.send(pad(ry=-1.0), after=0.0)
    assert all(action[2] < 0 for action in play.wait(0.1))  # and up
    play.send(pad(), after=0.02)
    assert play.wait(0.5) == [] and not play.mapper.wants_time


def test_a_controller_that_goes_away_leaves_nothing_held():
    play = Play()
    play.send(pad("down", ry=1.0), after=0.02)
    assert play.mapper.wants_time
    assert play.send(None, after=0.02) == [] and not play.mapper.wants_time
    # The one that comes back with a button down: not a press.
    assert play.send(pad("a"), after=0.5) == []
    assert play.send(pad(), after=0.02) == [] and play.send(pad("a"), after=0.02) == [("accept",)]


# -- the manager -----------------------------------------------------------------------------------


@pytest.fixture
def manager(app):
    made = GamepadManager(None)
    made.got, made.links = [], []
    made.action.connect(made.got.append)
    made.connection_changed.connect(lambda on, name: made.links.append((on, name)))
    yield made
    made.stop()


def test_the_manager_reports_connection_removal_and_return(manager):
    assert not manager.connected
    manager.feed(pad(), 0.0)
    manager.feed(pad("a"), 0.1)
    manager.feed(None, 0.2)  # unplugged, or Steam took its virtual controller away
    manager.feed(PadState("Another pad"), 0.9)  # the one made in its place
    manager.feed(PadState("Another pad", frozenset({"b"})), 1.0)
    assert manager.links == [(True, "Test pad"), (False, ""), (True, "Another pad")]
    assert manager.got == [("accept",), ("back",)] and manager.connected and manager.name == "Another pad"


def test_the_manager_runs_its_timer_only_while_something_is_held(manager):
    manager.feed(pad(), 0.0)
    assert not manager.timer.isActive()
    manager.feed(pad("a"), 0.1)
    assert not manager.timer.isActive()  # a press needs no time
    manager.feed(pad("down"), 0.2)
    assert manager.timer.isActive()
    manager.feed(pad(), 0.3)
    assert not manager.timer.isActive()
    manager.feed(pad(ry=1.0), 0.4)
    assert manager.timer.isActive()
    manager.feed(None, 0.5)
    assert not manager.timer.isActive()


def test_switched_off_nothing_is_acted_on_and_what_is_held_does_not_fire_on_switching_on(manager):
    manager.feed(pad(), 0.0)
    manager.set_enabled(False)
    manager.feed(pad("a"), 0.1)
    manager.feed(pad("a", "down"), 0.2)
    assert manager.got == [] and not manager.timer.isActive() and manager.connected
    manager.set_enabled(True)
    manager.feed(pad("a", "down"), 0.3)
    assert manager.got == []
    manager.feed(pad(), 0.4)
    manager.feed(pad("a"), 0.5)
    assert manager.got == [("accept",)]


def test_while_another_application_is_in_front_nothing_is_acted_on(manager):
    from PySide6.QtCore import Qt

    manager.feed(pad(), 0.0)
    manager.front_changed(Qt.ApplicationState.ApplicationInactive)
    manager.feed(pad("b"), 0.1)
    assert manager.got == []
    manager.front_changed(Qt.ApplicationState.ApplicationActive)
    manager.feed(pad("b"), 0.2)  # still held from before: not a press here
    manager.feed(pad(), 0.3)
    manager.feed(pad("b"), 0.4)
    assert manager.got == [("back",)]


# -- the reader ------------------------------------------------------------------------------------


class Script:
    """A source that plays a list of states, then repeats the last. Counts its reads."""

    def __init__(self, states, fail_at=None):
        self.states, self.reads, self.closed, self.fail_at = list(states), 0, False, fail_at

    def poll(self):
        self.reads += 1
        if self.fail_at == self.reads:
            raise OSError("the device went away mid-read")
        return self.states[min(self.reads - 1, len(self.states) - 1)]

    def close(self):
        self.closed = True


def read(source, seconds=0.4):
    got, lock = [], threading.Lock()

    def deliver(state):
        with lock:
            got.append(state)

    reader = Reader(source, deliver)
    reader.start()
    sleep(seconds)
    reader.stop()
    reader.join(2)
    assert not reader.is_alive()
    return got, reader


def test_the_reader_passes_on_changes_only_and_closes_its_source():
    source = Script([pad(), pad(), pad("a"), pad("a"), pad()])
    got, _reader = read(source)
    assert got == [pad(), pad("a"), pad()] and source.reads > 5 and source.closed


def test_the_reader_ignores_a_sticks_tremor():
    source = Script([pad(lx=0.5001), pad(lx=0.5004), pad(lx=0.4998), pad(lx=0.9)])
    got, _reader = read(source)
    assert [round(state.lx, 2) for state in got] == [0.5, 0.91]
    assert settled(None) is None and set(AXES) == {"lx", "ly", "rx", "ry", "lt", "rt"}


def test_the_reader_looks_for_a_controller_slowly_and_reads_one_quickly():
    none, _ = read(Script([None]), seconds=0.6), None
    source = Script([None])
    read(source, seconds=0.7)
    assert source.reads <= 3  # twice a second
    source = Script([pad()])
    read(source, seconds=0.5)
    assert 15 <= source.reads <= 40  # about sixty times a second while in use
    assert none[0] == [None]


def test_a_source_that_fails_is_reported_and_read_again():
    source = Script([pad(), pad(), pad("a")], fail_at=2)
    got, reader = read(source, seconds=1.0)
    assert got[:2] == [pad(), None] and pad("a") in got  # lost, then found again
    assert "went away" in reader.problem


def test_the_manager_reads_on_its_own_thread_and_stops(app, manager):
    seen = []
    source = Script([pad(), pad("a"), pad()])
    source.poll_ = source.poll
    source.poll = lambda: (seen.append(threading.current_thread().name), source.poll_())[1]
    manager.source = source
    manager.start()
    deadline = perf_counter() + 3
    while not manager.got and perf_counter() < deadline:
        app.processEvents()
        sleep(0.01)
    manager.stop()
    assert manager.got == [("accept",)] and set(seen) == {"gmv-gamepad"} and source.closed
    assert manager.reader is None


# -- SDL, with a stand-in for the library ----------------------------------------------------------


class Function:
    def __init__(self, call):
        self.call, self.restype, self.argtypes = call, None, None

    def __call__(self, *arguments):
        return self.call(*arguments)


class FakeSdl:
    """Enough of SDL's GameController interface to be read: ``devices`` is the list of
    attached devices (dictionaries), changed by the test as devices come and go."""

    def __init__(self):
        self.devices, self.handles, self.hints, self.updates, self.closed = [], {}, {}, 0, []
        self.next_handle = 100
        self.init_result = 0
        self.pending, self.seen, self.silent, self.calls = 0, None, False, 0

    def __getattr__(self, name):
        try:
            call = getattr(self, "_" + name)
        except AttributeError:
            raise AttributeError(name) from None
        def counted(*arguments):
            self.calls += 1
            return call(*arguments)

        function = Function(counted)
        setattr(self, name, function)
        return function

    def _SDL_SetHint(self, name, value):
        self.hints[name.decode()] = value.decode()
        return 1

    def _SDL_Init(self, _flags):
        return self.init_result

    def _SDL_GetError(self):
        return b"no joystick subsystem here"

    def _SDL_PeepEvents(self, _events, most, action, low, high):
        assert (action, low, high) == (2, 0, 0xFFFF)
        taken = min(most, self.pending)
        self.pending -= taken
        return taken

    def _SDL_QuitSubSystem(self, _flags):
        self.quit = True

    def _SDL_GameControllerUpdate(self):
        # As SDL does: looking at the devices puts an event in the queue for what changed.
        self.updates += 1
        now = repr(self.devices)
        if now != self.seen and not self.silent:
            self.pending += 1
        self.seen = now

    def _SDL_NumJoysticks(self):
        return len(self.devices)

    def _SDL_IsGameController(self, index):
        return int(self.devices[index].get("controller", True))

    def _SDL_GameControllerOpen(self, index):
        device = self.devices[index]
        if device.get("refuses"):
            return None
        self.next_handle += 1
        self.handles[self.next_handle] = device
        return self.next_handle

    def _SDL_GameControllerName(self, handle):
        return self.handles[handle]["name"].encode()

    def _SDL_GameControllerClose(self, handle):
        self.closed.append(handle)
        del self.handles[handle]

    def _SDL_GameControllerGetAttached(self, handle):
        return int(self.handles[handle] in self.devices)

    def _SDL_GameControllerGetButton(self, handle, button):
        return int(BUTTONS[button] in self.handles[handle].get("down", ()))

    def _SDL_GameControllerGetAxis(self, handle, axis):
        return self.handles[handle].get("axes", {}).get(AXES[axis], 0)


def test_sdl_finds_a_controller_by_what_it_is_not_by_name_or_path(monkeypatch):
    monkeypatch.delenv("GMV_GAMEPAD_DECK_DIRECT", raising=False)
    sdl = FakeSdl()
    pads = SdlPads(sdl)
    assert pads.available and pads.poll() is None  # nothing attached
    assert sdl.hints["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] == "1"
    assert sdl.hints["SDL_JOYSTICK_HIDAPI_STEAMDECK"] == "0"  # the Deck's controls come through Steam
    wheel = {"name": "A steering wheel", "controller": False}
    deck = {"name": "Steam Virtual Gamepad", "down": {"a", "up"}, "axes": {"lx": 32767, "ly": -32768, "rt": 16384}}
    sdl.devices += [wheel, deck]
    state = pads.poll()
    assert state.name == "Steam Virtual Gamepad" and state.buttons == {"a", "up"}
    assert state.lx == 1.0 and state.ly == -1.0 and state.rt == pytest.approx(0.5, abs=0.01) and state.rx == 0.0
    assert pads.opened == 1
    pads.poll()
    assert pads.opened == 1  # the same one: not opened again


def test_sdl_lets_go_of_a_controller_that_left_and_opens_the_one_that_appears():
    sdl = FakeSdl()
    first = {"name": "Steam Virtual Gamepad", "down": {"b"}}
    sdl.devices.append(first)
    pads = SdlPads(sdl)
    assert pads.poll().buttons == {"b"}
    handle = pads.pad
    sdl.devices.clear()  # Steam took its virtual controller away
    assert pads.poll() is None and sdl.closed == [handle] and pads.pad is None  # no stale handle kept
    assert pads.poll() is None
    sdl.devices.append({"name": "Steam Virtual Gamepad"})  # and made another
    state = pads.poll()
    assert state is not None and state.buttons == frozenset() and pads.pad != handle and pads.opened == 2
    # Two attached: the first is used, and when it goes the other is taken up.
    other = {"name": "Wireless Controller", "down": {"x"}}
    sdl.devices.append(other)
    assert pads.poll().name == "Steam Virtual Gamepad"
    del sdl.devices[0]
    assert pads.poll().name == "Wireless Controller"


def test_sdl_skips_a_controller_it_cannot_open():
    sdl = FakeSdl()
    sdl.devices += [{"name": "Locked", "refuses": True}, {"name": "Open"}]
    assert SdlPads(sdl).poll().name == "Open"


def test_the_decks_own_controls_can_be_read_directly_when_asked(monkeypatch):
    monkeypatch.setenv("GMV_GAMEPAD_DECK_DIRECT", "1")
    sdl = FakeSdl()
    SdlPads(sdl).poll()
    assert "SDL_JOYSTICK_HIDAPI_STEAMDECK" not in sdl.hints


def test_sdl_that_will_not_start_or_is_not_there_means_no_gamepad_and_no_error(monkeypatch):
    sdl = FakeSdl()
    sdl.init_result = -1
    pads = SdlPads(sdl)
    assert pads.poll() is None and not pads.available and "no joystick subsystem" in pads.problem
    assert pads.poll() is None
    pads.close()
    from gmv.gamepad import sdl as module

    monkeypatch.setattr(module, "library_names", lambda: ["/nonexistent/libSDL2-nowhere.so"])
    missing = SdlPads()
    assert not missing.available and "libSDL2-nowhere" in missing.problem and missing.poll() is None
    missing.close()


def test_closing_gives_the_controller_back_and_it_can_be_started_again():
    sdl = FakeSdl()
    sdl.devices.append({"name": "Pad"})
    pads = SdlPads(sdl)
    pads.poll()
    pads.close()
    assert sdl.handles == {} and sdl.quit and not pads.started
    assert pads.poll().name == "Pad"  # switched on again in Settings


def test_a_read_is_two_calls_while_nothing_happens_and_asks_for_everything_when_something_does():
    from gmv.gamepad import sdl as module

    sdl = FakeSdl()
    device = {"name": "Pad"}
    sdl.devices.append(device)
    pads = SdlPads(sdl)
    pads.poll()
    asked, before = pads.asked, sdl.calls
    for _ in range(module.CHECK_EVERY - 2):
        assert pads.poll().buttons == frozenset()
    assert pads.asked == asked and sdl.calls - before == 2 * (module.CHECK_EVERY - 2)  # look, take events
    device["down"] = {"a"}
    assert pads.poll().buttons == {"a"} and pads.asked == asked + 1  # at once, at that read
    device["axes"] = {"ry": 32767}
    assert pads.poll().ry == 1.0
    for _ in range(module.CHECK_EVERY * 3):  # and it is checked now and then all the same
        pads.poll()
    assert asked + 2 < pads.asked <= asked + 2 + 4 and pads.by_events


def test_a_long_burst_of_events_is_taken_whole():
    from gmv.gamepad import sdl as module

    sdl = FakeSdl()
    sdl.devices.append({"name": "Pad"})
    pads = SdlPads(sdl)
    pads.poll()
    sdl.pending = module.EVENTS_AT_ONCE * 2 + 5
    pads.poll()
    assert sdl.pending == 0


def test_if_events_fail_to_announce_a_change_every_read_asks_from_then_on():
    from gmv.gamepad import sdl as module

    sdl = FakeSdl()
    device = {"name": "Pad"}
    sdl.devices.append(device)
    pads = SdlPads(sdl)
    pads.poll()
    sdl.silent = True  # a library whose queue says nothing
    device["down"] = {"b"}
    states = [pads.poll() for _ in range(module.CHECK_EVERY)]
    assert states[-1].buttons == {"b"} and not pads.by_events  # found at the check, and noted
    device["down"] = set()
    assert pads.poll().buttons == frozenset()  # from now on: at the very next read
    sdl.devices.clear()
    assert pads.poll() is None  # and a controller that leaves is noticed at once too
