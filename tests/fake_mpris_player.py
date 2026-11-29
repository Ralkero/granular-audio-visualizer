"""One stand-in MPRIS player, run as a program of its own by ``tests/fake_mpris.py``.

    python fake_mpris_player.py <bus address> <configuration as JSON>

It owns ``org.mpris.MediaPlayer2.<suffix>`` on the given (private) bus, answers ``Get`` and
``GetAll`` for both MPRIS interfaces, and follows commands read from standard input, one
JSON object per line: ``change`` (properties, announced with ``PropertiesChanged``), ``set``
(changed silently), ``seek`` (with or without ``Seeked``), ``emit`` (any signal, for players
that send wrong types), ``position_error``, ``position`` (answered on standard output) and
``quit`` (the program ends, so its name goes as a real player's does).

A program of its own, because a player exported from Python inside the test process would
share Qt's D-Bus thread with the backend under test, and Qt calls a Python player from that
thread while holding locks the test's own calls wait for.

Values are JSON; ``{"$path": "/x"}`` stands for a D-Bus object path. PySide6 sends an empty
list as ``av`` and a small integer as ``i``; the backend reads values whatever their type.
"""

import json
import os
import sys
import time

from PySide6.QtCore import QCoreApplication, QSocketNotifier
from PySide6.QtDBus import (
    QDBusConnection,
    QDBusMessage,
    QDBusObjectPath,
    QDBusVariant,
    QDBusVirtualObject,
)

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"
ROOT = "org.mpris.MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPERTIES = "org.freedesktop.DBus.Properties"


def decode(value):
    if isinstance(value, dict):
        if set(value) == {"$path"}:
            return QDBusObjectPath(value["$path"])
        return {key: decode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [decode(item) for item in value]
    return value


def answer(message, value):
    """A reply carrying ``value``. ``createReply([value])`` would be read by PySide6 as its
    one-value overload and send the list itself (``av``)."""
    reply = message.createReply()
    reply.setArguments([value])
    return reply


class Player(QDBusVirtualObject):
    def __init__(self, connection, config):
        super().__init__()
        self.connection = connection
        self.root = {
            "Identity": config["identity"],
            "DesktopEntry": config["suffix"],
            "CanQuit": False,
            "CanRaise": False,
            "HasTrackList": False,
        }
        self.speed = config["speed"]
        self.base_us, self.base_at = config["position_us"], time.monotonic()
        self.reports_position = config["properties"] is None
        self.player = (
            decode(config["properties"])
            if config["properties"] is not None
            else {
                "PlaybackStatus": config["status"],
                "Metadata": decode(config["meta"]),
                "Rate": config["rate"],
                "CanControl": True,
                "CanPlay": True,
                "CanPause": True,
                "CanSeek": True,
                "CanGoNext": True,
                "CanGoPrevious": True,
            }
        )
        self.position_error = None

    def position(self):
        value = self.base_us
        if self.player.get("PlaybackStatus") == "Playing":
            rate = self.player.get("Rate", 1.0)
            rate = rate if isinstance(rate, (int, float)) else 1.0
            value += (time.monotonic() - self.base_at) * 1e6 * self.speed * rate
        return int(value)

    def properties(self, interface):
        if interface == ROOT:
            return dict(self.root)
        if interface == PLAYER:
            values = dict(self.player)
            if self.reports_position and self.position_error is None:
                values["Position"] = self.position()
            return values
        return None

    def introspect(self, path):
        return ""

    def handleMessage(self, message, connection):  # noqa: N802 (Qt's name)
        interface, member, arguments = message.interface(), message.member(), message.arguments()
        if interface == PROPERTIES and member == "GetAll":
            values = self.properties(arguments[0] if arguments else "")
            reply = (
                answer(message, values)
                if values is not None
                else message.createErrorReply(
                    "org.freedesktop.DBus.Error.UnknownInterface", "no such interface"
                )
            )
        elif interface == PROPERTIES and member == "Get":
            name = arguments[1] if len(arguments) > 1 else ""
            values = self.properties(arguments[0] if arguments else "") or {}
            if name == "Position" and self.position_error:
                reply = message.createErrorReply(*self.position_error)
            elif name in values:
                reply = answer(message, QDBusVariant(values[name]))
            else:
                reply = message.createErrorReply("org.freedesktop.DBus.Error.UnknownProperty", name)
        else:
            reply = message.createErrorReply("org.freedesktop.DBus.Error.UnknownMethod", member)
        connection.send(reply)
        return True

    def emit(self, interface, member, arguments):
        message = QDBusMessage.createSignal(PATH, interface, member)
        message.setArguments(list(arguments))
        self.connection.send(message)

    def command(self, order):
        what = order["do"]
        if what in ("change", "set"):
            values = decode(order["values"])
            if "PlaybackStatus" in values:
                self.base_us, self.base_at = self.position(), time.monotonic()
            if "Metadata" in values:
                self.base_us, self.base_at = 0, time.monotonic()
            self.player.update(values)
            if what == "change":
                self.emit(
                    PROPERTIES, "PropertiesChanged", [PLAYER, values, order.get("invalidated", [])]
                )
        elif what == "seek":
            self.base_us, self.base_at = order["position_us"], time.monotonic()
            if order.get("signal", True):
                self.emit(PLAYER, "Seeked", [order["position_us"]])
        elif what == "emit":
            self.emit(order["interface"], order["member"], decode(order["arguments"]))
        elif what == "position_error":
            self.position_error = tuple(order["error"]) if order["error"] else None
        elif what == "position":
            print(json.dumps({"position": self.position()}), flush=True)
        elif what == "quit":
            os._exit(0)
        print(json.dumps({"done": what}), flush=True)


def main():
    address, config = sys.argv[1], json.loads(sys.argv[2])
    app = QCoreApplication(sys.argv[:1])
    connection = QDBusConnection.connectToBus(address, "fake-player")
    player = Player(connection, config)
    if not (
        connection.registerVirtualObject(PATH, player)
        and connection.registerService(PREFIX + config["suffix"])
    ):
        print(json.dumps({"error": connection.lastError().message()}), flush=True)
        return 1
    notifier = QSocketNotifier(sys.stdin.fileno(), QSocketNotifier.Type.Read)

    def read():
        line = sys.stdin.readline()
        if not line:  # the test ended
            os._exit(0)
        player.command(json.loads(line))

    notifier.activated.connect(read)
    print(json.dumps({"ready": True}), flush=True)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
