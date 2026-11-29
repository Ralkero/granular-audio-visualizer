"""The platform-neutral parts of the media-session diagnostic.

* ``Track``: what one player says it is playing. Every field may be missing.
* ``PositionClock``: where playback is between position queries, from the last reported
  position, the playback rate and a monotonic clock.
* ``classify``: how strongly a change of metadata says that the track changed.

Nothing here knows D-Bus, MPRIS or Qt. A backend (``gmv.media.mpris`` on Linux; a Windows
GSMTC backend later) turns what its system reports into these values. Times are seconds:
positions from the start of the track, clock readings from a monotonic clock.
"""

from dataclasses import dataclass

UNAVAILABLE = "unavailable"
STRONG, MODERATE, WEAK = "strong", "moderate", "weak"
EVIDENCE = (STRONG, MODERATE, WEAK)
# A length is compared to one second: players round lengths differently between updates.
LENGTH_TOLERANCE_S = 1.0


@dataclass(frozen=True)
class Track:
    """What a player says it is playing.

    ``track_id`` is the player's own identifier exactly as given; ``track_id_usable`` says
    whether it can identify a track (present, and not the "no track" marker). ``keys`` are
    the metadata keys the player sent, ``types`` their value types and ``unsupported`` the
    keys whose values could not be read."""

    title: str | None = None
    artists: tuple[str, ...] = ()
    album: str | None = None
    track_id: str | None = None
    track_id_usable: bool = False
    track_id_note: str = ""
    length: float | None = None
    length_note: str = ""
    url: str | None = None
    keys: tuple[str, ...] = ()
    types: tuple[tuple[str, str], ...] = ()
    unsupported: tuple[str, ...] = ()

    @property
    def empty(self):
        """No current track: nothing that names one."""
        return not (self.track_id_usable or self.title or self.artists or self.album)

    def label(self):
        """``title — artists`` in words, or "unavailable"."""
        title = self.title or UNAVAILABLE
        return f"{title} — {', '.join(self.artists)}" if self.artists else title

    def describe(self):
        """The label with the track ID, for the event log."""
        if self.empty:
            return "no current track"
        return f"{self.label()} [ID {self.track_id if self.track_id_usable else UNAVAILABLE}]"


def normal(text):
    return " ".join(str(text).casefold().split()) if text else ""


def changed_fields(before, after):
    """The fields of two ``Track`` values that differ, by name."""
    fields = []
    if normal(before.title) != normal(after.title):
        fields.append("title")
    if [normal(a) for a in before.artists] != [normal(a) for a in after.artists]:
        fields.append("artist")
    if normal(before.album) != normal(after.album):
        fields.append("album")
    if (before.track_id if before.track_id_usable else None) != (
        after.track_id if after.track_id_usable else None
    ):
        fields.append("track ID")
    if (before.length is None) != (after.length is None) or (
        before.length is not None and abs(before.length - after.length) > LENGTH_TOLERANCE_S
    ):
        fields.append("length")
    if (before.url or None) != (after.url or None):
        fields.append("URL")
    return tuple(fields)


@dataclass(frozen=True)
class Change:
    """What a metadata update means.

    ``kind`` is one of:

    * ``initial``: the first metadata seen from this player (not a change);
    * ``unchanged``: the same metadata sent again;
    * ``updated``: other fields of the same track changed (late or corrected metadata);
    * ``cleared``: the player says it has no current track;
    * ``track``: the track changed, with ``evidence`` ``strong`` or ``moderate``.

    ``id_unreliable`` marks a track ID that stayed the same while the title or artist
    changed: the player's IDs cannot be trusted to tell tracks apart."""

    kind: str
    evidence: str | None
    reason: str
    fields: tuple[str, ...] = ()
    id_unreliable: bool = False


def classify(before, after):
    """How strongly going from ``before`` to ``after`` (``Track`` values; ``before`` None
    for the first metadata of a player) says the track changed.

    * **strong**: the track ID changed (or one appeared where there was no track);
    * **moderate**: the title or artist changed while no usable track ID tells the tracks
      apart, or while the ID stayed the same;
    * **weak** is never given here: it belongs to signs without a metadata change (a
      position that returns to the start), which the monitor finds.

    Normal progress never reaches this function: only metadata does."""
    if before is None:
        return Change("initial", None, "the first metadata seen from this player")
    fields = changed_fields(before, after)
    if not fields:
        return Change("unchanged", None, "the same metadata was sent again")
    if after.empty and not before.empty:
        return Change("cleared", None, "the player reports no current track", fields)
    if before.empty:
        if after.track_id_usable:
            return Change("track", STRONG, "a track ID appeared where there was no track", fields)
        return Change(
            "track", MODERATE, "a title or artist appeared where there was no track", fields
        )
    substantial = bool(
        (before.title and after.title and "title" in fields)
        or (before.artists and after.artists and "artist" in fields)
    )
    if before.track_id_usable and after.track_id_usable:
        if before.track_id != after.track_id:
            return Change("track", STRONG, "the track ID changed", fields)
        if substantial:
            return Change(
                "track",
                MODERATE,
                "the title or artist changed but the track ID did not",
                fields,
                id_unreliable=True,
            )
        return Change("updated", None, "same track ID; other fields changed", fields)
    if substantial:
        return Change("track", MODERATE, "the title or artist changed; no usable track ID", fields)
    if after.track_id_usable:
        return Change(
            "updated", None, "the track ID arrived after the rest of the metadata", fields
        )
    if before.track_id_usable:
        return Change(
            "updated", None, "the track ID disappeared; title and artist unchanged", fields
        )
    return Change("updated", None, "a minor change without a usable track ID", fields)


class PositionClock:
    """Where playback is between position queries.

    It holds an anchor: a position and the monotonic time it was true. While running, the
    estimate moves on from the anchor at ``rate``; while paused or stopped it stays. Every
    reported position, seek, pause, resume, rate change and track change moves the anchor,
    so the estimate's error never grows for longer than one query interval: it is bounded
    by the rate's error over that interval (plus the player's own reporting jitter), not
    by the length of the session. The estimate stays between 0 and the track's length when
    the length is known."""

    def __init__(self):
        self.position = None  # seconds at the anchor; None: never known
        self.anchor = None  # monotonic seconds when ``position`` was true
        self.rate = 1.0
        self.running = False
        self.length = None

    def estimate(self, now):
        if self.position is None:
            return None
        value = self.position
        if self.running:
            value += (now - self.anchor) * self.rate
        value = max(0.0, value)
        return min(value, self.length) if self.length else value

    def set(self, position, now):
        self.position, self.anchor = max(0.0, float(position)), now

    def set_running(self, running, now):
        if running != self.running and self.position is not None:
            self.position, self.anchor = self.estimate(now), now
        self.running = running

    def set_rate(self, rate, now):
        if self.position is not None:
            self.position, self.anchor = self.estimate(now), now
        self.rate = float(rate)

    def set_length(self, length):
        self.length = length if length and length > 0 else None
