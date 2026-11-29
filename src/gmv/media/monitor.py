"""The media-session monitor: one record per player, the event log and the statistics.

A backend calls it with what its system reports (a player appeared or vanished, properties
changed, a seek, a position reply) on the thread the window runs on; the window reads it.
It never controls a player, never chooses a source by itself and keeps no audio. Nothing
here knows D-Bus or Qt, so it is tested with a clock of the test's own.
"""

import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime

from ..diagnostics import RunningStats
from .model import (
    MODERATE,
    STRONG,
    UNAVAILABLE,
    WEAK,
    PositionClock,
    changed_fields,
    classify,
)

LOG_SIZE = 2000
# A position query whose answer differs from the estimate by more than this, with no event
# in between, is a jump: a seek the player did not announce, or a return to the start.
JUMP_S = 1.0
# A jump that lands this close to the start is a return to the start (weak evidence of a
# replay); a jump elsewhere is a seek.
START_S = 2.0
# Resynchronizations smaller than this are counted but not written in the log.
NOTABLE_DRIFT_S = 0.25
# Answers in a row that report the same position while the player says Playing before it
# is flagged as not advancing.
STUCK_POLLS = 3
# Without a position answer for this long, a running estimate is shown as stale.
STALE_S = 5.0
# Players send a new track's details in pieces: a browser was seen sending the new track ID
# first and the title and artist about 11 ms later, each in a signal of its own. A title or
# artist that changes this soon after a track change, with the same track ID (or still
# none), completes that change instead of starting another; a track ID that follows a
# title change this soon is the same change, now with strong evidence.
SETTLE_S = 1.0
# Spotify announces "seeks" of a tenth of a second or so around every track change and now
# and then during play (seen on real playback: 10 of 12 Seeked signals moved the position by
# 0.2 s or less). A Seeked that lands this close to the estimate corrects the clock and is
# counted, but is not a seek anyone made and is not logged as one.
SMALL_SEEK_S = 0.25
TITLES = {
    "discovered": "Player discovered",
    "first_read": "First reading",
    "reconnected": "Player reconnected",
    "disconnected": "Player disconnected",
    "started": "Playback started",
    "paused": "Paused",
    "resumed": "Resumed",
    "stopped": "Stopped",
    "status": "Playback status changed",
    "metadata": "Metadata changed (same track)",
    "metadata_repeat": "Metadata sent again, unchanged",
    "no_track": "No current track",
    "track_id": "Track ID changed",
    "track_change": "Track changed (by metadata)",
    "late_details": "Track details completed (same change)",
    "position_reset": "Position returned to the start",
    "seek": "Seek detected",
    "resync": "Position resynchronized",
    "position_stuck": "Position not advancing",
    "rate": "Rate changed",
    "capabilities": "Capabilities changed",
    "selected": "Selected source changed",
    "ambiguous": "Several players playing",
    "error": "Error",
}


def usable_id(track):
    """The track's ID when it tells tracks apart, else None."""
    return track.track_id if track is not None and track.track_id_usable else None


@dataclass(frozen=True)
class Event:
    number: int
    elapsed: float  # seconds since the monitor started
    wall: str  # local time of day, to the millisecond
    kind: str
    player: str | None
    before: str | None = None
    after: str | None = None
    evidence: str | None = None
    note: str = ""

    @property
    def title(self):
        return TITLES.get(self.kind, self.kind)

    def as_dict(self):
        return {
            "number": self.number,
            "elapsed_s": round(self.elapsed, 3),
            "time": self.wall,
            "kind": self.kind,
            "event": self.title,
            "player": self.player,
            "before": self.before,
            "after": self.after,
            "evidence": self.evidence,
            "note": self.note,
        }


def seconds(value):
    """A position or length in words: ``m:ss.s``, or "unavailable"."""
    if value is None:
        return UNAVAILABLE
    minutes, rest = divmod(max(0.0, value), 60)
    return f"{int(minutes)}:{rest:04.1f}"


class Player:
    """What is known about one player (one bus name). It is kept after the player
    disappears, so a reconnection is seen as one."""

    def __init__(self, key, now):
        self.key = key
        self.identity = None
        self.desktop_entry = None
        self.owner = None
        self.present = True
        self.first_seen = now
        self.last_seen = now
        self.appearances = 1
        self.disappearances = 0
        self.reset_reading()
        # Counted over every appearance.
        self.metadata_updates = 0
        self.metadata_repeats = 0
        self.id_usable_updates = 0
        self.field_counts = Counter()
        self.keys_seen = set()
        self.types_seen = {}
        self.id_notes = set()
        self.length_notes = set()
        self.unsupported_keys = set()
        self.missing = set()
        self.evidence = Counter()
        self.id_unreliable = 0
        self.seeks_signalled = 0
        self.small_seeks = 0  # Seeked signals that moved the position by under SMALL_SEEK_S
        self.closed_with = None  # the track when the player last disappeared
        self.seeks_found = 0
        self.polls = 0
        self.replies = 0
        self.failures = Counter()
        self.discarded = 0
        self.resyncs = 0
        self.latency_ms = RunningStats()
        self.drift_ms = RunningStats()
        self.max_drift_ms = 0.0
        self.stuck_reports = 0

    def reset_reading(self):
        """Forget what the player said: a fresh appearance starts again."""
        self.status = None
        self.track = None
        self.rate = None
        self.capabilities = {}
        self.clock = PositionClock()
        self.read = False  # the first full reading has arrived
        self.last_metadata = None  # (monotonic, wall)
        self.last_query = None  # monotonic time the last position query was sent
        self.last_reply = None  # monotonic time the last answer was received
        self.last_reported = None  # seconds
        self.last_drift = None  # seconds; estimate minus reported
        self.disturbed = None  # monotonic time of the last event that moved the clock
        self.poll_anchor = False  # the clock's anchor is a position answer, not an event
        self.expect_jump = True  # the next answer may legitimately differ (new track)
        self.pending = None  # monotonic time of the position query in flight
        self.same_reports = 0
        # The last track change, for details that arrive in pieces: when (monotonic), its
        # evidence, the track ID before and after it (None when not usable), and whether it
        # was counted as an unreliable ID.
        self.change = None

    def moved(self, now, expect_jump=False):
        """An event moved the clock: the next answer is not steady progress."""
        self.disturbed = now
        self.poll_anchor = False
        self.same_reports = 0
        self.expect_jump = self.expect_jump or expect_jump

    @property
    def name(self):
        return self.identity or self.key.rsplit(".", 1)[-1]

    def status_text(self):
        if not self.present:
            return "Disconnected"
        return self.status or UNAVAILABLE


class MediaMonitor:
    """Every player a backend reports, the event log and the GMV source selection.

    ``backend`` is optional (tests drive the monitor directly); when given, it is asked for
    a position as soon as an event makes the estimate uncertain. ``clock`` is a monotonic
    clock in seconds and ``wall`` the time of day, both replaceable by tests."""

    def __init__(self, backend=None, clock=time.monotonic, wall=time.time, log_size=LOG_SIZE):
        self.backend = backend
        self.clock, self.wall = clock, wall
        self.started = clock()
        self.started_wall = wall()
        self.players = {}
        self.events = deque(maxlen=log_size)
        self.total_events = 0
        self.counts = Counter()
        self.evidence = Counter()
        self.selected = None
        self.viewing = None
        self.selections = []
        self.errors = deque(maxlen=200)
        self.listeners = []
        self.version = 0
        self.ambiguous = False
        self.backend_problem = ""

    # -- the log -------------------------------------------------------------------------------

    def now(self, now=None):
        return self.clock() if now is None else now

    def log(self, kind, player=None, before=None, after=None, evidence=None, note="", now=None):
        now = self.now(now)
        wall = self.started_wall + (now - self.started)
        stamp = datetime.fromtimestamp(wall).strftime("%H:%M:%S.%f")[:-3]
        self.total_events += 1
        event = Event(
            self.total_events,
            now - self.started,
            stamp,
            kind,
            player,
            before,
            after,
            evidence,
            note,
        )
        self.events.append(event)
        self.counts[kind] += 1
        if evidence:
            self.evidence[evidence] += 1
        self.version += 1
        for listener in list(self.listeners):
            listener(event)
        return event

    def touch(self):
        self.version += 1

    # -- what a backend reports ------------------------------------------------------------------

    def appeared(self, key, owner=None, now=None):
        now = self.now(now)
        player = self.players.get(key)
        if player is None:
            player = self.players[key] = Player(key, now)
            player.owner = owner
            self.log("discovered", key, after=key, note=self.owner_note(key, owner), now=now)
        elif not player.present:
            player.present, player.last_seen, player.owner = True, now, owner
            player.appearances += 1
            player.reset_reading()
            note = "GMV's selected source is back" if key == self.selected else ""
            self.log("reconnected", key, before="Disconnected", after=key, note=note, now=now)
        else:
            player.owner = owner
            self.touch()
        return player

    def owner_note(self, key, owner):
        if not owner:
            return ""
        same = [k for k, p in self.players.items() if k != key and p.present and p.owner == owner]
        return f"same connection as {', '.join(same)}" if same else ""

    def vanished(self, key, now=None):
        now = self.now(now)
        player = self.players.get(key)
        if player is None or not player.present:
            return
        before = player.status_text()
        player.present, player.last_seen = False, now
        if player.track is not None and not player.track.empty:
            player.closed_with = player.track
        player.disappearances += 1
        player.clock.set_running(False, now)
        player.pending = None
        note = (
            "GMV's selected source; it stays selected and is followed again if it returns "
            "under the same name"
            if key == self.selected
            else ""
        )
        self.log("disconnected", key, before=before, after="Disconnected", note=note, now=now)
        self.check_ambiguity(now)

    def identity(self, key, identity=None, desktop_entry=None, now=None):
        player = self.players.get(key)
        if player is None:
            return
        player.identity = identity or player.identity
        player.desktop_entry = desktop_entry or player.desktop_entry
        self.touch()

    def properties(self, key, values, origin="signal", now=None):
        """Properties a player reported. ``values`` may hold ``status`` (str), ``track``
        (``Track``), ``rate`` (float), ``position`` (seconds), ``capabilities`` (dict of
        bool) and ``missing`` (names of properties a full reading did not include).
        ``origin`` is ``"signal"`` for a change notification and ``"query"`` for a full
        reading."""
        now = self.now(now)
        player = self.players.get(key)
        if player is None or not player.present:
            return
        first = not player.read and origin == "query"
        if first:
            self.first_reading(player, values, now)
            return
        if "missing" in values:
            player.missing.update(values["missing"])
        if "capabilities" in values:
            capabilities = {**player.capabilities, **values["capabilities"]}
            if player.capabilities and capabilities != player.capabilities:
                changed = sorted(
                    k for k in capabilities if capabilities[k] != player.capabilities.get(k)
                )
                self.log(
                    "capabilities",
                    key,
                    before=", ".join(f"{k} {player.capabilities.get(k)}" for k in changed),
                    after=", ".join(f"{k} {capabilities[k]}" for k in changed),
                    now=now,
                )
            player.capabilities = capabilities
        if "rate" in values and values["rate"] is not None and values["rate"] != player.rate:
            if player.rate is not None:
                self.log(
                    "rate", key, before=f"{player.rate:g}", after=f"{values['rate']:g}", now=now
                )
            player.rate = values["rate"]
            player.clock.set_rate(values["rate"], now)
            player.moved(now)
        if "track" in values:
            self.track(player, values["track"], values.get("position"), now)
        if "status" in values and values["status"] != player.status:
            self.status(player, values["status"], now)
        if "position" in values and values["position"] is not None and "track" not in values:
            player.clock.set(values["position"], now)
            player.last_reported = values["position"]
            player.moved(now)
        self.touch()

    def first_reading(self, player, values, now):
        player.read = True
        player.status = values.get("status")
        player.rate = values.get("rate")
        player.capabilities = dict(values.get("capabilities") or {})
        player.missing.update(values.get("missing") or ())
        clock = player.clock
        clock.set_rate(player.rate if player.rate is not None else 1.0, now)
        clock.set_running(player.status == "Playing", now)
        track = values.get("track")
        if track is not None:
            self.count_metadata(player, track, now)
            player.track = track
            clock.set_length(track.length)
        if values.get("position") is not None:
            clock.set(values["position"], now)
            player.last_reported = values["position"]
        player.moved(now, expect_jump=True)
        parts = [player.status or "status unavailable"]
        parts.append(track.describe() if track is not None else "metadata unavailable")
        missing = sorted(values.get("missing") or ())
        self.log(
            "first_read",
            player.key,
            after=" · ".join(parts),
            note=f"not provided: {', '.join(missing)}" if missing else "",
            now=now,
        )
        self.check_ambiguity(now)
        self.request_position(player)

    def count_metadata(self, player, track, now):
        player.metadata_updates += 1
        player.last_metadata = (now, self.started_wall + (now - self.started))
        player.keys_seen.update(track.keys)
        player.types_seen.update(dict(track.types))
        player.unsupported_keys.update(track.unsupported)
        if track.track_id_note:
            player.id_notes.add(track.track_id_note)
        if track.length_note:
            player.length_notes.add(track.length_note)
        if track.track_id_usable:
            player.id_usable_updates += 1
        for name, present in (
            ("title", track.title),
            ("artist", track.artists),
            ("album", track.album),
            ("track ID", track.track_id_usable),
            ("length", track.length is not None),
        ):
            if present:
                player.field_counts[name] += 1

    def track(self, player, track, position, now):
        change = classify(player.track, track)
        self.count_metadata(player, track, now)
        before = player.track
        player.track = track
        player.clock.set_length(track.length)
        key = player.key
        if change.kind == "unchanged":
            player.metadata_repeats += 1
            self.log("metadata_repeat", key, after=track.describe(), note=change.reason, now=now)
            return
        if change.kind == "initial":
            self.log("metadata", key, after=track.describe(), note=change.reason, now=now)
            return
        described = (before.describe() if before else UNAVAILABLE, track.describe())
        if before is not None and before.empty and self.same_as_before_closing(player, track):
            # A player that reopens says "no track" for a moment and then the track it had:
            # the same track, not a change, and its position is whatever the player says.
            player.closed_with = None
            self.log(
                "metadata",
                key,
                *described,
                note="the track it had before it closed: not a track change",
                now=now,
            )
            player.moved(now, expect_jump=True)
            self.request_position(player)
            return
        if not track.empty:
            player.closed_with = None  # only the first track after reopening is compared
        if change.kind == "updated":
            self.log(
                "metadata",
                key,
                *described,
                note=f"{change.reason} ({', '.join(change.fields)})",
                now=now,
            )
            return
        if change.kind == "cleared":
            player.change = None  # whatever comes next is a track of its own
            self.log("no_track", key, *described, note=change.reason, now=now)
            return
        if self.completes_change(player, change, before, track, described, now):
            return
        # The track changed: the position starts again, and is asked for at once.
        player.evidence[change.evidence] += 1
        if change.id_unreliable:
            player.id_unreliable += 1
        kind = "track_id" if change.evidence == STRONG else "track_change"
        self.log(kind, key, *described, evidence=change.evidence, note=change.reason, now=now)
        player.change = {
            "at": now,
            "evidence": change.evidence,
            "before_id": usable_id(before),
            "after_id": usable_id(track),
            "id_unreliable": change.id_unreliable,
        }
        player.clock.set(position if position is not None else 0.0, now)
        player.moved(now, expect_jump=True)
        self.request_position(player)

    def same_as_before_closing(self, player, track):
        last = player.closed_with
        if last is None or track.empty:
            return False
        if usable_id(last) is not None or usable_id(track) is not None:
            return usable_id(last) == usable_id(track)
        return not ({"title", "artist"} & set(changed_fields(last, track)))

    def completes_change(self, player, change, before, track, described, now):
        """Whether a track change is the rest of the one just logged (see ``SETTLE_S``);
        if so it is logged as such and not counted again."""
        last = player.change
        if last is None or now - last["at"] > SETTLE_S:
            return False
        after_ms = f"{(now - last['at']) * 1000:.0f} ms"
        if change.evidence == MODERATE and usable_id(track) == last["after_id"]:
            self.log(
                "late_details",
                player.key,
                *described,
                note=f"{change.reason} ({', '.join(change.fields)}), {after_ms} after the "
                "track change: the rest of that change, not a new track",
                now=now,
            )
            return True
        if (
            change.evidence == STRONG
            and last["evidence"] == MODERATE
            and last["before_id"] is not None
            and last["before_id"] == last["after_id"] == usable_id(before)
        ):
            # The title changed first and the ID followed: one change, now strong. Its
            # moderate count is taken back, so the change is counted once.
            player.evidence[MODERATE] -= 1
            self.evidence[MODERATE] -= 1
            if last["id_unreliable"]:
                player.id_unreliable -= 1
            player.evidence[STRONG] += 1
            self.log(
                "track_id",
                player.key,
                *described,
                evidence=STRONG,
                note=f"the track ID changed {after_ms} after the title or artist: the same "
                "track change, now with strong evidence (counted once)",
                now=now,
            )
            last.update(evidence=STRONG, after_id=usable_id(track), id_unreliable=False)
            return True
        return False

    def status(self, player, status, now):
        before = player.status
        player.status = status
        if status == "Playing":
            kind = "resumed" if before == "Paused" else "started"
        elif status == "Paused":
            kind = "paused"
        elif status == "Stopped":
            kind = "stopped"
        else:
            kind = "status"
        player.clock.set_running(status == "Playing", now)
        player.moved(now)
        self.log(kind, player.key, before=before or UNAVAILABLE, after=status, now=now)
        self.check_ambiguity(now)
        self.request_position(player)

    def seeked(self, key, position, now=None):
        now = self.now(now)
        player = self.players.get(key)
        if player is None or not player.present:
            return
        before = player.clock.estimate(now)
        player.clock.set(position, now)
        player.last_reported = position
        player.moved(now)
        player.seeks_signalled += 1
        if before is not None and abs(position - before) < SMALL_SEEK_S:
            player.small_seeks += 1  # a correction, not a seek: see SMALL_SEEK_S
            self.touch()
            return
        self.log("seek", key, seconds(before), seconds(position), note="Seeked signal", now=now)
        if before is not None and position < START_S and before - position > JUMP_S:
            player.evidence[WEAK] += 1
            self.log(
                "position_reset",
                key,
                seconds(before),
                seconds(position),
                evidence=WEAK,
                note="Seeked to the start with no metadata change: a replay of the same "
                "track or a seek to its start",
                now=now,
            )

    def query_sent(self, key, now=None):
        player = self.players.get(key)
        if player is not None:
            player.pending = player.last_query = self.now(now)
            player.polls += 1

    def position(self, key, position, sent, received):
        """The answer to a position query sent at ``sent`` and received at ``received``
        (monotonic seconds). The position is taken to be true halfway between."""
        player = self.players.get(key)
        if player is None or not player.present:
            return
        player.pending = None
        player.replies += 1
        player.last_reply = received
        player.latency_ms.add((received - sent) * 1000)
        if player.disturbed is not None and player.disturbed > sent:
            # An event arrived while the question was on its way: the answer may be from
            # before it. It is not used; another question follows.
            player.discarded += 1
            self.touch()
            self.request_position(player)
            return
        middle = (sent + received) / 2
        clock = player.clock
        expected = clock.estimate(middle)
        steady = player.poll_anchor and expected is not None
        expect_jump = player.expect_jump
        previous = player.last_reported
        player.last_reported = position
        player.resyncs += 1
        clock.set(position, middle)
        player.poll_anchor, player.expect_jump = True, False
        if expected is None:
            self.touch()
            return
        drift = expected - position
        player.last_drift = drift
        if steady:
            player.drift_ms.add(abs(drift) * 1000)
            player.max_drift_ms = max(player.max_drift_ms, abs(drift) * 1000)
        if self.check_stuck(player, position, previous, received):
            # The same position again while playing: neither a seek nor a return to the start.
            self.touch()
            return
        if expect_jump:
            # The first answer after a track change or a (re)appearance: the player may have
            # been anywhere. Taken as it is.
            if abs(drift) >= NOTABLE_DRIFT_S:
                self.log(
                    "resync",
                    key,
                    seconds(expected),
                    seconds(position),
                    note=f"first position answer after a new track or reading ({drift * 1000:+.0f} ms)",
                    now=received,
                )
            else:
                self.touch()
            return
        if abs(drift) > JUMP_S:
            player.moved(middle)
            player.poll_anchor = True
            if position < START_S and expected - position > JUMP_S:
                player.evidence[WEAK] += 1
                self.log(
                    "position_reset",
                    key,
                    seconds(expected),
                    seconds(position),
                    evidence=WEAK,
                    note="found by a position query, without a Seeked signal or a metadata "
                    "change: a replay of the same track, or a seek to its start",
                    now=received,
                )
            else:
                player.seeks_found += 1
                self.log(
                    "seek",
                    key,
                    seconds(expected),
                    seconds(position),
                    note="found by a position query; the player sent no Seeked signal",
                    now=received,
                )
        elif abs(drift) >= NOTABLE_DRIFT_S:
            self.log(
                "resync",
                key,
                seconds(expected),
                seconds(position),
                note=f"the estimate was {drift * 1000:+.0f} ms off",
                now=received,
            )
        else:
            self.touch()

    def check_stuck(self, player, position, previous, now):
        """Whether a playing player answered with the position it gave last time; the
        third time in a row is logged, once."""
        if player.status != "Playing" or previous is None or abs(position - previous) > 1e-6:
            player.same_reports = 0
            return False
        player.same_reports += 1
        if player.same_reports == STUCK_POLLS:
            player.stuck_reports += 1
            self.log(
                "position_stuck",
                player.key,
                after=seconds(position),
                note=f"{STUCK_POLLS + 1} answers in a row gave the same position while the "
                "player says Playing: its Position cannot be relied on",
                now=now,
            )
        return True

    def failure(self, key, where, message, now=None):
        now = self.now(now)
        player = self.players.get(key) if key else None
        if player is not None:
            player.failures[where] += 1
            if where == "Position":
                player.pending = None
        self.errors.append(
            {
                "elapsed_s": round(now - self.started, 3),
                "player": key,
                "where": where,
                "message": message,
            }
        )
        self.log("error", key, after=where, note=message, now=now)

    # -- choices -------------------------------------------------------------------------------

    def select(self, key, now=None):
        """Make ``key`` (or None) GMV's media source. Only ever called by a person's choice:
        the monitor never selects or switches by itself."""
        if key == self.selected:
            return
        now = self.now(now)
        before = self.selected
        self.selected = key
        self.selections.append(
            {"elapsed_s": round(now - self.started, 3), "before": before, "after": key}
        )
        self.log("selected", key, before=before or "none", after=key or "none", now=now)
        player = self.players.get(key)
        if player is not None:
            self.request_position(player)

    def view(self, key):
        """The player whose details are on screen; it is asked for its position too."""
        if key != self.viewing:
            self.viewing = key
            player = self.players.get(key)
            if player is not None:
                self.request_position(player)
            self.touch()

    # -- readings ------------------------------------------------------------------------------

    def playing(self):
        return [k for k, p in self.players.items() if p.present and p.status == "Playing"]

    def check_ambiguity(self, now):
        playing = self.playing()
        ambiguous = len(playing) > 1
        if ambiguous and not self.ambiguous:
            note = (
                f"GMV's source stays {self.selected}"
                if self.selected
                else "No source is selected: choose one"
            )
            self.log("ambiguous", None, after=", ".join(playing), note=note, now=now)
        self.ambiguous = ambiguous

    def ambiguity(self):
        """A sentence when several players are playing at once, else ''."""
        playing = self.playing()
        if len(playing) < 2:
            return ""
        names = ", ".join(self.players[k].name for k in playing)
        if self.selected in playing:
            choice = f"GMV follows {self.players[self.selected].name}, as you chose"
        elif self.selected:
            choice = f"GMV's selected source ({self.selected}) is not one of them"
        else:
            choice = "No source is selected"
        return f"Several players are playing at once ({names}). {choice}. Choose the one you are listening to."

    def poll_targets(self):
        """The players whose position is asked for about once a second: the selected
        source and the one on screen."""
        keys = dict.fromkeys(k for k in (self.selected, self.viewing) if k)
        return [k for k in keys if k in self.players and self.players[k].present]

    def request_position(self, player):
        if self.backend is None or not player.present or player.key not in self.poll_targets():
            return
        request = getattr(self.backend, "request_position", None)
        if request is not None:
            request(player.key)

    def estimate(self, key, now=None):
        """(estimated position in seconds or None, stale): stale when a running player has
        not answered a position query for a while."""
        player = self.players.get(key)
        if player is None:
            return None, False
        now = self.now(now)
        value = player.clock.estimate(now)
        last = player.last_reply or player.clock.anchor
        stale = bool(
            player.present and player.clock.running and last is not None and now - last > STALE_S
        )
        return value, stale

    def statistics(self):
        """Polling and resynchronization figures over all players."""
        players = list(self.players.values())
        drift = RunningStats()
        latency = RunningStats()
        for player in players:
            for value in player.drift_ms.values:
                drift.add(value)
            for value in player.latency_ms.values:
                latency.add(value)
        return {
            "position_queries": sum(p.polls for p in players),
            "answers": sum(p.replies for p in players),
            "failures": sum(sum(p.failures.values()) for p in players),
            "answers_overtaken_by_an_event": sum(p.discarded for p in players),
            "resynchronizations": sum(p.resyncs for p in players),
            "steady_drift_ms": drift.report(),
            "max_steady_drift_ms": max((p.max_drift_ms for p in players), default=0.0),
            "answer_latency_ms": latency.report(),
            "seeks_signalled": sum(p.seeks_signalled for p in players),
            "small_seeks_not_logged": sum(p.small_seeks for p in players),
            "seeks_found_by_query": sum(p.seeks_found for p in players),
            "position_not_advancing": sum(p.stuck_reports for p in players),
        }

    def evidence_counts(self):
        return {level: self.evidence.get(level, 0) for level in (STRONG, MODERATE, WEAK)}
