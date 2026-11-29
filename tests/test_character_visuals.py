"""Sonic Character, Phase C: the character response and its use by the three renderers.
Generated frames only, offscreen."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from test_character_live import silence, stream
from test_visualizer import frame

from gmv.character.profile import DIMENSION_NAMES
from gmv.visualizer import character as character_module
from gmv.visualizer.character import COVERAGE, CharacterResponse, composite, ramp, toned_palette
from gmv.visualizer.response import BASELINE, EXPRESSIVE
from gmv.visualizer.state import VisualState
from gmv.visualizer.themes.radiant_palette import KEYS, RadiantPalette


def heard(seconds=30.0, **changes):
    response = CharacterResponse()
    for message in stream(seconds, **changes):
        response.consume(message)
    return response


def shaped(**values):
    """A response with full presence and the given dimension values (others neutral)."""
    response = CharacterResponse()
    response.presence = 1.0
    response.values.update(values)
    return response


# -- aggregation and coverage ----------------------------------------------------------------------


def test_the_composite_is_the_equal_weight_average_of_supported_dimensions():
    values = (0.2, 0.4, 0.6, 0.8, None, 0.9, 1.0)
    confidences = (1.0, 0.9, 0.5, 0.3, 0.0, 0.29, 0.1)  # the last two are under the support level
    value, used = composite(values, confidences)
    assert used == 4 and value == pytest.approx((0.2 + 0.4 + 0.6 + 0.8) / 4)


def test_unsupported_dimensions_are_left_out_not_counted_as_zero():
    high = composite((0.9,) * 4 + (None,) * 3, (1.0,) * 4 + (0.0,) * 3)[0]
    assert high == pytest.approx(0.9)  # not 0.9 * 4 / 7


def test_too_little_coverage_gives_no_composite():
    assert composite((0.9, 0.9, 0.9, None, None, None, None), (1.0,) * 3 + (0.0,) * 4) == (None, 3)
    assert COVERAGE == 4


def test_there_is_no_character_response_before_enough_music():
    early = heard(0.5)
    assert early.presence < 0.05 and early.respond(BASELINE, 1.0, 0.9) is BASELINE
    later = heard(30.0)
    assert later.presence > 0.9 and later.composites["medium"] is not None
    assert later.respond(BASELINE, 1.0, 0.9) is not BASELINE


def test_silence_before_any_music_never_gives_a_response():
    response = CharacterResponse()
    for message in silence(10.0, 0.0):
        response.consume(message)
    assert response.presence == 0.0 and response.respond(EXPRESSIVE, 2.0, 1.0) is EXPRESSIVE


# -- time: stable, smooth, by audio time ---------------------------------------------------------------


def test_a_quiet_section_holds_the_character_steady():
    response = heard(30.0)
    before = response.summary()
    for message in silence(8.0, 30.0):
        response.consume(message)
    after = response.summary()
    assert after["tone"] == pytest.approx(before["tone"], abs=0.02)
    assert after["drift"] == before["drift"]  # nothing moves while nothing sounds
    assert after["presence"] > 0.9


def test_transitions_are_smooth_never_a_jump():
    response = heard(30.0)
    steps, tone = [], response.tone
    values = dict(response.values)
    for message in stream(20.0, start=30.0, spectral_centroid_hz=4000.0, spectral_flux=0.3, rhythmic_density=6.0):
        response.consume(message)
        steps.append(abs(response.tone - tone))
        tone = response.tone
    assert max(steps) < 0.01  # per 20 ms frame
    moved = max(abs(response.values[n] - values[n]) for n in DIMENSION_NAMES)
    assert moved > 0.1  # and it did follow the change


def test_the_same_stream_gives_the_same_response_whatever_the_reads():
    messages = stream(20.0) + silence(2.0, 20.0) + stream(8.0, start=22.0, spectral_flux=0.25)
    one, two = CharacterResponse(), CharacterResponse()
    for index, message in enumerate(messages):
        one.consume(message)
        two.consume(message)
        if index % 3 == 0:
            two.respond(EXPRESSIVE, 1.3, 0.7)  # reading changes nothing
    assert one.summary() == two.summary()
    assert one.respond(BASELINE, 1.0, 0.6) == two.respond(BASELINE, 1.0, 0.6)


def test_frame_spacing_does_not_change_where_it_settles():
    fine = heard(30.0, hop=0.01)
    coarse = heard(30.0, hop=0.04)
    assert fine.tone == pytest.approx(coarse.tone, abs=0.03)
    assert fine.presence == pytest.approx(coarse.presence, abs=0.02)


def test_a_new_segment_or_session_recovers_smoothly_to_ordinary_drawing():
    state = VisualState()
    for message in stream(30.0):
        state.consume(message)
    assert state.character.presence == 0.0  # only noted so far: the view's intake stays cheap
    assert state.character.catch_up(None) == 0 and state.character.presence > 0.9
    state.consume(frame(0.0, session="another"))
    assert state.character.presence == 0.0
    assert state.character.respond(BASELINE, 1.0, 0.8) is BASELINE
    response = heard(30.0)
    for index in range(100):  # a new capture segment: no reading yet, so presence eases away
        response.consume(frame(30.0 + index * 0.02, segment=1, loudness_dbfs=-20.0))
    assert 0.2 < response.presence < 0.9


# -- what the response does ----------------------------------------------------------------------------


def test_intense_moments_are_drawn_stronger_and_calm_ones_held_back():
    response = shaped(force=0.9, brightness=0.7, density=0.8, regularity=0.6)
    intense, calm = response.respond(BASELINE, 1.0, 0.95), response.respond(BASELINE, 1.0, 0.1)
    for name in ("motion", "impact", "glow", "shine", "bloom", "flash", "breath"):
        assert getattr(intense, name) > getattr(calm, name), name
        assert getattr(intense, name) > 1.1, name
    assert calm.motion < 1.0 and calm.glow < intense.glow
    assert intense.spectrum_curve < 1.0 < calm.spectrum_curve  # bars lifted in the surge only


@pytest.mark.parametrize("dimension, field", (
    ("force", "motion"), ("force", "impact"), ("brightness", "shine"), ("brightness", "bloom"),
    ("regularity", "breath"), ("roughness", "turbulence"), ("density", "plasma"), ("density", "glow"),
))  # fmt: skip
def test_each_dimension_moves_the_presentation_property_it_stands_for(dimension, field):
    low = shaped(**{dimension: 0.1}).respond(BASELINE, 1.0, 0.9)
    high = shaped(**{dimension: 0.9}).respond(BASELINE, 1.0, 0.9)
    assert getattr(high, field) > getattr(low, field)


def test_dynamics_widens_the_gap_between_calm_and_intense():
    def gap(dynamics):
        response = shaped(force=0.8, dynamics=dynamics)
        return response.respond(BASELINE, 1.0, 0.95).motion - response.respond(BASELINE, 1.0, 0.1).motion

    assert gap(0.9) > gap(0.1)


def test_pace_runs_the_ambient_motion_on_by_audio_time_without_a_jump():
    fast = heard(30.0, rhythmic_density=6.0)
    slow = heard(30.0, rhythmic_density=0.5)
    assert fast.drift > 1.0 and slow.drift < -1.0
    steps, last = [], fast.drift
    for message in stream(4.0, start=30.0, rhythmic_density=6.0):
        fast.consume(message)
        steps.append(fast.drift - last)
        last = fast.drift
    assert 0.0 <= min(steps) and max(steps) < 0.02  # at most 0.6 extra seconds a second


def test_strength_scales_the_response_and_zero_is_the_base_itself():
    response = shaped(force=0.9, roughness=0.8)
    assert response.respond(EXPRESSIVE, 0.0, 0.9) is EXPRESSIVE
    half, full, double = (response.respond(BASELINE, k, 0.9) for k in (0.5, 1.0, 2.0))
    assert 1.0 < half.motion < full.motion < double.motion
    assert half.turbulence < full.turbulence <= double.turbulence <= 1.0
    assert all(0.0 < value <= 2.5 for value in (double.motion, double.impact, double.glow, double.bloom))


def test_the_colour_direction_goes_from_cool_to_hot_in_steps():
    assert ramp(0.0) == "#38bdf8" and ramp(1.0) == "#fb923c" and ramp(2.0) == ramp(1.0)
    calm = shaped()
    calm.tone = 0.1
    hot = shaped()
    hot.tone = 0.9
    a, b = calm.respond(BASELINE, 1.0, 0.5), hot.respond(BASELINE, 1.0, 0.5)
    assert a.tone != b.tone and a.voice != b.voice and a.tone_mix == b.tone_mix == 0.5
    red = lambda colour: int(colour[1:3], 16)  # noqa: E731
    assert red(b.tone) > red(a.tone)
    tones = set()
    for step in range(1000):
        calm.tone = step / 1000
        tones.add(calm.respond(BASELINE, 1.0, 0.45).tone)
    assert len(tones) <= character_module.TONE_STEPS + 1  # a bounded set: pictures can be cached


def test_the_palette_follows_the_colour_direction_and_the_voice_takes_its_own_colour():
    palette = RadiantPalette()
    response = shaped().respond(BASELINE, 1.0, 0.5)
    toned = toned_palette(palette, KEYS, response)
    assert set(toned) == set(KEYS)
    assert toned["plasma_primary"] != palette["plasma_primary"]
    assert toned["vocals"] != palette["vocals"]
    assert toned_palette(palette, KEYS, BASELINE) is palette  # nothing to apply: the palette itself

    def distance(a, b):
        return sum(abs(int(a[i : i + 2], 16) - int(b[i : i + 2], 16)) for i in (1, 3, 5))

    # the ground and the other instruments move far less than the plasma does
    assert distance(toned["background_base"], palette["background_base"]) < 40
    assert distance(toned["guitar"], palette["guitar"]) < distance(toned["plasma_primary"], palette["plasma_primary"]) + 60
