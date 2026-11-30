"""Game controllers through SDL's GameController interface, by ``ctypes``. No Qt here.

SDL is the library Steam Input is made for: Steam presents the controller it wants a
program to see (on a Steam Deck in Gaming Mode, one virtual gamepad that carries the Deck's
own buttons and sticks in the layout chosen for the program) and tells SDL, through the
environment it starts the program with, which devices to show and which to leave alone. SDL
names every controller's buttons and axes the same way (A, B, the D-pad, the left stick ...),
whatever the device calls them, so nothing here knows a device path, an event code or a
controller's name.

The library is the system's (``libSDL2-2.0.so.0``: SDL 2, or SDL 3 through its SDL 2
interface, which SteamOS and the current desktop distributions carry); ``GMV_SDL_LIBRARY``
names another, and the optional ``pysdl2-dll`` package supplies one where the system has
none (Windows). Without a library there is no gamepad support and nothing else changes.

On a Steam Deck SDL can also read the Deck's controls directly, beside Steam. That is
switched off here: outside Gaming Mode Steam turns the same presses into keys and mouse
movement for the desktop, and a program that read them directly as well would act on every
press twice. ``GMV_GAMEPAD_DECK_DIRECT=1`` switches it back on, for a Deck with no Steam
running.
"""

import ctypes
import ctypes.util
import os
import sys
from dataclasses import dataclass

INIT_GAMECONTROLLER = 0x2000
BUTTONS = ("a", "b", "x", "y", "back", "guide", "start", "left_stick", "right_stick", "l1", "r1",
           "up", "down", "left", "right")  # fmt: skip
"""SDL_GameControllerButton, in SDL's order. ``guide`` is the Steam button where a device
reports one: read with the rest and never acted on."""
AXES = ("lx", "ly", "rx", "ry", "lt", "rt")  # SDL_GameControllerAxis, in SDL's order
AXIS_MOST = 32767.0


@dataclass(frozen=True)
class PadState:
    """One controller at one moment: which buttons are down, and its axes (sticks -1..1 with
    down and right positive, triggers 0..1)."""

    name: str = ""
    buttons: frozenset = frozenset()
    lx: float = 0.0
    ly: float = 0.0
    rx: float = 0.0
    ry: float = 0.0
    lt: float = 0.0
    rt: float = 0.0


def library_names():
    """Where to look for SDL, most wanted first."""
    names = []
    if os.environ.get("GMV_SDL_LIBRARY"):
        names.append(os.environ["GMV_SDL_LIBRARY"])
    try:  # the optional pysdl2-dll package: a folder with the library in it
        import sdl2dll

        folder = sdl2dll.get_dllpath()
        names += [os.path.join(folder, name) for name in sorted(os.listdir(folder)) if "SDL2" in name and "_" not in name]
    except Exception:  # noqa: BLE001 - not installed, or laid out differently: the system's then
        pass
    if sys.platform == "win32":
        names.append("SDL2.dll")
    elif sys.platform == "darwin":
        names += ["libSDL2-2.0.0.dylib", "libSDL2.dylib"]
    else:
        names += ["libSDL2-2.0.so.0", "libSDL2.so"]
    found = ctypes.util.find_library("SDL2")
    if found:
        names.append(found)
    return names


def load_library():
    """The SDL library, or None with the reason it could not be had."""
    problems = []
    for name in library_names():
        try:
            return ctypes.CDLL(name), ""
        except OSError as error:
            problems.append(f"{name}: {error}")
    return None, "; ".join(problems) or "no SDL library was found"


class SdlPads:
    """The first attached game controller, read without waiting. ``poll()`` gives its state,
    or None while there is none; a controller that goes away is let go of at once and the
    next one that appears (the same one back, or the one Steam made in its place) is opened.

    Everything is called from one thread (``reader.Reader``'s): SDL is started there, on the
    first ``poll()``, and stopped there by ``close()``.
    """

    def __init__(self, library=None):
        self.sdl, self.problem = (library, "") if library is not None else load_library()
        self.pad = None  # SDL's handle of the controller that is open
        self.name = ""
        self.started = False
        self.opened = 0  # controllers opened so far: for diagnostics and tests

    @property
    def available(self):
        return self.sdl is not None

    def start(self):
        sdl = self.sdl
        sdl.SDL_GetError.restype = ctypes.c_char_p
        sdl.SDL_GameControllerOpen.restype = ctypes.c_void_p
        sdl.SDL_GameControllerName.restype = ctypes.c_char_p
        sdl.SDL_GameControllerName.argtypes = [ctypes.c_void_p]
        sdl.SDL_GameControllerClose.argtypes = [ctypes.c_void_p]
        sdl.SDL_GameControllerGetAttached.argtypes = [ctypes.c_void_p]
        sdl.SDL_GameControllerGetButton.argtypes = [ctypes.c_void_p, ctypes.c_int]
        sdl.SDL_GameControllerGetButton.restype = ctypes.c_uint8
        sdl.SDL_GameControllerGetAxis.argtypes = [ctypes.c_void_p, ctypes.c_int]
        sdl.SDL_GameControllerGetAxis.restype = ctypes.c_int16
        sdl.SDL_SetHint.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        # There is no SDL window, so SDL never thinks this program has the keyboard: read anyway.
        sdl.SDL_SetHint(b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"1")
        sdl.SDL_SetHint(b"SDL_NO_SIGNAL_HANDLERS", b"1")  # Ctrl+C stays Python's
        if os.environ.get("GMV_GAMEPAD_DECK_DIRECT") != "1":
            sdl.SDL_SetHint(b"SDL_JOYSTICK_HIDAPI_STEAMDECK", b"0")  # see the module's text
        if sdl.SDL_Init(INIT_GAMECONTROLLER) != 0:
            self.problem = (sdl.SDL_GetError() or b"").decode(errors="replace") or "SDL could not start"
            self.sdl = None
            return
        # State is read by asking, never from SDL's queue: nothing is put in it.
        sdl.SDL_GameControllerEventState(0)
        sdl.SDL_JoystickEventState(0)
        self.started = True

    def find(self):
        sdl = self.sdl
        for index in range(sdl.SDL_NumJoysticks()):
            if not sdl.SDL_IsGameController(index):
                continue
            pad = sdl.SDL_GameControllerOpen(index)
            if pad:
                self.pad = pad
                self.name = (sdl.SDL_GameControllerName(pad) or b"").decode(errors="replace") or "Game controller"
                self.opened += 1
                return

    def release(self):
        if self.pad is not None:
            self.sdl.SDL_GameControllerClose(self.pad)
        self.pad, self.name = None, ""

    def poll(self):
        if self.sdl is None:
            return None
        if not self.started:
            self.start()
            if self.sdl is None:
                return None
        sdl = self.sdl
        sdl.SDL_GameControllerUpdate()  # also where SDL notices controllers coming and going
        if self.pad is not None and not sdl.SDL_GameControllerGetAttached(self.pad):
            self.release()
        if self.pad is None:
            self.find()
            if self.pad is None:
                return None
        pad = self.pad
        buttons = frozenset(name for index, name in enumerate(BUTTONS) if sdl.SDL_GameControllerGetButton(pad, index))
        axes = [max(-1.0, sdl.SDL_GameControllerGetAxis(pad, index) / AXIS_MOST) for index in range(len(AXES))]
        return PadState(self.name, buttons, *axes)

    def close(self):
        if self.sdl is not None and self.started:
            self.release()
            self.sdl.SDL_QuitSubSystem(INIT_GAMECONTROLLER)
            self.started = False
