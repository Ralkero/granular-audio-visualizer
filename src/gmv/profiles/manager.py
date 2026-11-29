"""From media-session events to playback occurrences, and the effective energy.

``SongProfiles`` listens to the one ``media.monitor.MediaMonitor`` GMV has and follows the
session a person selected as GMV's media source, never another. It keeps every occurrence
of this run of GMV in memory (nothing is written), and it is the single place the visual
state asks: "the energy I detected is this; what should the picture follow?" (``shape``).

**When an occurrence begins.** The monitor has already classified what players say; its
verdicts are used as they are:

* a track change with strong evidence (the track ID changed) or moderate evidence (the
  title or artist changed without a reliable ID) ends the occurrence and begins another;
* weak evidence (the position returned to the start with nothing else changing) is *not*
  taken for a new playback: the occurrence is marked ``possible_replay`` and the person
  decides (``new_occurrence``);
* the first reading of a player that was already playing begins the first occurrence, at
  the position the song is at (``start_offset``): what came before was not heard and is
  left empty;
* metadata completed, sent again or arriving in pieces, a seek, a pause, and a player that
  closes and returns with the track it had, all stay in the same occurrence.

**Positions.** A reading of the energy is filed under the position in the track the
selected player is at, estimated by the monitor's clock for the moment the audio frame
arrived. After a track change, nothing is filed until the player has answered a position
question for the new track (the monitor's ``expect_jump``): on real playback the estimate
ran half a second ahead for a second after a song ended by itself, and energy filed then
would sit at the wrong place. That first stretch is left unobserved instead.

**What it changes.** Only the number the energy states follow. Analysis, events, models
and the character of the music never see a profile.
"""

import time
from time import perf_counter

from ..media.model import changed_fields
from .model import Occurrence, blend

# A track change this soon after the last one, before anything was heard of it, is the same
# change still arriving (the monitor counts such a pair once too): the occurrence is renamed,
# not doubled.
SAME_CHANGE_S = 1.0
TRACK_CHANGES = ("track_id", "track_change")


def same_track(first, second):
    """Whether two ``Track`` values name the same song: by track ID when either has a
    usable one, else by title and artists."""
    if first is None or second is None or first.empty or second.empty:
        return False
    first_id = first.track_id if first.track_id_usable else None
    second_id = second.track_id if second.track_id_usable else None
    if first_id is not None or second_id is not None:
        return first_id == second_id
    return not ({"title", "artist"} & set(changed_fields(first, second)))


class SongProfiles:
    def __init__(self, monitor, wall=time.time, frame_offset=None):
        self.monitor = monitor
        self.wall = wall
        # Audio frames carry ``perf_counter`` times; the monitor has a clock of its own.
        self.frame_offset = frame_offset or (lambda: monitor.clock() - perf_counter())
        self.occurrences = []  # every one of this run, oldest first
        self.current = None  # the one being played (or interrupted), else None
        self.version = 0  # counts changes to the list and to which is current
        self.enabled = True  # False: profiles are kept and edited but the picture ignores them
        # The last values, for the editor: (position, detected, custom, weight, effective).
        self.last = None
        self._next = 1
        self._began = None  # monitor time the current occurrence began
        monitor.listeners.append(self.event)
        self.sync("it was playing when the song profiles started")

    def close(self):
        if self.event in self.monitor.listeners:
            self.monitor.listeners.remove(self.event)

    # -- occurrences ----------------------------------------------------------------------------

    @property
    def source(self):
        """The selected media session's record, or None."""
        return self.monitor.players.get(self.monitor.selected) if self.monitor.selected else None

    def begin(self, track, player, reason, manual=False):
        self.finish()
        found = Occurrence(
            self._next, track, player.key, player.name, self.wall(), reason=reason, manual=manual
        )
        self._next += 1
        self.occurrences.append(found)
        self.current = found
        self._began = self.monitor.now()
        self.last = None
        self.version += 1
        return found

    def finish(self):
        """The current occurrence is over. It stays in the list with everything it has."""
        if self.current is not None:
            self.current.complete = True
            self.current.interrupted = False
            self.current = None
            self.last = None
            self.version += 1

    def sync(self, reason):
        """Begin an occurrence for what the selected session is playing, if it is playing a
        track and no occurrence of it is current."""
        player = self.source
        if player is None or not player.present or player.track is None or player.track.empty:
            return None
        if self.current is not None and self.current.player == player.key:
            if same_track(self.current.track, player.track):
                return self.current
        return self.begin(player.track, player, reason)

    def new_occurrence(self):
        """The person says a new playback began (a replay the player did not announce, or a
        player whose metadata cannot tell songs apart). The old one is kept."""
        player = self.source
        if player is None or player.track is None:
            return None
        return self.begin(player.track, player, "started by hand", manual=True)

    def event(self, event):
        """One entry of the monitor's log."""
        monitor, kind = self.monitor, event.kind
        if kind == "selected":
            self.finish()
            self.sync("it was playing when the source was selected")
            return
        if event.player is None or event.player != monitor.selected:
            return
        player, current = monitor.players.get(event.player), self.current
        if player is None:
            return
        if kind in TRACK_CHANGES:
            young = (
                current is not None
                and current.timeline.count == 0
                and self._began is not None
                and monitor.now() - self._began <= SAME_CHANGE_S
            )
            if young and not current.manual:
                self._describe(current, player.track)
            else:
                self.begin(player.track, player, event.note or "the track changed")
        elif kind == "no_track":
            self.finish()
        elif kind in ("first_read", "metadata", "late_details"):
            track = player.track
            if track is None or track.empty:
                return
            if current is None or current.player != player.key:
                self.begin(track, player, "it was playing when GMV first read the player")
            elif same_track(current.track, track) or kind == "late_details":
                self._describe(current, track)
                if current.interrupted:
                    current.interrupted = False
                    self.version += 1
            elif current.timeline.count == 0 and current.track.title is None:
                self._describe(current, track)  # the metadata came after the playback began
            else:
                self.begin(track, player, "the player returned with another track")
        elif kind == "position_reset":
            if current is not None and not current.possible_replay:
                current.possible_replay = True
                self.version += 1
        elif kind == "disconnected":
            if current is not None:
                current.interrupted = True
                current.timeline.pause()
                self.version += 1
        elif kind in ("paused", "stopped", "seek"):
            if current is not None:
                current.timeline.pause()

    def _describe(self, occurrence, track):
        if track is not occurrence.track:
            occurrence.track = track
            occurrence.profile.set_duration(track.length)
            self.version += 1

    # -- the energy -----------------------------------------------------------------------------

    def position(self, now=None):
        """The selected session's position in its track for the current occurrence, in
        seconds, or None when it is not known well enough to file anything under."""
        player, current = self.source, self.current
        if current is None or player is None or player.key != current.player:
            return None
        if not player.present or player.expect_jump:
            return None
        return player.clock.estimate(self.monitor.now(now))

    def shape(self, detected, arrival=None, replayed=False):
        """Called for every audio frame by the visual state: file the detected energy under
        the track position and return the effective energy. Returns ``detected`` itself
        whenever no profile applies."""
        current = self.current
        if current is None or replayed:
            return detected
        player = self.source
        if player is None or player.status != "Playing":
            return detected
        now = None if arrival is None else arrival + self.frame_offset()
        position = self.position(now)
        if position is None:
            return detected
        if current.start_offset is None:
            current.start_offset = position
            self.version += 1
        current.position = position
        current.timeline.add(position, detected)
        profile = current.profile
        custom, weight = profile.target(position)
        effective = blend(detected, custom, weight, profile.influence) if self.enabled else detected
        self.last = (position, detected, custom, weight, effective)
        return effective
