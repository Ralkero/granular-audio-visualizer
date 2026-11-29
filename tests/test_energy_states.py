"""The five energy states: classification, speed, stability, and what they do to the shared
response and to each renderer. Generated frames only, offscreen."""

import os
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from test_character import sound
from test_character_renderers import play as play_view

from gmv.visualizer import energy as energy_module
from gmv.visualizer.character import PROFILES, CharacterResponse
from gmv.visualizer.colours import ColourConfig
from gmv.visualizer.energy import (
    BLEND_STEPS,
    DWELL_S,
    HYSTERESIS,
    SETTLE_S,
    STATES,
    THRESHOLDS,
    EnergyStates,
    state_of,
)
from gmv.visualizer.intensity import MusicalIntensity
from gmv.visualizer.response import BASELINE

HOP = 0.02
QUIET = dict(level=-42.0, rhythmic_density=0.5, bands=(0.02, 0.05, 0.3, 0.3, 0.2, 0.1, 0.03))
HEAVY = dict(level=-8.0, rhythmic_density=6.0, bands=(0.45, 0.3, 0.1, 0.07, 0.04, 0.03, 0.01))
MIDDLE = dict(level=-22.0, rhythmic_density=3.0)


class Music:
    """The intensity and the energy states fed the same frames, with what they did recorded."""

    def __init__(self, hop=HOP):
        self.musical, self.energy, self.time, self.hop = MusicalIntensity(), EnergyStates(), 0.0, hop
        self.rows = []  # (time, energy, state, weights)

    def play(self, seconds, make=None, **changes):
        for _ in range(round(seconds / self.hop)):
            frame = (make or sound)(self.time, **changes)
            self.musical.step(frame)
            self.energy.step(frame, self.musical)
            self.rows.append((self.time, self.energy.energy, self.energy.state, tuple(self.energy.weights)))
            self.time += self.hop
        return self

    def since(self, time):
        return [row for row in self.rows if row[0] >= time - 1e-9]


def shaped(**values):
    response = CharacterResponse()
    response.presence = 1.0
    response.values.update(values)
    return response


def at_state(state, energy=None):
    """Energy states settled in one state."""
    found = EnergyStates()
    found.state, found.presence = state, 1.0
    found.weights = [1.0 if index == state else 0.0 for index in range(len(STATES))]
    found.energy = (0.1, 0.3, 0.5, 0.66, 0.9)[state] if energy is None else energy
    return found


# -- classification ------------------------------------------------------------------------------


def test_there_are_five_states_and_each_energy_belongs_to_one():
    assert STATES == ("calm", "building", "driving", "intense", "explosive")
    assert [state_of(e) for e in (0.0, 0.1, 0.3, 0.5, 0.66, 0.9, 1.0)] == [0, 0, 1, 2, 3, 4, 4]
    assert all(low < high for low, high in zip(THRESHOLDS, THRESHOLDS[1:], strict=False))
    assert [state_of(t) for t in THRESHOLDS] == [1, 2, 3, 4]  # a state begins at its threshold


def test_generated_music_reaches_every_state():
    """A quiet passage, a build, a middling one, a loud one and the heaviest: each settles in
    its own state, so no music spends all its time in one."""
    music = Music().play(8.0, **QUIET).play(3.0, **HEAVY).play(2.0, **QUIET)  # it has heard both ends
    seen = [music.energy.state]
    light = (0.13, 0.12, 0.3, 0.2, 0.15, 0.07, 0.03)
    for changes in (
        dict(level=-35.0, rhythmic_density=1.5, bands=light),
        dict(level=-28.0, rhythmic_density=3.0, bands=light),
        dict(level=-21.0, rhythmic_density=3.0, bands=light),
        HEAVY,
    ):
        music.play(2.0, **changes)
        seen.append(music.energy.state)
    assert seen == [0, 1, 2, 3, 4], (seen, music.energy.energy)


def test_music_that_has_been_evenly_loud_sits_in_the_middle_not_at_the_top():
    """Without contrast there is no telling a loud passage from a loud recording: the level
    counts for a third (as in ``MusicalIntensity``), and the low end and the activity decide."""
    assert Music().play(8.0, **HEAVY).energy.state == 2
    assert Music().play(8.0, **MIDDLE).energy.state in (1, 2)
    assert Music().play(8.0, **QUIET).energy.state == 0


def test_silence_is_calm_and_fades_the_presence_out():
    music = Music().play(6.0, **QUIET).play(3.0, **HEAVY)
    assert music.energy.state == 4 and music.energy.presence > 0.99
    music.play(2.0, level=-90.0, silence=True)
    assert music.energy.state == 0 and music.energy.energy < 0.01 and music.energy.presence < 0.01


# -- speed ---------------------------------------------------------------------------------------


def test_a_sudden_heavy_entry_reaches_the_top_state_within_150_ms_without_settling_between():
    music = Music().play(10.0, **QUIET)
    assert music.energy.state == 0
    start = music.time
    music.play(1.0, **HEAVY)
    after = music.since(start)
    arrived = next(time for time, _energy, state, _weights in after if state == 4) - start
    assert arrived <= 0.15, arrived
    # The states passed on the way last a frame or two: the palette never settles in one.
    for _time, _energy, _state, weights in after:
        assert max(weights[1:4]) < 0.35
    # The palette itself has changed within 0.3 s of the entry.
    assert next(time for time, _e, _s, weights in after if weights[4] > 0.85) - start <= 0.3


def test_a_sudden_drop_begins_within_350_ms_and_is_calm_within_700_ms():
    music = Music().play(8.0, **QUIET).play(6.0, **HEAVY)
    assert music.energy.state == 4
    start = music.time
    music.play(1.5, **QUIET)
    after = music.since(start)
    left = next(time for time, _e, state, _w in after if state < 4) - start
    calm = next(time for time, _e, state, _w in after if state <= 1) - start
    assert left <= 0.35 and calm <= 0.7, (left, calm)


def test_rising_is_faster_than_falling():
    up = Music().play(10.0, **QUIET)
    start = up.time
    up.play(1.0, **HEAVY)
    rise = next(time for time, energy, _s, _w in up.since(start) if energy > 0.74) - start
    down = Music().play(8.0, **QUIET).play(6.0, **HEAVY)
    start = down.time
    down.play(1.5, **QUIET)
    fall = next(time for time, energy, _s, _w in down.since(start) if energy < 0.22) - start
    assert rise < 0.15 < fall
    assert energy_module.ATTACK_S < energy_module.RELEASE_S
    assert energy_module.BLEND_UP_S < energy_module.BLEND_DOWN_S


def test_the_energy_is_far_quicker_than_the_musical_intensity_and_leaves_it_untouched():
    plain = MusicalIntensity()
    music = Music().play(10.0, **QUIET)
    start = music.time
    music.play(0.2, **HEAVY)
    for time, *_ in music.rows:
        plain.step(sound(time, **(QUIET if time < start - 1e-9 else HEAVY)))
    assert music.musical.value == plain.value and music.musical.loud == plain.loud  # only read, never changed
    assert music.energy.energy > 0.74 > music.musical.value + 0.2


# -- stability -----------------------------------------------------------------------------------


def test_an_energy_sitting_on_a_boundary_does_not_flicker():
    states = EnergyStates()
    edge = THRESHOLDS[1]
    changes = []
    for index in range(500):  # ten seconds wavering either side of the threshold
        states.energy = edge + (0.02 if index % 2 == 0 else -0.02)
        states._classify(HOP)
        changes.append(states.state)
    assert set(changes) == {2} and states.changes == 1


def test_a_state_is_left_only_after_the_energy_has_stayed_under_it():
    states = EnergyStates()
    states.energy = THRESHOLDS[2] + 0.05
    states._classify(HOP)
    assert states.state == 3
    states.energy = THRESHOLDS[2] - HYSTERESIS - 0.01
    steps = 0
    while states.state == 3 and steps < 100:
        states._classify(HOP)
        steps += 1
    assert steps * HOP == pytest.approx(SETTLE_S, abs=HOP)  # one state down: the longer wait
    states.energy = THRESHOLDS[2] + 0.05
    states._classify(HOP)
    states.energy, steps = 0.05, 0  # far down: the short one, and straight to where it is
    while states.state == 3 and steps < 100:
        states._classify(HOP)
        steps += 1
    assert steps * HOP == pytest.approx(DWELL_S, abs=HOP) and states.state == 0
    # A break in between starts the wait again.
    states.energy = THRESHOLDS[2] + 0.05
    states._classify(HOP)
    states.energy = THRESHOLDS[2] - HYSTERESIS - 0.01
    states._classify(HOP)
    states.energy = THRESHOLDS[2] + 0.01
    states._classify(HOP)
    assert states.state == 3 and states._under == 0.0


def test_drum_hits_in_steady_music_do_not_make_the_state_jump_about():
    def beat(time, **changes):
        hit = (time % 0.5) < 0.04  # a kick every half second, 9 dB over the rest
        return sound(time, level=-13.0 if hit else -22.0, rhythmic_density=3.0, **changes)

    music = Music().play(6.0, **MIDDLE)
    before = music.energy.changes
    music.play(20.0, make=beat)
    assert music.energy.changes - before <= 4, music.energy.changes - before


# -- the blend -----------------------------------------------------------------------------------


def test_the_blend_always_adds_up_and_comes_in_steps():
    music = Music().play(4.0, **QUIET).play(0.5, **HEAVY).play(0.4, **MIDDLE).play(0.3, **QUIET)
    for _time, _energy, _state, weights in music.rows:
        assert sum(weights) == pytest.approx(1.0, abs=0.02) and min(weights) >= 0.0
    states = EnergyStates()
    states.state, states.weights = 2, [0.31, 0.0, 0.69, 0.0, 0.0]
    assert sum(states.steps) == BLEND_STEPS and states.steps == (2, 0, 6, 0, 0)
    states.weights = [0.2, 0.2, 0.2, 0.2, 0.2]
    assert sum(states.steps) == BLEND_STEPS


def test_the_same_recording_gives_the_same_states_and_frame_spacing_hardly_matters():
    def run(hop):
        return Music(hop).play(5.0, **QUIET).play(2.0, **HEAVY).play(2.0, **MIDDLE)

    one, two = run(HOP), run(HOP)
    assert one.rows == two.rows  # replay: exactly the same
    fine = run(HOP / 2)
    assert fine.energy.state == one.energy.state
    assert fine.energy.energy == pytest.approx(one.energy.energy, abs=0.02)
    assert fine.energy.drift == pytest.approx(one.energy.drift, abs=0.08)


# -- the shared response -------------------------------------------------------------------------


def test_without_the_energy_states_the_response_is_the_character_alone():
    character = shaped(force=0.8)
    assert character.respond(BASELINE, 1.0, 0.9).colours is None  # Phase C, as it was
    assert CharacterResponse().respond(BASELINE, 1.0, 0.9) is BASELINE


def test_the_energy_states_do_not_wait_for_the_character():
    unknown = CharacterResponse()  # nothing heard of the character yet
    found = unknown.respond(BASELINE, 1.0, 0.2, at_state(4), ColourConfig())
    assert unknown.presence == 0.0 and found.character == 0.0
    assert found.state == 4 and found.colours is not None and found.warp > 0.7 and found.shock > 0.6
    assert unknown.respond(BASELINE, 0.0, 0.2, at_state(4), ColourConfig()) is BASELINE  # strength 0: nothing


def test_each_state_is_stronger_in_every_way_than_the_one_below():
    character, config = shaped(), ColourConfig()
    found = [character.respond(BASELINE, 1.0, 0.5, at_state(state), config) for state in range(5)]
    for name in ("motion", "impact", "shine", "flash", "glow", "plasma", "bloom", "warp", "shock",
                 "chroma", "atmosphere", "contrast"):  # fmt: skip
        values = [getattr(response, name) for response in found]
        assert values == sorted(values) and values[0] < values[-1], (name, values)
    assert [response.state for response in found] == [0, 1, 2, 3, 4]
    assert found[0].warp < 0.06 and found[0].chroma == 0.0  # calm: hardly moved, colours together
    assert len({response.colours.rgb("spectrum", "primary") for response in found}) == 5
    for response in found:  # bounded, whatever the state
        assert 0.4 <= response.motion <= 2.0 and response.impact <= 3.0
        assert all(0.0 <= getattr(response, name) <= 1.0 for name in ("warp", "shock", "chroma", "atmosphere"))
    assert set(PROFILES) >= {"warp", "shock", "chroma", "atmosphere", "contrast"}


def test_equal_energy_is_expressed_differently_by_different_character():
    config, energy = ColourConfig(), at_state(3)
    clean = shaped(roughness=0.1, regularity=0.95, force=0.5).respond(BASELINE, 1.0, 0.5, energy, config)
    harsh = shaped(roughness=0.95, regularity=0.15, force=0.9).respond(BASELINE, 1.0, 0.5, energy, config)
    assert clean.state == harsh.state == 3 and clean.energy == harsh.energy  # the same intensity
    assert harsh.chroma > 1.5 * clean.chroma and harsh.turbulence > clean.turbulence
    assert clean.order > 0.9 > 0.2 > harsh.order  # precise against turbulent
    assert harsh.shock > clean.shock and harsh.motion > clean.motion
    bright = shaped(brightness=0.95).respond(BASELINE, 1.0, 0.5, energy, config)
    dark = shaped(brightness=0.05).respond(BASELINE, 1.0, 0.5, energy, config)
    assert bright.shine > dark.shine and bright.colours != dark.colours  # lighter colours for bright sound
    quick = shaped(pace=0.9)
    assert quick.respond(BASELINE, 1.0, 0.5, energy, config).order == pytest.approx(0.5)


def test_strength_scales_the_states_and_the_voice_takes_the_states_colour():
    config, energy = ColourConfig(), at_state(4)
    half = shaped().respond(BASELINE, 0.5, 0.5, energy, config)
    full = shaped().respond(BASELINE, 1.0, 0.5, energy, config)
    double = shaped().respond(BASELINE, 2.0, 0.5, energy, config)
    assert half.warp < full.warp <= double.warp and half.impact < full.impact < double.impact
    assert full.voice == full.colours.rgb("vocals", "primary") and full.tone is None and full.tone_mix == 0.0


# -- the renderers -------------------------------------------------------------------------------


def mean_colour(image):
    small = image.scaled(48, 30)
    total = [0, 0, 0]
    for y in range(small.height()):
        for x in range(small.width()):
            pixel = small.pixelColor(x, y)
            total[0] += pixel.red()
            total[1] += pixel.green()
            total[2] += pixel.blue()
    count = small.width() * small.height()
    return [value / count for value in total]


def hold(window, state):
    """Draw the present moment as it is in ``state``."""
    canvas = window.canvas
    canvas._drawn_response = window.state.character.respond(
        canvas.base_response, 1.0, window.state.musical.value, at_state(state), canvas.colour_config
    )
    return window.grab().toImage()


@pytest.mark.parametrize("mode, theme", (("bars", "classic"), ("radial", "classic"), ("radial", "radiant")))
def test_every_renderer_draws_the_states_differently_and_the_plain_picture_is_untouched(window, mode, theme):
    window.set_mode(mode)
    window.set_radial_theme(theme)
    play_view(window)
    canvas = window.canvas
    canvas.rings.append([0.15, 1.0, False])  # an onset still ringing
    canvas.flash = 0.8
    window.grab()
    plain = window.grab().toImage()
    calm, driving, explosive = (hold(window, state) for state in (0, 2, 4))
    assert len({calm.cacheKey(), driving.cacheKey(), explosive.cacheKey()}) == 3
    assert calm != plain and calm != driving and driving != explosive
    # Colour, not only brightness: calm is blue, explosive carries far more red.
    cool, hot = mean_colour(calm), mean_colour(explosive)
    assert cool[2] > cool[0] and hot[0] > 1.5 * cool[0]
    canvas._drawn_response = canvas.base_response
    assert window.grab().toImage() == plain  # without the states: exactly as it was


def test_the_canvas_takes_the_states_only_while_character_visuals_are_on(window):
    play_view(window, level=-9.0, rhythmic_density=5.0)
    canvas = window.canvas
    assert canvas.response is BASELINE and canvas.response.colours is None  # a bare view: off
    window.set_character(True)
    canvas.advance(0.014, perf_counter())
    assert canvas.response.colours is not None and canvas.response.state == window.state.energy.state
    assert canvas.heat == 0.0 or canvas.response.colours is not None  # the states colour the spectrum
    window.set_character(False)
    canvas.advance(0.014, perf_counter())
    assert canvas.response is BASELINE and canvas.tone_key is None


def test_whole_picture_flashes_are_rare_and_reducible(window):
    from gmv.visualizer.window import STROBE_APART_S

    play_view(window)
    canvas = window.canvas
    window.set_character(True)
    canvas.advance(0.014, perf_counter())
    assert STROBE_APART_S >= 0.3  # never more than about three a second
    lively = canvas.response.flash
    window.set_reduce_flashing(True)
    canvas.advance(0.014, perf_counter())
    assert canvas.response.flash <= min(lively, canvas.base_response.flash)
    assert canvas.response.warp > 0.0  # movement is left alone


def test_the_shaders_are_told_nothing_of_the_states_without_them_and_everything_with_them():
    from gmv.visualizer.themes.radiant_gpu import frame

    rest = frame.field(BASELINE)
    assert all(value in (0.0, 0.5, frame.BLACK) for value in rest.values())
    found = shaped(roughness=0.8).respond(BASELINE, 1.0, 0.5, at_state(4), ColourConfig())
    told = frame.field(found)
    assert told["u_warp"] == found.warp and told["u_chroma"] == found.chroma and told["u_shock"] == found.shock
    assert told["c_atmosphere"] != frame.BLACK and told["c_wave"] != frame.BLACK
    assert told["u_strobe"] == 0.0  # no beat, no light over the picture
    assert set(rest) == set(told)
