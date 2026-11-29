"""The media-session diagnostic's report: one readable JSON file, written on this computer.

It says which players were seen and which one was selected, which metadata each of them
gave and how often, every event in the log with its before and after values and its
track-change evidence, the position query and resynchronization figures, and the errors.
It names what was playing, so it is written to a folder outside any repository
(``gmv.paths.media_reports_folder``) and never sent anywhere.
"""

import json
import os
import platform
from datetime import datetime
from pathlib import Path

from .. import __version__, host, paths
from .model import EVIDENCE, UNAVAILABLE

FORMAT = "gmv-media-session-diagnostic"
VERSION = 1
PRIVACY = (
    "This report names what was playing (titles, artists, albums, track IDs). It is kept on "
    "this computer: do not commit it to a repository or upload it."
)


def distribution():
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return None


def system_info(backend_name=None):
    """The system and the runtime, without anything that identifies the person or the
    machine (no host name, user name or device names)."""
    try:
        import PySide6
        from PySide6.QtCore import qVersion

        pyside, qt = PySide6.__version__, qVersion()
    except ImportError:
        pyside = qt = None
    return {
        "system": host.name(),
        "platform": platform.platform(),
        "distribution": distribution() if host.system() == "linux" else None,
        "desktop": os.environ.get("XDG_CURRENT_DESKTOP"),
        "session_type": os.environ.get("XDG_SESSION_TYPE"),
        "python": platform.python_version(),
        "pyside6": pyside,
        "qt": qt,
        "gmv": __version__,
        "media_session_backend": backend_name,
    }


def stamp(monitor, monotonic):
    if monotonic is None:
        return None
    wall = monitor.started_wall + (monotonic - monitor.started)
    return datetime.fromtimestamp(wall).isoformat(timespec="milliseconds")


def share(count, total):
    return f"{count} of {total}" if total else "no metadata seen"


def track_dict(track):
    if track is None:
        return None
    return {
        "title": track.title,
        "artists": list(track.artists),
        "album": track.album,
        "track_id": track.track_id,
        "track_id_usable": track.track_id_usable,
        "track_id_note": track.track_id_note or None,
        "length_s": track.length,
        "length_note": track.length_note or None,
        "metadata_keys": list(track.keys),
    }


def player_report(monitor, player, now):
    updates = player.metadata_updates
    estimate, stale = monitor.estimate(player.key, now)
    return {
        "bus_name": player.key,
        "identity": player.identity,
        "desktop_entry": player.desktop_entry,
        "selected_as_gmv_source": player.key == monitor.selected,
        "present_at_export": player.present,
        "status_at_export": player.status_text(),
        "first_seen": stamp(monitor, player.first_seen),
        "last_seen": stamp(monitor, player.last_seen if not player.present else now),
        "appearances": player.appearances,
        "disappearances": player.disappearances,
        "track_at_export": track_dict(player.track),
        "metadata": {
            "updates": updates,
            "sent_again_unchanged": player.metadata_repeats,
            "track_id_usable": share(player.id_usable_updates, updates),
            "track_id_notes": sorted(player.id_notes),
            "length_notes": sorted(player.length_notes),
            "field_availability": {
                name: share(player.field_counts.get(name, 0), updates)
                for name in ("title", "artist", "album", "track ID", "length")
            },
            "keys_seen": sorted(player.keys_seen),
            "value_types": dict(sorted(player.types_seen.items())),
            "unreadable_keys": sorted(player.unsupported_keys),
            "track_id_unchanged_while_title_changed": player.id_unreliable,
        },
        "properties_not_provided": sorted(player.missing),
        "capabilities": player.capabilities,
        "rate": player.rate,
        "track_change_evidence": {level: player.evidence.get(level, 0) for level in EVIDENCE},
        "position": {
            "estimated_at_export_s": estimate,
            "estimate_stale": stale,
            "last_reported_s": player.last_reported,
            "last_estimate_error_ms": None
            if player.last_drift is None
            else round(player.last_drift * 1000, 1),
            "queries": player.polls,
            "answers": player.replies,
            "failures": dict(player.failures),
            "answers_overtaken_by_an_event": player.discarded,
            "resynchronizations": player.resyncs,
            "answer_latency_ms": player.latency_ms.report(),
            "steady_drift_ms": player.drift_ms.report(),
            "max_steady_drift_ms": round(player.max_drift_ms, 1),
            "seeks_signalled": player.seeks_signalled,
            "small_seeks_not_logged": player.small_seeks,
            "seeks_found_by_query": player.seeks_found,
            "position_not_advancing": player.stuck_reports,
        },
    }


def summary(monitor):
    """Plain sentences at the top of the report."""
    lines = []
    if not monitor.players:
        lines.append("No media player was seen.")
    for player in monitor.players.values():
        updates = player.metadata_updates
        evidence = player.evidence
        drift = player.drift_ms.report()
        lines.append(
            f"{player.name} ({player.key}): seen {player.appearances} time(s), disconnected "
            f"{player.disappearances} time(s). Track ID in {share(player.id_usable_updates, updates)} "
            f"metadata updates; title in {share(player.field_counts.get('title', 0), updates)}. "
            f"Track changes: {evidence.get('strong', 0)} strong (track ID), "
            f"{evidence.get('moderate', 0)} moderate (metadata only), {evidence.get('weak', 0)} weak "
            f"(position back to the start). Position: {player.replies} of {player.polls} queries "
            f"answered"
            + (f", steady estimate error p95 {drift['p95']:.0f} ms" if drift else "")
            + "."
        )
    selected = monitor.selected
    lines.append(f"GMV's selected source: {selected or 'none was selected'}.")
    return lines


def build(monitor, capture=None, backend_name=None, problem="", now=None):
    """The report as a dictionary, ready for ``json.dump``."""
    now = monitor.clock() if now is None else now
    return {
        "format": FORMAT,
        "version": VERSION,
        "created": datetime.now().isoformat(timespec="seconds"),
        "privacy": PRIVACY,
        "summary": summary(monitor),
        "system": system_info(backend_name),
        "backend_problem": problem or None,
        "monitoring": {
            "started": stamp(monitor, monitor.started),
            "duration_s": round(now - monitor.started, 1),
            "position_query_interval_s": getattr(monitor.backend, "poll_s", None),
        },
        "selected_source": monitor.selected,
        "selection_history": list(monitor.selections),
        "players": [player_report(monitor, p, now) for p in monitor.players.values()],
        "track_change_evidence": monitor.evidence_counts(),
        "event_counts": dict(sorted(monitor.counts.items())),
        "events_total": monitor.total_events,
        "events_kept": len(monitor.events),
        "events": [event.as_dict() for event in monitor.events],
        "polling": monitor.statistics(),
        "errors": list(monitor.errors),
        "capture_at_export": capture,
        "notes": [
            "The media sessions are what players say about themselves. The capture is the "
            "audio of the default output, whatever plays it. GMV does not compare the sound "
            "with the metadata (no fingerprinting).",
            f'Missing values are written as null or "{UNAVAILABLE}"; nothing is guessed.',
        ],
    }


def write(report, folder=None):
    """Write ``report`` to a new file in ``folder`` (by default the media reports folder)
    and return its path."""
    folder = paths.writable_folder(folder or paths.media_reports_folder(), "media-session reports")
    name = f"media-session-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path = Path(folder) / name
    suffix = 1
    while path.exists():
        suffix += 1
        path = Path(folder) / f"{name[:-5]}-{suffix}.json"
    path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    return path
