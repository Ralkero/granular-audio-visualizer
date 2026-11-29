"""Media sessions: what the players on this machine say they are playing.

A diagnostic, separate from capture and analysis. It reads the players' own reports (title,
artist, album, track ID, length, playback status, position, rate) through the system's
standard media-session interface, and never controls a player, records audio or identifies
music from its sound. What GMV captures is a different thing: the audio of the default
output, whichever program plays it. The two are never taken to be the same.

The parts:

* ``gmv.media.model``: platform-neutral values (``Track``, ``PositionClock``) and the
  track-change evidence rules (``classify``);
* ``gmv.media.monitor``: ``MediaMonitor``, which keeps every player, the event log, the
  statistics and the source a person selected; it never selects one by itself;
* ``gmv.media.report``: the exported report;
* a backend for the system, which turns what the system reports into calls on the monitor.
  Linux: ``gmv.media.mpris`` (MPRIS over D-Bus, with Qt's D-Bus module). A Windows backend
  (Global System Media Transport Controls) would implement the same few methods.

A backend has ``name`` (words for the interface), ``start(monitor)``, ``stop()`` and
``request_position(key)``, and calls the monitor's ``appeared``, ``vanished``, ``identity``,
``properties``, ``seeked``, ``query_sent``, ``position`` and ``failure``.
"""

from .. import host


def open_backend():
    """(backend, problem): this system's media-session backend, not started, or None and a
    sentence saying why there is none."""
    kind = host.media_sessions()
    if kind is None:
        return None, f"Reading media sessions is not available on {host.name()} yet."
    try:
        from .mpris import MprisBackend, session_connection
    except ImportError as exc:
        return None, f"Qt's D-Bus module cannot be loaded: {exc}."
    connection, problem = session_connection()
    if connection is None:
        return None, problem
    return MprisBackend(connection), ""
