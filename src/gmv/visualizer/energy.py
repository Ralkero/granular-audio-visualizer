"""The five energy states of the music, and how fast the picture follows them.

``EnergyStates`` lives in the visual state beside ``MusicalIntensity`` and is stepped with
the same frames. It does not replace that calculation and does not change it: it reads the
references ``MusicalIntensity`` already keeps (the quiet and loud levels the music has
shown, the share of low end, the onsets per second) and places a *faster* reading of the
level between them. ``MusicalIntensity.value`` takes 0.7 s to rise and 2.5 s to fall, which
suits the slow colouring it was made for; a picture that should change the moment the band
comes in needs a reading that moves within a tenth of a second.

**Energy** (``energy``, 0..1). The same blend ``MusicalIntensity`` uses (65% level, 25%
low-end weight, 10% onset rate), with the level averaged over ``LEVEL_UP_S`` when rising and
``LEVEL_DOWN_S`` when falling instead of 0.4 s, then eased with ``ATTACK_S`` and
``RELEASE_S``. A jump from quiet to full reaches the top state in about 0.1 s; a drop begins
to show within about 0.25 s and has arrived within about 0.6 s. The slow fall of the level is what
keeps the spaces between drum hits from reading as quiet passages.

**States.** Five: Calm, Building, Driving, Intense, Explosive (``STATES``). State *n* begins
where the energy reaches ``THRESHOLDS[n - 1]``. Rising is immediate and goes straight to
the state the energy is in, however many it passes: Calm to Explosive is one step. Falling
needs the energy to have been under the state's threshold by ``HYSTERESIS`` without a
break: for ``DWELL_S`` when it has fallen two states or more (a real drop, which so arrives
within about half a second), for ``SETTLE_S`` when it is only one state down. The longer
wait is what keeps a drum beat from switching the state up and down with every hit, and an
energy sitting on a boundary from flickering.

**Blend** (``weights``). How far the picture is in each state, eased towards the present
state with ``BLEND_UP_S`` and ``BLEND_DOWN_S``: a change of palette is complete in about
0.2 s going up and 0.35 s coming down. ``steps`` gives it in eighths, so that renderers
which keep pictures per colour make at most eight on the way.

**Detected and effective.** ``detected`` is the energy as measured here, always. ``energy``
is what the states and the picture follow: the same number, unless a ``shaper`` is given to
``step`` (a song profile, ``profiles.manager.SongProfiles.shape``), which may return
another target for the moment. The shaper sees only that one number and returns one; the
measurement, the references and everything ``MusicalIntensity`` does are out of its reach.
Without a shaper, or when it returns what it was given, nothing differs from before.

Everything is eased by the audio time between frames and no clock is read: the same
recording gives the same states at any frame rate and in replay.

The thresholds were chosen from how the signal behaves, not measured on a library of
music: music that has been evenly loud sits at about 0.4 (``MusicalIntensity`` places it a
third of the way up its level scale), so the middle state begins there; the top needs the
level at the loudest the music has shown together with low end and activity (most a mix
can reach is about 0.9). They are plain numbers here so they can be changed after listening.
"""

import math

from .intensity import BELOW_QUIET_DB, LOW_BANDS, LOW_SHARE, ONSETS_PER_S, SILENT_DBFS, SPAN_DB, WEIGHTS, number, toward, unit

STATES = ("calm", "building", "driving", "intense", "explosive")
TITLES = ("Calm", "Building", "Driving", "Intense", "Explosive")
THRESHOLDS = (0.22, 0.40, 0.58, 0.74)  # the energy at which states 2..5 begin
HYSTERESIS = 0.035  # how far under its threshold the energy must be to leave a state
DWELL_S = 0.12  # and for how long without a break, when it is two states or more down
SETTLE_S = 0.7  # and when it is one state down
LEVEL_UP_S, LEVEL_DOWN_S = 0.06, 0.16  # averaging of the level, rising and falling
ATTACK_S, RELEASE_S = 0.05, 0.16  # easing of the energy
SILENCE_S = 0.25  # easing to zero in silence
BLEND_UP_S, BLEND_DOWN_S = 0.065, 0.11  # easing of the palette towards the present state
BLEND_STEPS = 8  # the blend is handed to renderers in this many steps
PRESENCE_S = 0.3  # the fade-in when music starts
SPEED = (-0.2, 0.0, 0.3, 0.7, 1.2)  # extra seconds of ambient motion per second, by state


def state_of(energy):
    """The state (0..4) an energy belongs to, without hysteresis."""
    return sum(energy >= threshold for threshold in THRESHOLDS)


class EnergyStates:
    """Feed it every feature frame in order, after ``MusicalIntensity`` has taken it."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.energy = 0.0  # what the states and the picture follow, 0..1 (effective)
        self.detected = 0.0  # the fast reading as measured, 0..1
        self.raw = 0.0  # before easing
        self.level = None  # the fast level, dB
        self.state = 0
        self.weights = [1.0, 0.0, 0.0, 0.0, 0.0]
        self.presence = 0.0  # 0..1: music is playing (eased)
        self.time = None
        self.changed = None  # audio time of the last change of state
        self.changes = 0
        self._under = 0.0  # seconds the energy has been under the present state's exit
        self._far = 0.0  # seconds it has been two states or more under
        self._blend_s = BLEND_UP_S  # the easing of the blend: by the direction of the last change
        self.drift = 0.0  # extra seconds the ambient motion has run, by audio time

    def step(self, frame, musical, shaper=None):
        """Take one ``FeatureFrame``. ``musical`` is the ``MusicalIntensity`` that has just
        taken the same frame. ``shaper``, when given, is called with the detected energy
        and returns the energy to follow (see the module's text)."""
        time = number(frame.timestamp)
        elapsed = 0.02 if self.time is None else time - self.time
        if not 0.0 < elapsed < 1.0:
            if elapsed < 0.0 or elapsed > 10.0:
                self.reset()
            elapsed = 0.02
        self.time = time
        level = number(frame.loudness_dbfs, -120.0)
        silent = bool(frame.silence) or level < SILENT_DBFS or musical.loud is None
        if silent:
            self.raw = 0.0
            self.level = None
            self.detected = toward(self.detected, 0.0, elapsed, SILENCE_S)
            self.energy = self.detected
            self.presence = toward(self.presence, 0.0, elapsed, PRESENCE_S)
        else:
            fast = self.level
            fast = self.level = (
                level if fast is None else toward(fast, level, elapsed, LEVEL_UP_S if level > fast else LEVEL_DOWN_S)
            )
            # The scale ``MusicalIntensity`` uses, from the references it keeps.
            floor = musical.quiet - BELOW_QUIET_DB
            top = max(musical.loud, floor + SPAN_DB[0])
            floor = max(floor, top - SPAN_DB[1])
            bands = frame.band_energy or ()
            total = sum(bands)
            weight = unit(sum(bands[:LOW_BANDS]) / total, *LOW_SHARE) if total > 0 else 0.0
            self.raw = (
                WEIGHTS[0] * unit(fast, floor, top)
                + WEIGHTS[1] * weight
                + WEIGHTS[2] * unit(number(frame.rhythmic_density), *ONSETS_PER_S)
            )
            rising = self.raw > self.detected
            self.detected = toward(self.detected, self.raw, elapsed, ATTACK_S if rising else RELEASE_S)
            self.energy = self.detected
            if shaper is not None:
                shaped = shaper(self.detected)
                if shaped is not self.detected:
                    self.energy = min(1.0, max(0.0, float(shaped)))
            self.presence = toward(self.presence, 1.0, elapsed, PRESENCE_S)
        self._classify(elapsed)
        for index in range(len(STATES)):  # one easing for all five, so they always add up
            target = 1.0 if index == self.state else 0.0
            self.weights[index] = toward(self.weights[index], target, elapsed, self._blend_s)
        # Ambient motion runs slower in calm states and faster in intense ones; integrated
        # here, by audio time, so its speed can change without the picture jumping.
        self.drift += self.presence * elapsed * sum(w * s for w, s in zip(self.weights, SPEED, strict=True))
        return self.energy

    def _classify(self, elapsed):
        found = state_of(self.energy)
        if found > self.state:  # rising: at once, and straight to where the energy is
            self._change(found)
            return
        if found == self.state:
            self._under = self._far = 0.0
            return
        # Falling: the state the energy would have with every threshold lowered.
        kept = sum(self.energy >= threshold - HYSTERESIS for threshold in THRESHOLDS)
        if kept >= self.state:
            self._under = self._far = 0.0
            return
        self._under += elapsed
        self._far = self._far + elapsed if kept <= self.state - 2 else 0.0
        if self._far >= DWELL_S or self._under >= SETTLE_S:
            self._change(kept)

    def _change(self, state):
        self._blend_s = BLEND_UP_S if state > self.state else BLEND_DOWN_S
        self.state = state
        self.changed = self.time
        self.changes += 1
        self._under = self._far = 0.0

    @property
    def steps(self):
        """The blend in ``BLEND_STEPS`` steps that add up to all of them."""
        steps = [int(weight * BLEND_STEPS + 0.5) for weight in self.weights]
        total = sum(steps)
        if total != BLEND_STEPS:  # the present state takes up what rounding left
            steps[self.state] = max(0, steps[self.state] + BLEND_STEPS - total)
            if sum(steps) != BLEND_STEPS:
                steps = [BLEND_STEPS if index == self.state else 0 for index in range(len(STATES))]
        return tuple(steps)

    def summary(self):
        return {"energy": self.energy, "detected": self.detected, "state": STATES[self.state], "weights": list(self.weights),
                "changes": self.changes, "presence": self.presence}  # fmt: skip


def settle_time(tau, share=0.95):
    """Seconds an exponential with time constant ``tau`` takes to cover ``share`` of a step."""
    return -tau * math.log(1.0 - share)
