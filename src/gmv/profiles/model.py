"""The data of a song profile: timeline, sections, blending. No Qt, no D-Bus, no clock.

Four values are kept apart everywhere:

* ``detected``: the broad energy GMV measured (``visualizer.energy.EnergyStates.detected``);
* ``custom``: the target of the section the playback position is in;
* ``influence``: how far the profile is followed, 0..1, one setting per profile;
* ``effective``: what the picture follows. ``detected`` outside sections and at influence 0,
  the section's target at influence 1 inside a section, a straight blend in between.

Everything is a function of the position in the track, in seconds: the same position gives
the same result at any frame rate.

The structures are plain and versioned (``as_dict`` / ``from_dict``, ``VERSION``) so that a
later phase can store and exchange them without redesigning them. This phase keeps them in
memory only.
"""

import math
from array import array
from bisect import bisect_right
from dataclasses import dataclass, field, replace

VERSION = 1
RATE = 4  # timeline samples per second of track
MIN_LENGTH_S = 0.5  # the shortest section
TOUCH_S = 0.05  # sections whose edges are this close are adjacent
MERGE_GAP_S = 0.25  # merging closes a gap up to this
TRANSITIONS = ("immediate", "linear", "smooth")
DEFAULT_TRANSITION = "smooth"
DEFAULT_TRANSITION_S = 1.5
DEFAULT_INTENSITY = 0.5


def unit(value):
    return min(1.0, max(0.0, float(value)))


def shaped(fraction, transition):
    """How far a transition has come, 0..1, for a fraction 0..1 of its length."""
    fraction = unit(fraction)
    if transition == "smooth":
        return fraction * fraction * (3.0 - 2.0 * fraction)
    return fraction


def blend(detected, custom, weight, influence):
    """The effective energy. ``weight`` is how far inside a section the position is (its
    transition); ``influence`` is the profile's setting."""
    if custom is None:
        return detected
    return detected + (custom - detected) * unit(weight) * unit(influence)


@dataclass(frozen=True)
class Section:
    """A stretch of a track with a target intensity. ``intensity`` None means automatic:
    the stretch is kept (its place and label) but changes nothing."""

    id: int
    start: float
    end: float
    intensity: float | None = DEFAULT_INTENSITY
    label: str = ""
    transition: str = DEFAULT_TRANSITION
    transition_s: float = DEFAULT_TRANSITION_S

    @property
    def length(self):
        return self.end - self.start

    @property
    def ramp(self):
        """Seconds a transition takes at each end: never more than half the section."""
        if self.transition == "immediate":
            return 0.0
        return max(0.0, min(self.transition_s, self.length / 2.0))

    def as_dict(self):
        return {
            "id": self.id,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "intensity": None if self.intensity is None else round(self.intensity, 4),
            "label": self.label,
            "transition": self.transition,
            "transition_s": self.transition_s,
        }


class Profile:
    """The sections of one occurrence, in order and never overlapping, and the influence."""

    def __init__(self, duration=None):
        self.sections = []
        self.influence = 1.0
        self.duration = duration  # seconds, or None when the track's length is unknown
        self.next_id = 1
        self.version = 0  # counts changes, for whoever draws it

    # -- reading --------------------------------------------------------------------------------

    def get(self, section_id):
        return next((s for s in self.sections if s.id == section_id), None)

    def index(self, section_id):
        return next((i for i, s in enumerate(self.sections) if s.id == section_id), None)

    def at(self, position):
        """The section the position is in, or None."""
        index = bisect_right([s.start for s in self.sections], position) - 1
        if index >= 0 and position < self.sections[index].end:
            return self.sections[index]
        return None

    def neighbours(self, section_id):
        index = self.index(section_id)
        before = self.sections[index - 1] if index else None
        after = self.sections[index + 1] if index + 1 < len(self.sections) else None
        return before, after

    def limits(self, section_id):
        """How far the section may reach: the end of the one before, the start of the one
        after (or the track's length; infinity when that is unknown)."""
        before, after = self.neighbours(section_id)
        top = after.start if after else (self.duration if self.duration else math.inf)
        return (before.end if before else 0.0), top

    def target(self, position):
        """(custom, weight) at a position: the target the picture is drawn towards and how
        far (0..1). (None, 0.0) outside sections and in automatic ones."""
        section = self.at(position)
        if section is None or section.intensity is None:
            return None, 0.0
        custom, weight, ramp = section.intensity, 1.0, section.ramp
        if ramp <= 0.0:
            return custom, 1.0
        before, after = self.neighbours(section.id)
        for edge, other, distance in (
            (section.start, before, position - section.start),
            (section.end, after, section.end - position),
        ):
            if distance >= ramp:
                continue
            came = shaped(distance / ramp, section.transition)
            touching = (
                other is not None
                and other.intensity is not None
                and abs((other.end if other is before else other.start) - edge) <= TOUCH_S
            )
            if touching:  # straight from one section's level to the next: meet halfway
                middle = (section.intensity + other.intensity) / 2.0
                custom += (middle - section.intensity) * (1.0 - came)
            else:
                weight = min(weight, came)
        return custom, weight

    def effective(self, position, detected):
        custom, weight = self.target(position)
        return blend(detected, custom, weight, self.influence)

    # -- changing -------------------------------------------------------------------------------

    def _changed(self):
        self.sections.sort(key=lambda s: s.start)
        self.version += 1

    def _clip(self, start, end):
        top = self.duration if self.duration else math.inf
        return max(0.0, start), min(top, end)

    def add(self, start, end, **fields):
        """A new section between two positions, cut to the room there is: it never overlaps
        another and never leaves the track. None when the room is too small."""
        start, end = self._clip(*sorted((float(start), float(end))))
        for other in self.sections:
            if other.start <= start < other.end:  # begun inside another: begin at its end
                start = other.end
        for other in self.sections:
            if start < other.start < end:  # runs into another: stop there
                end = other.start
        if end - start < MIN_LENGTH_S:
            return None
        section = self._valid(Section(self.next_id, start, end), fields)
        self.next_id += 1
        self.sections.append(section)
        self._changed()
        return section

    def _valid(self, section, fields):
        fields = dict(fields)
        if set(fields) - {"intensity", "transition", "transition_s", "label"}:
            raise ValueError("only intensity, transition, transition_s and label are set here")
        if fields.get("intensity") is not None:
            fields["intensity"] = unit(fields["intensity"])
        if "transition" in fields and fields["transition"] not in TRANSITIONS:
            raise ValueError(f"unknown transition {fields['transition']!r}")
        if "transition_s" in fields:
            fields["transition_s"] = max(0.0, float(fields["transition_s"]))
        if "label" in fields:
            fields["label"] = str(fields["label"]).strip()[:80]
        return replace(section, **fields)

    def _put(self, section):
        self.sections[self.index(section.id)] = section
        self._changed()
        return section

    def set(self, section_id, **fields):
        """Intensity (0..1, or None for automatic), label, transition."""
        section = self.get(section_id)
        return None if section is None else self._put(self._valid(section, fields))

    def move(self, section_id, start):
        """Slide the section to begin at ``start``, as far as its neighbours and the track
        allow; its length stays."""
        section = self.get(section_id)
        if section is None:
            return None
        low, high = self.limits(section_id)
        start = max(low, min(float(start), high - section.length))
        return self._put(replace(section, start=start, end=start + section.length))

    def resize(self, section_id, start=None, end=None):
        """Move the beginning, the end or both; each stops at a neighbour, at the track's
        ends and where the section would become too short."""
        section = self.get(section_id)
        if section is None:
            return None
        low, high = self.limits(section_id)
        new_start, new_end = section.start, section.end
        if start is not None:
            new_start = max(low, min(float(start), new_end - MIN_LENGTH_S))
        if end is not None:
            new_end = min(high, max(float(end), new_start + MIN_LENGTH_S))
        return self._put(replace(section, start=new_start, end=new_end))

    def remove(self, section_id):
        index = self.index(section_id)
        if index is None:
            return False
        del self.sections[index]
        self._changed()
        return True

    def split(self, section_id, position):
        """Two sections where there was one, both as the first was. None when a part would
        be too short."""
        section = self.get(section_id)
        if section is None or not (
            section.start + MIN_LENGTH_S <= position <= section.end - MIN_LENGTH_S
        ):
            return None
        first = replace(section, end=float(position))
        second = replace(section, id=self.next_id, start=float(position))
        self.next_id += 1
        self.sections[self.index(section_id)] = first
        self.sections.append(second)
        self._changed()
        return first, second

    def merge(self, section_id):
        """The section and the one after it become one, as the first was. Only for sections
        that are adjacent (a gap up to ``MERGE_GAP_S`` is closed)."""
        section = self.get(section_id)
        if section is None:
            return None
        after = self.neighbours(section_id)[1]
        if after is None or after.start - section.end > MERGE_GAP_S:
            return None
        del self.sections[self.index(after.id)]
        return self._put(replace(section, end=after.end))

    def set_influence(self, value):
        self.influence = unit(value)
        self.version += 1

    def set_duration(self, duration):
        """The track's length became known (or changed): sections are cut to it."""
        self.duration = duration if duration and duration > 0 else None
        if self.duration is None:
            return
        kept = []
        for section in self.sections:
            if section.start >= self.duration - MIN_LENGTH_S:
                continue
            kept.append(replace(section, end=min(section.end, self.duration)))
        if kept != self.sections:
            self.sections = kept
            self._changed()

    # -- keeping --------------------------------------------------------------------------------

    def as_dict(self):
        return {
            "version": VERSION,
            "influence": round(self.influence, 4),
            "duration_s": self.duration,
            "sections": [section.as_dict() for section in self.sections],
        }

    def restore(self, saved):
        """Take the place of what is here (undo, redo, and later a stored profile)."""
        if saved.get("version") != VERSION:
            raise ValueError(f"profile version {saved.get('version')!r} is not understood")
        self.influence = unit(saved.get("influence", 1.0))
        self.sections = [
            Section(
                int(s["id"]),
                float(s["start"]),
                float(s["end"]),
                None if s.get("intensity") is None else unit(s["intensity"]),
                str(s.get("label", "")),
                s.get("transition", DEFAULT_TRANSITION),
                float(s.get("transition_s", DEFAULT_TRANSITION_S)),
            )
            for s in saved.get("sections", ())
        ]
        self.next_id = max([s.id for s in self.sections], default=0) + 1
        self.next_id = max(self.next_id, int(saved.get("next_id", 0)))
        self._changed()

    @classmethod
    def from_dict(cls, saved):
        profile = cls(saved.get("duration_s"))
        profile.restore(saved)
        return profile


class History:
    """Undo and redo for one profile: whole copies, which are small."""

    def __init__(self, profile, depth=100):
        self.profile, self.depth = profile, depth
        self.done, self.undone = [], []

    def _copy(self):
        return {**self.profile.as_dict(), "next_id": self.profile.next_id}

    def mark(self):
        """Call before a change a person makes."""
        self.done.append(self._copy())
        del self.done[: -self.depth]
        self.undone.clear()

    def undo(self):
        if not self.done:
            return False
        self.undone.append(self._copy())
        self.profile.restore(self.done.pop())
        return True

    def redo(self):
        if not self.undone:
            return False
        self.done.append(self._copy())
        self.profile.restore(self.undone.pop())
        return True


class Timeline:
    """The detected energy of one occurrence, ``RATE`` values per second of track, by
    position in the track. A stretch that was not heard holds no value (NaN): never zero,
    never a guess. Hearing a stretch again replaces what was there."""

    def __init__(self, rate=RATE):
        self.rate = rate
        self.values = array("f")
        self.count = 0  # stretches that hold a value
        self.version = 0
        self._index = None  # the stretch being filled
        self._sum = 0.0
        self._n = 0

    def add(self, position, value):
        """One reading at a position (seconds). Readings in the same quarter second are
        averaged."""
        if position is None or position < 0.0 or math.isnan(value):
            return
        index = int(position * self.rate)
        if index != self._index:
            self._index, self._sum, self._n = index, 0.0, 0
            if index >= len(self.values):
                self.values.extend([math.nan] * (index + 1 - len(self.values)))
            if math.isnan(self.values[index]):
                self.count += 1
        self._sum += value
        self._n += 1
        self.values[index] = self._sum / self._n
        self.version += 1

    def pause(self):
        """The position jumped or stopped (a seek, a pause): the next reading starts its
        quarter second anew."""
        self._index = None

    def at(self, position):
        index = int(position * self.rate)
        if 0 <= index < len(self.values) and not math.isnan(self.values[index]):
            return self.values[index]
        return None

    @property
    def end(self):
        """Seconds of track up to the last stretch that holds a value."""
        return len(self.values) / self.rate

    @property
    def observed_s(self):
        return self.count / self.rate

    def ranges(self):
        """The stretches that were heard, as (start, end) seconds."""
        found, start = [], None
        for index, value in enumerate(self.values):
            if math.isnan(value):
                if start is not None:
                    found.append((start / self.rate, index / self.rate))
                    start = None
            elif start is None:
                start = index
        if start is not None:
            found.append((start / self.rate, len(self.values) / self.rate))
        return found

    def as_dict(self):
        return {
            "rate": self.rate,
            "values": [None if math.isnan(v) else round(v, 4) for v in self.values],
        }


@dataclass
class Occurrence:
    """One continuous playback of a song. Playing the same song again is another
    occurrence: identity (``track``) and playback are separate things."""

    id: int
    track: object  # ``media.model.Track``
    player: str  # the media session's key
    player_name: str
    started_wall: float
    reason: str = ""  # why it began, in words
    start_offset: float | None = None  # position in the track when GMV first heard it
    position: float | None = None  # the last position heard
    complete: bool = False
    interrupted: bool = False  # the player closed; it may return to this playback
    possible_replay: bool = False  # the position returned to the start without a change
    manual: bool = False  # begun by the person, not by the player's report
    timeline: Timeline = field(default_factory=Timeline)
    profile: Profile = field(default_factory=Profile)
    history: History = None

    def __post_init__(self):
        self.profile.set_duration(self.track.length)
        self.history = History(self.profile)

    @property
    def partial(self):
        """GMV came in after the song had begun."""
        return self.start_offset is not None and self.start_offset > 2.0

    def as_dict(self):
        track = self.track
        return {
            "version": VERSION,
            "id": self.id,
            "track": {
                "id": track.track_id if track.track_id_usable else None,
                "title": track.title,
                "artists": list(track.artists),
                "album": track.album,
                "length_s": track.length,
            },
            "player": self.player_name,
            "start_offset_s": self.start_offset,
            "complete": self.complete,
            "manual": self.manual,
            "timeline": self.timeline.as_dict(),
            "profile": self.profile.as_dict(),
        }
