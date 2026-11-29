"""Sonic Character, Phase C: one character response for every renderer.

``CharacterResponse`` lives in the visual state beside ``MusicalIntensity``. It feeds the
frames and onset events the state takes in to an unchanged Phase A ``SonicCharacter`` and
turns its seven dimensions into **one** description of how the picture should answer the
music. It adds no visual element of its own: renderers receive a ``Response``
(``visualizer.response``) whose existing gains have been scaled and which carries one colour
direction, one distortion amount and one drift of the ambient motion.

* **Coverage.** A dimension counts in a window only with a value and a confidence of at least
  ``SUPPORT`` (the monitor's threshold). A window has a composite, the equal-weight average of
  its supported dimensions, only when at least ``COVERAGE`` of the seven are supported. A
  dimension that is not supported is left out, never taken as zero. Without a composite in
  the medium or the long window there is no character response at all.
* **Windows.** The colour direction (``tone``) is mostly the long window (the stable
  personality), adjusted by the medium one (the arrangement) and a little by the short one.
  The dimension values that scale the gains are mostly medium, then short, then long.
* **Time.** Everything is eased by the audio time between frames: ``presence`` (whether there
  is a character response, 0..1) over two seconds, the dimension values over a second and a
  half, the tone over four. So it fades in, follows and fades out smoothly, the same for the
  same recording at any frame rate and in replay. No clock is read.
* **The moment.** The character says what kind of sound this is; ``MusicalIntensity`` says how
  intense this moment is. ``respond`` combines them: gains rise in intense moments in
  proportion to the character (a forceful recording hits harder, a bright one shines more),
  and are held back in calm ones, more so for dynamic music. Calm music stays restrained.
* **The composite is a visual influence**, not a measurement of vocal intensity or of emotion,
  and it never makes a voice appear: the vocal layer is still switched by the activity model
  alone and only takes its look from here.

``respond`` returns the base response itself, unchanged, when there is nothing to apply
(disabled, strength 0, or no presence): the picture is then exactly what it was before.

**Cost.** Taking in a message only notes it (``note``: an append to a bounded queue), so the
view's intake of the stream is as fast as it was. The tracker's work is done by ``catch_up``,
which the canvas calls once per drawn frame with a small time budget: in order, nothing
skipped, so what it arrives at depends on the stream alone. After a stall or in a fast replay
it lags a little and catches up; if more than ``PENDING`` messages ever wait, the oldest are
left out, as after a capture gap.
"""

import colorsys
import math
from collections import deque
from dataclasses import replace
from time import perf_counter

from ..character.live import LOW_CONFIDENCE
from ..character.profile import DIMENSION_NAMES
from ..character.tracker import SonicCharacter
from ..models import FeatureFrame

SAMPLE_S = 0.25  # audio seconds between readings of the profile
PENDING = 8192  # most messages noted and not yet taken in
BUDGET_S = 0.002  # most time one drawn frame spends catching up
SUPPORT = LOW_CONFIDENCE  # confidence a dimension needs to count
COVERAGE = 4  # supported dimensions a window needs for a composite
WINDOWS = ("short", "medium", "long")
VALUE_WEIGHTS = {"short": 0.3, "medium": 0.5, "long": 0.2}
TONE_WEIGHTS = {"short": 0.1, "medium": 0.3, "long": 0.6}
PRESENCE_S, VALUE_S, TONE_S = 2.0, 1.5, 4.0  # easing times, audio seconds
STEP_MOST_S = 0.25  # a longer step between frames is a hole, not time to ease over
TONE_STEPS, MIX_STEPS = 48, 16  # the colour is given in steps, so pictures can be cached
CALM, SPAN = 0.45, 0.45  # musical intensity under CALM is calm; CALM + SPAN is a full surge
# The colour direction: calm, sparse, dark sound to the left; forceful, dense, rough to the right.
RAMP = (
    (0.00, (56, 189, 248)),
    (0.30, (129, 140, 248)),
    (0.55, (192, 132, 252)),
    (0.75, (244, 63, 94)),
    (1.00, (251, 146, 60)),
)


def ramp(tone):
    """The colour of a tone 0..1, as ``#rrggbb``."""
    tone = min(1.0, max(0.0, tone))
    for (a, low), (b, high) in zip(RAMP, RAMP[1:], strict=False):
        if tone <= b:
            share = (tone - a) / (b - a)
            return "#" + "".join(f"{round(x + (y - x) * share):02x}" for x, y in zip(low, high, strict=True))
    return "#" + "".join(f"{c:02x}" for c in RAMP[-1][1])


def lighter(colour, share):
    """``colour`` mixed towards white."""
    channels = [int(colour[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(c + (255 - c) * share):02x}" for c in channels)


def blend(a, b, share):
    """``a`` taken towards ``b`` by ``share``, round the colour wheel: the hue turns the short
    way and the saturation and brightness move in step, so a colour half-way between blue and
    red is a saturated violet, not the grey-pink a straight mix would give. A colour without
    a hue of its own (grey, near black) takes the other's."""
    one = colorsys.rgb_to_hsv(*(int(a[i : i + 2], 16) / 255.0 for i in (1, 3, 5)))
    two = colorsys.rgb_to_hsv(*(int(b[i : i + 2], 16) / 255.0 for i in (1, 3, 5)))
    share = min(1.0, max(0.0, share))
    if one[1] < 0.08:
        hue = two[0]
    elif two[1] < 0.08:
        hue = one[0]
    else:
        turn = (two[0] - one[0] + 0.5) % 1.0 - 0.5
        hue = (one[0] + turn * share) % 1.0
    mixed = colorsys.hsv_to_rgb(hue, one[1] + (two[1] - one[1]) * share, one[2] + (two[2] - one[2]) * share)
    return "#" + "".join(f"{round(c * 255):02x}" for c in mixed)


# What each energy state does to the picture, Calm .. Explosive. The first group are gains on
# what is already drawn (1 leaves it as it is); the second are amounts 0..1 of what the whole
# picture does. The picture is at a state's values when the blend has arrived there; the
# character then bends them (force the impacts, roughness the colour separation, and so on).
PROFILES = {
    "motion": (0.85, 1.0, 1.2, 1.45, 1.75),
    "impact": (0.8, 1.0, 1.25, 1.6, 2.0),
    "shine": (0.85, 1.0, 1.08, 1.16, 1.25),
    "flash": (0.7, 0.9, 1.1, 1.3, 1.45),
    "breath": (0.85, 1.0, 1.2, 1.4, 1.6),
    "glow": (0.8, 1.0, 1.2, 1.35, 1.5),
    "plasma": (0.85, 1.0, 1.08, 1.14, 1.2),
    "bloom": (0.9, 1.0, 1.1, 1.25, 1.4),
    "warp": (0.04, 0.16, 0.34, 0.62, 1.0),
    "shock": (0.08, 0.28, 0.55, 0.8, 1.0),
    "chroma": (0.0, 0.05, 0.2, 0.5, 0.85),
    "atmosphere": (0.4, 0.5, 0.6, 0.72, 0.85),
    "contrast": (0.0, 0.15, 0.35, 0.6, 0.85),
}

# Which colour of the energy state each Radiant palette role takes, and how far. The ground,
# the smoke's shadow and the instruments other than the voice keep their own colours.
STATE_ROLES = {
    "atmosphere_primary": ("lighting", "secondary", 1.0),
    "atmosphere_secondary": ("lighting", "primary", 1.0),
    "core_center": ("core", "glow", 0.85),
    "core_halo": ("core", "primary", 1.0),
    "core_rays": ("core", "glow", 0.8),
    "spectrum_body": ("spectrum", "primary", 1.0),
    "spectrum_highlights": ("spectrum", "highlight", 1.0),
    "primary_ring": ("spectrum", "secondary", 0.85),
    "secondary_ring": ("core", "primary", 0.8),
    "segmented_ring": ("spectrum", "secondary", 0.8),
    "energy_accents": ("particles", "highlight", 1.0),
    "particle_accents": ("particles", "primary", 1.0),
    "plasma_primary": ("core", "primary", 1.0),
    "plasma_secondary": ("core", "secondary", 1.0),
    "plasma_highlights": ("core", "glow", 1.0),
    "filament_core": ("particles", "primary", 0.8),
    "filament_glow": ("particles", "highlight", 0.9),
    "smoke_primary": ("lighting", "primary", 0.7),
    "smoke_highlight": ("lighting", "secondary", 0.7),
    "vocals": ("vocals", "primary", 1.0),
}


def straight(a, b, share):
    """``a`` mixed straight towards ``b``."""
    one = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    two = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * share):02x}" for x, y in zip(one, two, strict=True))


def state_palette(palette, roles, colours):
    """A theme palette's colours (role -> ``#rrggbb``) with the energy state's colours
    (``colours.Resolved``) in the roles that take them."""
    found = {}
    for role in roles:
        colour, take = palette[role], STATE_ROLES.get(role)
        found[role] = colour if take is None else straight(colour, colours.rgb(take[0], take[1]), take[2])
    return found


VOICE = "#f472b6"  # the vocal layer's own colour, which the character turns, never replaces


def composite(values, confidences):
    """(equal-weight average of the supported dimensions, how many were supported); the
    average is None without ``COVERAGE`` of them."""
    used = [v for v, c in zip(values, confidences, strict=True) if v is not None and c >= SUPPORT]
    return (sum(used) / len(used) if len(used) >= COVERAGE else None), len(used)


def _ease(now, target, dt, seconds):
    return now + (target - now) * (1.0 - math.exp(-dt / seconds))


class CharacterResponse:
    def __init__(self):
        self.tracker = SonicCharacter()
        self._pending = deque(maxlen=PENDING)
        self.reset()

    def reset(self):
        self.tracker.reset()
        self._pending.clear()
        self.presence = 0.0  # 0..1: how far a character response is available
        self.values = dict.fromkeys(DIMENSION_NAMES, 0.5)  # eased; 0.5 is neutral
        self.tone = 0.5  # eased colour direction 0..1
        self.drift = 0.0  # extra seconds the ambient motion has run (pace), audio time
        self.composites = dict.fromkeys(WINDOWS)  # the last reading's composites
        self.coverage = dict.fromkeys(WINDOWS, 0)
        self._targets = dict(self.values)
        self._tone_target, self._available = 0.5, False
        self._time = self._sampled = None
        self._toned = False  # whether the tone has been set from a reading yet

    # -- the stream ---------------------------------------------------------------------------

    def note(self, message):
        """Remember a message for ``catch_up``. Costs an append."""
        self._pending.append(message)

    def catch_up(self, budget_s=BUDGET_S):
        """Take in the noted messages, oldest first, for at most ``budget_s`` (None: all of
        them). Returns how many are still waiting."""
        pending = self._pending
        if not pending:
            return 0
        deadline = None if budget_s is None else perf_counter() + budget_s
        count = 0
        while pending:
            self.consume(pending.popleft())
            count += 1
            if deadline is not None and count % 8 == 0 and perf_counter() > deadline:
                break
        return len(pending)

    def consume(self, message):
        """Take a message in now. Only feature frames move time."""
        generation = self.tracker.generation
        if not self.tracker.consume(message) or not isinstance(message, FeatureFrame):
            return
        time = self.tracker.time
        if self.tracker.generation != generation or self._time is None or time < self._time:
            self._time = self._sampled = None  # afresh: the next reading decides
            if self.tracker.generation != generation:
                self._available = False
        dt = 0.0 if self._time is None else min(STEP_MOST_S, time - self._time)
        self._time = time
        if self._sampled is None or time >= self._sampled + SAMPLE_S:
            self._sampled = time
            self._read()
        self._step(dt)

    def _read(self):
        readings = {}
        for window in WINDOWS:
            profile = self.tracker.profile(window)
            values, confidences = profile.values(), profile.confidences()
            self.composites[window], self.coverage[window] = composite(values, confidences)
            readings[window] = (values, confidences)
        self._available = self.composites["medium"] is not None or self.composites["long"] is not None
        for index, name in enumerate(DIMENSION_NAMES):
            total = weight = 0.0
            for window, share in VALUE_WEIGHTS.items():
                values, confidences = readings[window]
                if values[index] is not None and confidences[index] >= SUPPORT:
                    total += share * values[index]
                    weight += share
            self._targets[name] = total / weight if weight else 0.5
        total = weight = 0.0
        for window, share in TONE_WEIGHTS.items():
            if self.composites[window] is not None:
                total += share * self.composites[window]
                weight += share
        if weight:
            self._tone_target = total / weight
            if not self._toned:  # the first colour is where the music is, not a sweep to it
                self.tone, self._toned = self._tone_target, True

    def _step(self, dt):
        if dt <= 0.0:
            return
        self.presence = _ease(self.presence, 1.0 if self._available else 0.0, dt, PRESENCE_S)
        for name in DIMENSION_NAMES:
            self.values[name] = _ease(self.values[name], self._targets[name], dt, VALUE_S)
        self.tone = _ease(self.tone, self._tone_target, dt, TONE_S)
        if self.tracker.active:  # pace runs the ambient motion faster or slower, by audio time
            self.drift += self.presence * 1.2 * (self.values["pace"] - 0.5) * dt

    # -- what renderers get ---------------------------------------------------------------------

    def respond(self, base, strength=1.0, musical=0.0, energy=None, colours=None):
        """``base`` with the character applied: the same ``Response`` type every renderer
        already reads. ``strength`` 0..2 is the user's setting; ``musical`` is the moment's
        ``MusicalIntensity`` value.

        ``energy`` (``energy.EnergyStates``) and ``colours`` (``colours.ColourConfig``) add the
        energy states: how intense the picture is comes from the energy, at once and without
        waiting for the character; how that intensity is expressed comes from the character,
        as far as it is known (``presence``), and is neutral until then."""
        found = self._character(base, strength, musical)
        if energy is None:
            return found
        s = min(2.0, max(0.0, strength)) * energy.presence
        if s < 1e-3:
            return found
        known = self.presence
        force, bright, steady, rough, dense, lively = (
            0.5 + known * (self.values[name] - 0.5)
            for name in ("force", "brightness", "regularity", "roughness", "density", "dynamics")
        )
        weights = energy.weights
        spread = 0.8 + 0.4 * lively  # dynamic music: the states further apart

        def level(name):
            return sum(w * v for w, v in zip(weights, PROFILES[name], strict=True))

        def gain(value, name, character=1.0, most=3.0):
            change = (level(name) - 1.0) * spread
            return min(most, value * max(0.4, 1.0 + s * change) * (1.0 + min(1.0, s) * (character - 1.0)))

        def amount(name, character=1.0):
            return min(1.0, min(1.5, s) * level(name) * character)

        e = energy.energy
        resolved = voice = None
        if colours is not None:
            resolved = colours.resolve(energy.steps, max(-2, min(2, round(4.0 * known * (bright - 0.5)))))
            voice = resolved.rgb("vocals", "primary")
        return replace(
            found,
            motion=gain(found.motion, "motion", 0.85 + 0.3 * force, 2.0),
            impact=gain(found.impact, "impact", 0.8 + 0.4 * force),
            shine=gain(found.shine, "shine", 0.9 + 0.2 * bright, 2.0),
            spectrum_curve=found.spectrum_curve * max(0.7, 1.0 - 0.16 * min(1.0, s) * e),
            flash=gain(found.flash, "flash", 0.85 + 0.3 * bright, 2.0),
            breath=gain(found.breath, "breath", 0.8 + 0.4 * steady),
            glow=gain(found.glow, "glow", 0.9 + 0.2 * dense),
            plasma=gain(found.plasma, "plasma", 0.85 + 0.3 * dense),
            bloom=gain(found.bloom, "bloom", 0.9 + 0.2 * bright),
            drift=found.drift + min(1.0, s) * energy.drift,
            tone=found.tone if resolved is None else None,
            tone_mix=found.tone_mix if resolved is None else 0.0,
            voice=found.voice if voice is None else voice,
            energy=e * energy.presence,
            state=energy.state,
            warp=amount("warp", 0.8 + 0.4 * lively),
            order=steady,
            shock=amount("shock", 0.7 + 0.6 * force),
            chroma=amount("chroma", 0.4 + 1.2 * rough),
            atmosphere=amount("atmosphere", 0.85 + 0.3 * bright),
            contrast=amount("contrast", 0.7 + 0.6 * lively),
            colours=resolved,
        )

    def _character(self, base, strength, musical):
        """The character alone (Phase C): ``base`` itself when there is nothing to apply."""
        k = min(2.0, max(0.0, strength)) * self.presence
        if k < 1e-3:
            return base
        v = self.values
        contrast = 1.0 + k * (v["dynamics"] - 0.5)  # dynamic music: a wider gap between calm and intense
        surge = min(1.0, max(0.0, (musical - CALM) / SPAN)) * contrast
        calm = min(1.0, max(0.0, (CALM - musical) / CALM)) * contrast
        force, bright, rough = v["force"], v["brightness"], v["roughness"]
        steady, dense = v["regularity"], v["density"]
        push = k * (1.6 * force * surge - 0.35 * calm)

        def gain(value, change):
            return value * min(2.5, max(0.45, 1.0 + change))

        tone = round(min(1.0, max(0.0, self.tone + 0.08 * k * (surge - calm))) * TONE_STEPS) / TONE_STEPS
        colour = ramp(tone)
        return replace(
            base,
            motion=gain(base.motion, 0.6 * push),
            impact=gain(base.impact, 0.7 * push + 0.3 * k * (steady - 0.5)),
            shine=gain(base.shine, k * (0.5 * (bright - 0.5) + 0.35 * bright * surge - 0.15 * calm)),
            spectrum_curve=base.spectrum_curve * min(1.15, max(0.6, 1.0 - 0.3 * k * force * surge + 0.1 * k * calm)),
            flash=gain(base.flash, k * (0.8 * bright * surge + 0.4 * (rough - 0.5))),
            breath=gain(base.breath, k * (0.9 * steady * surge + 0.4 * (steady - 0.5))),
            heat=gain(base.heat, 0.5 * k * (force - 0.5)),
            glow=gain(base.glow, k * (0.6 * (dense - 0.5) + 0.8 * force * surge - 0.3 * calm)),
            plasma=gain(base.plasma, k * (0.5 * (dense - 0.5) + 0.35 * dense * surge - 0.2 * calm)),
            bloom=gain(base.bloom, k * (0.5 * (bright - 0.5) + 0.4 * bright * surge)),
            turbulence=min(1.0, k * rough * (0.2 + 0.8 * max(musical, surge))),
            drift=self.drift * min(1.0, strength),
            tone=colour,
            tone_mix=round(min(0.8, 0.5 * k) * MIX_STEPS) / MIX_STEPS,
            voice=lighter(blend(VOICE, colour, 0.4), 0.2),
            character=k,
        )

    def summary(self):
        """Numbers for diagnostics and tests."""
        return {
            "presence": self.presence,
            "tone": self.tone,
            "drift": self.drift,
            "composites": dict(self.composites),
            "coverage": dict(self.coverage),
            "values": dict(self.values),
        }


# How far each kind of Radiant palette role follows the character's colour direction: the
# ground hardly, the atmosphere and plasma mostly, the other instruments a little (they keep
# their identity), the voice entirely (it takes the character's own vocal colour).
ROLE_SHARE = {"background_base": 0.15, "atmosphere_primary": 1.2, "atmosphere_secondary": 1.0,
              "guitar": 0.2, "bass": 0.2, "drums": 0.2, "core_center": 0.4, "spectrum_highlights": 0.6,
              "plasma_primary": 1.5, "plasma_secondary": 1.5, "filament_glow": 1.3}  # fmt: skip


def toned_palette(palette, roles, response):
    """A theme palette's colours (role -> ``#rrggbb``) taken towards the response's colour
    direction; the palette itself when the response carries none."""
    if not response.tone or response.tone_mix <= 0.0:
        return palette
    found = {}
    for role in roles:
        colour = palette[role]
        if role == "vocals" and response.voice:
            found[role] = blend(colour, response.voice, min(1.0, 0.3 + response.tone_mix))
        else:
            found[role] = blend(colour, response.tone, min(1.0, response.tone_mix * ROLE_SHARE.get(role, 1.0)))
    return found
