"""Sonic Character, Phase C: the three renderers and the controls. Offscreen, generated
frames only."""

import os
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from test_character import sound
from test_instrument_layers_phase2 import ALL, activity
from test_presentation import lit

from gmv.visualizer.response import BASELINE, EXPRESSIVE
from gmv.visualizer.themes.radiant_gpu import scene as composition


def play(view, seconds=30.0, present=ALL, level=-14.0, **changes):
    """A band for ``seconds``: feature frames the character can read, the activity model's
    judgement, and each present instrument's activity, the last of it only just arrived."""
    base = perf_counter() - seconds - 0.05
    judged = ("drums", "bass", "vocals")
    scores = tuple((name, 0.9 if name in present else 0.05) for name in judged)
    active = tuple(name for name in judged if name in present)
    for index in range(round(seconds / 0.02)):
        time = index * 0.02
        view.state.consume(
            sound(time, level=level, scores=scores, active=active, method="activity_test", **changes),
            arrival=base + time + 0.05,
        )
        for name in present:
            hit = 0.8 if index % 25 == 0 else 0.0
            view.state.consume(activity(time, name, level=0.7, attack=hit if name != "vocals" else 0.0))
    view.canvas.info["instruments"] = ALL
    view.state.character.catch_up(None)
    view.canvas.advance(0.014, perf_counter())


def test_a_bare_view_has_the_character_off_and_draws_with_the_base_response(window):
    play(window)
    assert not window.canvas.character_enabled
    assert window.canvas.response is BASELINE and window.canvas.tone_key is None
    assert window.state.character.presence > 0.9  # kept current all the same


@pytest.mark.parametrize("mode, theme", (("bars", "classic"), ("radial", "classic"), ("radial", "radiant")))
def test_every_renderer_draws_from_the_same_character_response(window, mode, theme):
    window.set_mode(mode)
    window.set_radial_theme(theme)
    play(window)
    canvas = window.canvas
    window.grab()  # the first paint takes in what the display itself eases; then it is still
    plain = window.grab().toImage()
    assert window.grab().toImage() == plain
    # The same moment drawn with the character's response and then without it again (no
    # ``advance`` in between: that would move the display's own easing on).
    expected = window.state.character.respond(BASELINE, 1.0, window.state.musical.value)
    assert expected.character > 0.9 and expected.tone and expected.voice
    canvas._drawn_response = expected
    shaped = window.grab().toImage()
    assert shaped != plain  # it reaches the picture in this renderer
    canvas._drawn_response = canvas.base_response
    assert window.grab().toImage() == plain  # without it: the picture exactly as it was
    # And that is the response the canvas itself arrives at when switched on, and leaves when off.
    window.set_character(True)
    canvas.advance(0.014, perf_counter())
    assert canvas.response == window.state.character.respond(
        BASELINE, 1.0, window.state.musical.value, window.state.energy, canvas.colour_config
    )
    window.set_character(False)
    canvas.advance(0.014, perf_counter())
    assert canvas.response is BASELINE and canvas.tone_key is None


def test_the_character_scales_expressive_mode_too_and_strength_zero_is_off(window):
    play(window)
    window.set_expressive(True)
    window.set_character(True)
    window.set_character_strength(0.0)
    window.canvas.advance(0.014, perf_counter())
    assert window.canvas.response is EXPRESSIVE
    window.set_character_strength(5.0)  # held to its range
    assert window.canvas.character_strength == 2.0
    window.canvas.advance(0.014, perf_counter())
    assert window.canvas.response.name == "expressive" and window.canvas.response.character > 1.8


def test_an_intense_passage_is_drawn_stronger_than_a_calm_one(window):
    window.set_mode("radial")
    window.set_character(True)
    play(window, level=-9.0, spectral_flux=0.24, rhythmic_density=5.0)
    canvas = window.canvas
    musical = window.state.musical.value
    loud = window.state.character.respond(BASELINE, 1.0, max(musical, 0.9))
    quiet = window.state.character.respond(BASELINE, 1.0, 0.1)
    assert loud.motion > quiet.motion and loud.glow > quiet.glow and loud.turbulence > quiet.turbulence
    # How intense the picture is comes from the energy state as well (Phase D): the intense
    # moment is in the top state, the calm one in the lowest.
    energy = window.state.energy

    def settle(state):
        energy.state, energy.weights = state, [1.0 if index == state else 0.0 for index in range(5)]

    window.state.musical.value = 0.95
    settle(4)
    canvas.advance(0.014, perf_counter())
    intense = lit(window.grab().toImage())
    window.state.musical.value = 0.1
    settle(0)
    canvas.advance(0.014, perf_counter())
    calm = lit(window.grab().toImage())
    assert intense > calm


def test_the_vocal_layer_takes_the_characters_colour_only_while_a_voice_is_heard(window):
    window.set_mode("radial")
    window.set_character(True)
    play(window, present=("drums", "bass", "vocals"))
    window.grab()
    canvas = window.canvas
    assert canvas.layers["vocals"].tone == canvas.response.voice  # its colour is the character's
    uniforms = composition.instruments(window.state, ALL, True)
    assert uniforms["u_vocals"][0] > 0.5


def test_a_strong_character_never_draws_a_voice_that_is_not_detected(window):
    window.set_mode("radial")
    window.set_character(True)
    window.set_character_strength(2.0)
    play(window, present=("drums", "bass"), level=-9.0, spectral_flux=0.24)  # nobody sings
    canvas = window.canvas
    assert canvas.response.character > 1.8
    uniforms = composition.instruments(window.state, ALL, True)
    assert uniforms["u_vocals"] == (0.0,) * 4 and uniforms["u_vocals_more"] == (0.0,) * 4
    with_layer = window.grab().toImage()
    window.set_layer("vocals", enabled=False)
    window.set_layer("vocals", enabled=True)
    assert canvas.layers["vocals"].reading(window.state) in ("", "vocals not detected: not shown")
    live = window.state.live.get("vocals")
    assert live is None or live.weight <= 0.02
    assert with_layer == window.grab().toImage()


def test_radiants_palette_is_toned_once_per_step_and_is_its_own_when_off(window):
    window.set_mode("radial")
    window.set_radial_theme("radiant")
    play(window)
    canvas = window.canvas
    assert canvas.radiant_colours() is canvas.radiant.palette
    window.set_character(True)
    canvas.advance(0.014, perf_counter())
    toned = canvas.radiant_colours()
    assert toned is not canvas.radiant.palette and toned["vocals"] != canvas.radiant.palette["vocals"]
    assert canvas.radiant_colours() is toned  # cached until the colour step changes
    assert canvas.radiant.palette["plasma_primary"] != toned["plasma_primary"]


def test_two_views_given_the_same_stream_arrive_at_the_same_response(window, app):
    from gmv.visualizer.window import VisualizerWindow

    other = VisualizerWindow()
    other.timer.stop()
    try:
        for view in (window, other):
            view.set_character(True)
            play(view)
        musical = window.state.musical.value
        assert other.state.musical.value == musical
        assert window.state.character.summary() == other.state.character.summary()
        assert window.state.character.respond(BASELINE, 1.0, musical) == other.state.character.respond(
            BASELINE, 1.0, musical
        )
    finally:
        other.close()


def test_catching_up_is_bounded_per_frame_and_arrives_at_the_same_place(window):
    window.set_character(True)
    play(window, seconds=20.0)
    whole = window.state.character.summary()
    from gmv.visualizer.window import VisualizerWindow

    other = VisualizerWindow()
    other.timer.stop()
    try:
        other.set_character(True)
        base = perf_counter() - 20.05
        for index in range(1000):
            time = index * 0.02
            other.state.consume(sound(time, level=-14.0), arrival=base + time + 0.05)
        waiting = len(other.state.character._pending)
        assert waiting == 1000  # taking a frame in only noted it
        frames = 0
        while other.state.character._pending and frames < 400:
            other.canvas.advance(0.014, perf_counter())
            frames += 1
        assert 1 < frames < 400  # several frames' worth, a bounded share each
        assert other.state.character.summary()["tone"] == pytest.approx(whole["tone"], abs=0.05)
    finally:
        other.close()


def test_the_application_has_one_switch_and_one_strength_and_remembers_them(app, tmp_path):
    from gmv.app.window import MainWindow

    first = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    first.view.timer.stop()
    first.poller.stop()
    try:
        drawer, canvas = first.drawer, first.view.canvas
        assert drawer.character_visuals.isChecked() and canvas.character_enabled  # on by default
        assert drawer.character_strength.value() == 100 and canvas.character_strength == 1.0
        drawer.character_strength.setValue(150)
        assert canvas.character_strength == 1.5
        drawer.character_visuals.setChecked(False)
        assert not canvas.character_enabled and not drawer.character_strength.isEnabled()
        saved = drawer.remembered()
        assert saved["character_visuals"] is False and saved["character_strength"] == 150
    finally:
        first.close()
    second = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    second.view.timer.stop()
    second.poller.stop()
    try:
        second.drawer.restore(saved)
        assert not second.view.canvas.character_enabled and second.view.canvas.character_strength == 1.5
        second.drawer.restore({})  # settings saved before Phase C: on, at 100%
        assert second.view.canvas.character_enabled and second.view.canvas.character_strength == 1.0
    finally:
        second.close()
