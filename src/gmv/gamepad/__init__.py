"""Game-controller support: reading a controller (``sdl``, ``manager``), what its buttons
mean (``mapping``) and getting about the interface with them (``navigation``). Independent
of capture, analysis and drawing. See docs/STEAM_DECK_GAMEPAD.md."""

from .manager import GamepadManager
from .mapping import Mapper
from .navigation import Navigator
from .sdl import PadState, SdlPads

__all__ = ["GamepadManager", "Mapper", "Navigator", "PadState", "SdlPads", "install"]


def install(app, home, source=None):
    """One manager and one navigator for the application, reading ``source`` (default: the
    system's controllers through SDL). Returns ``(manager, navigator)``; the caller starts
    the manager."""
    manager = GamepadManager(SdlPads() if source is None else source, parent=app)
    navigator = Navigator(app, home, manager)
    return manager, navigator
