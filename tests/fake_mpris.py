"""Stand-in MPRIS players on a private D-Bus bus, for the media-session tests.

``PrivateBus`` starts a ``dbus-daemon`` of the test's own (never the user's session bus): a
socket in a new temporary folder, any name may be owned. ``FakePlayer`` starts one stand-in
player on it as a program of its own (``tests/fake_mpris_player.py``), as a real player
is, and tells it what to do: change its properties (announced with ``PropertiesChanged``),
seek (with or without ``Seeked``), send signals with wrong types, fail position queries,
quit. Its position runs on the monotonic clock at its own speed, so a player whose clock
runs fast or slow can be stood in for.

Values are JSON; ``path("/x")`` stands for a D-Bus object path.
"""

import ctypes
import json
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from itertools import count
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtDBus import QDBusConnection

PREFIX = "org.mpris.MediaPlayer2."
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPERTIES = "org.freedesktop.DBus.Properties"
PROGRAM = Path(__file__).with_name("fake_mpris_player.py")
CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:dir={folder}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""
_names = count(1)


def available():
    """Why these stand-ins cannot run here, or ''."""
    if not sys.platform.startswith("linux"):
        return "D-Bus media sessions are read on Linux only"
    if not shutil.which("dbus-daemon"):
        return "dbus-daemon is not installed"
    return ""


def die_with_parent():
    """The daemon ends when the test process does, even if that one crashes."""
    ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


class PrivateBus:
    def __init__(self):
        self.connections, self.players = [], []
        self.folder = Path(tempfile.mkdtemp(prefix="gmvbus"))  # short: socket paths are limited
        config = self.folder / "bus.conf"
        config.write_text(CONFIG.format(folder=self.folder), encoding="utf-8")
        self.process = subprocess.Popen(
            [
                "dbus-daemon",
                "--config-file",
                str(config),
                "--nofork",
                "--print-address=1",
                "--nopidfile",
            ],
            stdout=subprocess.PIPE,
            text=True,
            preexec_fn=die_with_parent,
        )
        self.address = self.process.stdout.readline().strip()
        if not self.address:
            self.close()
            raise RuntimeError("the private dbus-daemon did not start")

    def connect(self, prefix="gmv-test"):
        name = f"{prefix}-{next(_names)}"
        connection = QDBusConnection.connectToBus(self.address, name)
        assert connection.isConnected(), connection.lastError().message()
        self.connections.append(name)
        return connection

    def close(self):
        for player in self.players:
            player.quit()
        for name in self.connections:
            QDBusConnection.disconnectFromBus(name)
        self.connections = []
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(5)
        if self.process.stdout:
            self.process.stdout.close()
        shutil.rmtree(self.folder, ignore_errors=True)


def wait_for(condition, timeout=3.0):
    """Run Qt's event loop until ``condition()`` is true; returns its last value."""
    deadline = time.monotonic() + timeout
    while True:
        QCoreApplication.processEvents()
        value = condition()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(0.005)


def settle(seconds=0.2):
    wait_for(lambda: False, seconds)


def deferred_deletes():
    """Delete the objects given to ``deleteLater``, as Qt's event loop does on its way out;
    ``processEvents`` outside a running loop leaves them."""
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def path(value):
    return {"$path": value}


def metadata(track="1", title="First Song", artists=("Example Artist",), album="Example Album",
             length_us=200_000_000, trackid_as="path"):  # fmt: skip
    """An MPRIS Metadata dictionary; any value given as None is left out."""
    values = {}
    if track is not None:
        identifier = f"/org/example/track/{track}"
        values["mpris:trackid"] = path(identifier) if trackid_as == "path" else identifier
    if length_us is not None:
        values["mpris:length"] = length_us
    if title is not None:
        values["xesam:title"] = title
    if artists is not None:
        values["xesam:artist"] = list(artists)
    if album is not None:
        values["xesam:album"] = album
    return values


class FakePlayer:
    """One stand-in player, a program of its own once started."""

    def __init__(self, bus, suffix="fake", identity="Fake Player", status="Stopped", meta=None,
                 position_us=0, rate=1.0, speed=1.0, properties=None):  # fmt: skip
        self.bus = bus
        self.service = PREFIX + suffix
        self.config = {
            "suffix": suffix,
            "identity": identity,
            "status": status,
            "meta": meta if meta is not None else metadata(),
            "position_us": position_us,
            "rate": rate,
            "speed": speed,
            "properties": properties,
        }
        self.process = None

    def start(self):
        self.process = subprocess.Popen(
            [sys.executable, str(PROGRAM), self.bus.address, json.dumps(self.config)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            preexec_fn=die_with_parent,
        )
        first = json.loads(self.process.stdout.readline() or "{}")
        assert first.get("ready"), f"the stand-in player did not start: {first}"
        self.bus.players.append(self)
        return self

    def order(self, **command):
        """Send a command and wait until the player has carried it out."""
        self.process.stdin.write(json.dumps(command) + "\n")
        self.process.stdin.flush()
        answers = {}
        while True:
            line = json.loads(self.process.stdout.readline() or '{"done": null}')
            answers.update(line)
            if "done" in line:
                return answers

    def change(self, invalidated=(), **values):
        """Change Player properties and announce them, as MPRIS asks."""
        self.order(do="change", values=values, invalidated=list(invalidated))

    def set(self, **values):
        """Change Player properties without saying so."""
        self.order(do="set", values=values)

    def seek(self, position_us, signal=True):
        self.order(do="seek", position_us=position_us, signal=signal)

    def jump(self, position_us):
        """Move without saying so: a seek the player does not announce."""
        self.seek(position_us, signal=False)

    def emit(self, interface, member, *arguments):
        self.order(do="emit", interface=interface, member=member, arguments=list(arguments))

    def fail_position(self, name, text):
        self.order(do="position_error", error=[name, text])

    def position(self):
        return self.order(do="position")["position"]

    def quit(self):
        """The program ends: its connection closes and its name goes."""
        if self.process is not None and self.process.poll() is None:
            self.process.stdin.write(json.dumps({"do": "quit"}) + "\n")
            self.process.stdin.flush()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)
        if self.process is not None:
            for stream in (self.process.stdin, self.process.stdout):
                stream.close()
