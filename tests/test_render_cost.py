"""What the Steam Deck performance work changed, held in place: the onset waves of the
QPainter renderers as one picture, the shaders told only what has changed, the moved
positions worked out once per frame, and noise not worked out where it is multiplied by
nothing. No graphics card here: the shaders' pictures are compared on one by
``plasma_gpu_probe.py`` (``test_radiant_plasma.py``) and by ``scripts/profile_radiant_passes.py``."""

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from test_character_renderers import play as play_view
from test_energy_states import at_state

from gmv.visualizer import window as window_module
from gmv.visualizer.themes.radiant_gpu import POST, PRE, SHADERS, renderer, resources
from gmv.visualizer.window import ring_profile

BLUE, WHITE = QColor(60, 160, 255), QColor(255, 255, 255)


def parts(value):
    return (value >> 24) & 255, (value >> 16) & 255, (value >> 8) & 255, value & 255


# -- the waves as one picture ---------------------------------------------------------------------


def test_one_line_is_its_colour_between_its_edges_and_nothing_elsewhere():
    profile = ring_profile([(100.0, 10.0, BLUE, 0.5)])
    inside, edge_out = (profile[round(distance * 4)] for distance in (100.0, 105.0))
    alpha, red, green, blue = parts(int(inside))
    assert alpha == 128 and (red, green, blue) == (round(60 * 0.5), round(160 * 0.5), 128)  # premultiplied
    assert parts(int(edge_out))[0] == 64  # half way through the soft edge
    assert profile[-1] == 0 and profile[round(90.0 * 4)] == 0
    assert 4 * 105.5 <= len(profile) < 4 * 107  # nothing is kept beyond the outermost line


def test_a_later_line_is_laid_over_an_earlier_one():
    over = parts(int(ring_profile([(50.0, 20.0, BLUE, 1.0), (50.0, 6.0, WHITE, 0.5)])[200]))
    under = parts(int(ring_profile([(50.0, 6.0, WHITE, 0.5), (50.0, 20.0, BLUE, 1.0)])[200]))
    assert under == (255, 60, 160, 255)  # the solid blue line hides what is under it
    assert over[0] == 255 and over[1] == round(60 * 0.5 + 255 * 0.5)  # half white over blue


def test_nothing_to_draw_is_none():
    assert ring_profile([]) is None
    assert ring_profile([(80.0, 4.0, BLUE, 0.001), (40.0, 0.0, BLUE, 1.0)]) is None


def test_many_circles_as_one_picture_look_like_the_same_circles_stroked():
    rng = np.random.default_rng(5)
    colours = (BLUE, WHITE, QColor(255, 90, 170), QColor(90, 255, 170))
    bands = [(float(rng.uniform(15, 260)), float(rng.choice((1.0, 1.6, 4.0, 9.0, 14.0))),
              colours[int(rng.integers(4))], float(rng.uniform(0.05, 0.6))) for _ in range(40)]  # fmt: skip
    size, centre = 320, QPointF(150.3, 171.8)

    def blank():
        image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(10, 12, 19))
        return image

    def numbers(image):
        return np.frombuffer(image.constBits(), np.uint8).reshape(size, size, 4).astype(int)

    stroked = blank()
    painter = QPainter(stroked)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for radius, width, colour, share in bands:
        painter.setPen(QPen(window_module.alpha(colour, share), width))
        painter.drawEllipse(centre, radius, radius)
    painter.end()
    profile = ring_profile(bands)
    across = (np.arange(size) + 0.5 - centre.x()) ** 2
    down = (np.arange(size) + 0.5 - centre.y()) ** 2
    distances = np.round(np.sqrt(down[:, None] + across[None, :]) * 4.0).astype(np.intp)
    table = np.zeros(max(len(profile), int(distances.max()) + 1), dtype=np.uint32)
    table[: len(profile)] = profile
    pixels = np.ascontiguousarray(table[distances])
    looked_up = blank()
    painter = QPainter(looked_up)
    painter.drawImage(0, 0, QImage(pixels.data, size, size, size * 4, QImage.Format.Format_ARGB32_Premultiplied))
    painter.end()
    apart = np.abs(numbers(stroked) - numbers(looked_up))
    assert apart.mean() < 1.5  # of 255: the same picture, to the eye
    assert (apart.max(axis=2) > 40).mean() < 0.01  # and nowhere a line missing or out of place


@pytest.mark.parametrize("mode", ("bars", "radial"))
def test_a_dense_passage_draws_its_waves_as_one_picture_and_a_sparse_one_stroked(window, mode):
    window.set_mode(mode)
    play_view(window)
    canvas = window.canvas
    canvas._drawn_response = window.state.character.respond(
        canvas.base_response, 1.0, window.state.musical.value, at_state(4), canvas.colour_config
    )
    canvas.rings[:] = [[0.2, 1.0, False]]
    window.grab()
    sparse = window.grab().toImage()
    assert canvas._ring_map is None  # few circles: stroked, as ever
    canvas.rings[:] = [[0.04 + 0.03 * n, 1.0 - 0.02 * n, n % 3 == 0] for n in range(20)]
    dense = window.grab().toImage()
    assert canvas.perf.series["wave circles"].values[-1] > window_module.STROKED_MOST
    assert canvas._ring_map is not None and dense != sparse
    held = canvas._ring_map[1]
    window.grab()
    assert canvas._ring_map[1] is held  # the distances are worked out once per size
    canvas.rings[:] = []
    canvas._drawn_response = canvas.base_response


# -- the shaders told only what has changed -------------------------------------------------------


class Program:
    """Stands in for a shader program: counts what it is told."""

    def __init__(self, missing=()):
        self.names, self.told, self.missing = {}, [], set(missing)

    def uniformLocation(self, name):
        return -1 if name in self.missing else self.names.setdefault(name, len(self.names))

    def setUniformValue(self, location, value):
        self.told.append(location)

    setUniformValue1f = setUniformValue1i = setUniformValue


def plasma(missing=()):
    made = renderer.PlasmaRenderer()
    made.programs["core"], made.locations["core"], made.sent["core"] = Program(missing), {}, {}
    return made, made.programs["core"]


def test_a_program_is_told_a_number_once_and_again_only_when_it_changes():
    made, program = plasma()
    values = {"u_level": 0.5, "u_size": (1280.0, 800.0), "c_core": (0.1, 0.2, 0.3), "u_count": 3,
              "u_spectrum": [0.1, 0.2, 0.3], "u_bolts": [(0.0, 0.0, 0.0, 0.0)] * 2}  # fmt: skip
    made._set("core", values)
    assert len(program.told) == 4 + 3 + 2
    made._set("core", dict(values))
    assert len(program.told) == 9  # the same frame again: nothing sent
    made._set("core", values | {"u_level": 0.6, "u_spectrum": [0.1, 0.25, 0.3]})
    assert len(program.told) == 11  # the level, and the one band that moved
    made._set("core", values | {"u_level": 0.6, "u_spectrum": [0.1, 0.25, 0.3]})
    assert len(program.told) == 11 and made.uniforms_sent == 11


def test_what_a_program_does_not_use_costs_one_look_and_no_call():
    made, program = plasma(missing={"u_smoke", "u_beats[0]"})
    made._set("core", {"u_smoke": 1.0, "u_beats": [(0.0, 0.0, 0.0, 0.0)] * 16, "u_level": 0.1})
    assert len(program.told) == 1


def test_a_new_context_is_told_everything_again():
    made, _program = plasma()
    made._set("core", {"u_level": 0.5})
    made.release()
    assert made.sent == {} and made.programs == {}


# -- the moved positions, once per frame ----------------------------------------------------------


def test_positions_are_shared_only_while_something_moves_the_picture():
    still = {"u_turbulence": 0.0, "u_warp": 0.0, "u_shock": 0.0, "u_onset_count": 3}
    assert not renderer.moving(still)
    assert renderer.moving(still | {"u_turbulence": 0.2})
    assert renderer.moving(still | {"u_warp": 0.1})
    assert renderer.moving(still | {"u_shock": 0.5})
    assert not renderer.moving(still | {"u_shock": 0.5, "u_onset_count": 0})  # no onset ringing: nothing to push
    assert not renderer.moving({})


def test_the_position_pass_and_the_scene_passes_work_out_the_same_position():
    assert PRE == ("position",)
    source = resources.fragment("position")
    assert "#define POSITIONS_PASS" in source and "fragment = vec4(waved(still), still);" in source
    common = resources.source("common.glsl")
    # One routine moves the point; the position pass stores it and the others read or call it.
    assert common.count("vec2 flowed()") == 1 and "texelFetch(u_positions, ivec2(gl_FragCoord.xy), 0)" in common
    for name in SHADERS:
        text = resources.fragment(name)
        assert "vec2 p = position();" in text and "POSITIONS_PASS" not in text.split("vec2 flowed()")[0]
    # The smoke is the one pass the onsets' waves do not move: it reads the other half.
    assert "#define ONSET_WAVES" not in resources.fragment("smoke")
    assert all("#define ONSET_WAVES" in resources.fragment(name) for name in SHADERS if name != "smoke")


def test_every_program_has_its_shader_file():
    for name in PRE + SHADERS + POST:
        assert resources.fragment(name).startswith("#version 330")


# -- noise only where it shows --------------------------------------------------------------------


def test_the_shaders_skip_noise_only_behind_a_mask_that_is_nothing_or_fainter_than_a_display_step():
    common = resources.source("common.glsl")
    assert "const float FAINT = 1e-5;" in common
    guarded = {
        "filaments": ("if (zone_a > 0.0)", "if (zone_b > 0.0)", "if (zone_c > 0.0)", "if (ends * bolt.w <= 0.0) continue;"),
        "instruments": ("if (zone <= 0.0) return vec3(0.0);", "if (ribbon > FAINT)", "if (body > FAINT)", "if (burst > FAINT)"),
        "formations": ("if (inside > 0.0)", "if (shell > FAINT)", "if (tendril > FAINT)", "if (branch > FAINT)"),
        "plasma_field": ("if (present * density > 0.0)",),
        "core": ("if (ball > 0.0)", "if (corona > FAINT)", "if (reach > FAINT)"),
        "smoke": ("if (d <= 0.0) return 0.0;", "<= FAINT) continue;", "near > 0.0 ?"),
    }
    for name, tests in guarded.items():
        text = resources.fragment(name)
        for test in tests:
            assert test in text, (name, test)


# -- a window nobody can see ----------------------------------------------------------------------


def test_an_unseen_window_ticks_slowly_takes_in_every_message_and_resumes_at_once(window, monkeypatch):
    from test_visualizer import publish_music

    from gmv.bus import EventBus

    bus = EventBus()
    window.attach(bus, source="test")
    publish_music(bus, 0.4)
    window.tick()
    assert window.timer.interval() <= window_module.ACTIVE_MS  # seen: at the frame's pace
    monkeypatch.setattr(window, "out_of_sight", lambda: True)  # minimised, or not exposed
    publish_music(bus, 0.4, start=0.4)
    window.tick()
    assert window.timer.interval() == window_module.UNSEEN_MS
    assert len(window.subscription) == 0 and window.subscription.dropped == 0  # all taken in
    assert window.state.latest.timestamp == pytest.approx(0.78, abs=0.03)
    monkeypatch.setattr(window, "out_of_sight", lambda: False)  # brought back
    window.tick()
    assert window.timer.interval() <= window_module.ACTIVE_MS
