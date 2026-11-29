"""The colours of the energy states: the configuration, the themes, the picker, the Colors
window, and that all of it is kept across a restart. Offscreen."""

import json
import os
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from test_character_renderers import play as play_view

from gmv.visualizer.colours import (
    BUILTIN,
    BY_KEY,
    DEFAULT,
    EFFECTS,
    KEYS,
    ColourConfig,
    normal,
    parse,
)
from gmv.visualizer.energy import BLEND_STEPS, STATES


def one(state):
    return tuple(BLEND_STEPS if index == state else 0 for index in range(len(STATES)))


# -- the configuration -----------------------------------------------------------------------------


def test_every_effect_has_roles_and_every_role_five_colours():
    assert {effect.key for effect in EFFECTS} >= {
        "spectrum", "vocals", "lighting", "distortion", "shockwave", "particles",
    }  # fmt: skip
    config = ColourConfig()
    assert len(KEYS) == sum(len(effect.roles) for effect in EFFECTS)
    for theme in BUILTIN.values():
        for key in KEYS:
            assert len(theme[key]) == 5 and all(parse(colour) for colour in theme[key])
    for effect in EFFECTS:
        assert 1 <= len(effect.roles) <= 4  # roles, not rendering parameters
        for role in effect.roles:
            assert len({config.get(effect.key, role[0], state) for state in range(5)}) >= 4


def test_the_default_palettes_are_the_five_asked_for():
    config = ColourConfig()

    def hue(state, effect="spectrum", role="primary"):
        import colorsys

        r, g, b, _ = parse(config.get(effect, role, state))
        return colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)[0] * 360

    assert 200 <= hue(0) <= 240  # calm: blue
    assert 200 <= hue(1) <= 235  # building: cobalt
    assert 240 <= hue(2) <= 275  # driving: violet
    assert 300 <= hue(3) <= 345  # intense: hot pink
    assert 290 <= hue(4) <= 320  # explosive: neon magenta
    assert config.get("spectrum", "highlight", 4) == "#ffffffff"  # brilliant white accents
    assert 5 <= hue(4, "spectrum", "secondary") <= 25  # fiery orange-red


def test_a_colour_is_set_for_one_effect_role_and_state_and_no_other():
    config = ColourConfig()
    before = config.to_dict()["colours"]
    assert config.mode == "automatic"
    assert config.set("distortion", "primary", 3, "#12ab34") == "#12ab34dc"[:7] + "ff"
    after = config.to_dict()["colours"]
    changed = [(key, state) for key in KEYS for state in range(5) if before[key][state] != after[key][state]]
    assert changed == [("distortion.primary", 3)] and config.mode == "custom"
    assert config.set("distortion", "primary", 3, "#12ab3480") == "#12ab3480"  # this effect has a strength
    assert config.set("spectrum", "primary", 0, "#12ab3480") == "#12ab34ff"  # this one has none
    assert config.set("spectrum", "primary", 9, "#ffffff") is None
    assert config.set("spectrum", "nothing", 0, "#ffffff") is None
    assert config.set("spectrum", "primary", 0, "not a colour") is None


def test_resolving_gives_each_states_own_colours_and_mixes_between_them():
    config = ColourConfig()
    for state in range(5):
        found = config.resolve(one(state))
        for effect in EFFECTS:
            for role in effect.roles:
                stored = config.get(effect.key, role[0], state)
                assert found.rgb(effect.key, role[0]) == stored[:7]
                assert found.alpha(effect.key, role[0]) == pytest.approx(int(stored[7:], 16) / 255)
    half = config.resolve((4, 0, 0, 0, 4))
    low, high = parse(config.get("spectrum", "primary", 0)), parse(config.get("spectrum", "primary", 4))
    assert parse(half.rgb("spectrum", "primary"))[:3] == tuple(round((a + b) / 2) for a, b in zip(low[:3], high[:3], strict=True))
    assert config.resolve(one(2)) is config.resolve(one(2))  # worked out once
    lighter, darker = config.resolve(one(2), 2), config.resolve(one(2), -2)
    assert sum(parse(lighter.rgb("core", "primary"))[:3]) > sum(parse(darker.rgb("core", "primary"))[:3])


def test_automatic_draws_the_built_in_default_whatever_was_edited():
    config = ColourConfig()
    config.set("spectrum", "primary", 0, "#00ff00")
    assert config.resolve(one(0)).rgb("spectrum", "primary") == "#00ff00"
    config.set_mode("automatic")
    assert config.resolve(one(0)).rgb("spectrum", "primary") == BUILTIN[DEFAULT]["spectrum.primary"][0][:7]
    assert config.get("spectrum", "primary", 0) == "#00ff00ff"  # the edit is kept for later
    config.set_mode("custom")
    assert config.resolve(one(0)).rgb("spectrum", "primary") == "#00ff00"


# -- themes ----------------------------------------------------------------------------------------


def test_themes_are_saved_applied_duplicated_renamed_and_deleted():
    config = ColourConfig()
    assert config.names()[0] == DEFAULT and set(config.names()) == set(BUILTIN)
    config.set("shockwave", "primary", 4, "#010203")
    assert config.modified
    assert config.save_as("Mine") and config.active == "Mine" and not config.modified
    assert config.custom["Mine"]["shockwave.primary"][4] == "#010203ff"
    assert all(len(config.custom["Mine"][key]) == 5 for key in KEYS)  # complete: every effect, every state
    assert config.apply("Redline") and config.get("shockwave", "primary", 4) != "#010203ff"
    assert config.apply("Mine") and config.get("shockwave", "primary", 4) == "#010203ff"
    assert config.duplicate("Mine", "Mine too") and config.duplicate("Redline", "Red copy")
    assert config.custom["Red copy"] == BUILTIN["Redline"] and config.custom["Red copy"] is not BUILTIN["Redline"]
    assert not config.duplicate("Mine", "Mine too")  # the name is taken
    assert config.rename("Mine", "Ours") and config.active == "Ours" and "Mine" not in config.names()
    assert list(config.custom) == ["Ours", "Mine too", "Red copy"]  # kept in place
    assert config.delete("Ours") and config.active == DEFAULT and "Ours" not in config.names()
    assert config.get("shockwave", "primary", 4) == "#010203ff"  # the working colours stay
    assert not config.apply("No such theme")


def test_built_in_themes_cannot_be_changed_renamed_deleted_or_overwritten():
    config = ColourConfig()
    original = json.dumps(BUILTIN, sort_keys=True)
    config.apply("Redline")
    config.set("spectrum", "primary", 0, "#00ff00")  # edits go to the working colours
    assert not config.save_as("Redline") and not config.save_as(DEFAULT) and not config.save_as("  ")
    assert not config.rename("Redline", "Other") and not config.delete(DEFAULT)
    assert not config.duplicate("Redline", "Ultraviolet")
    config.save_as("Mine")
    assert not config.rename("Mine", DEFAULT)
    assert json.dumps(BUILTIN, sort_keys=True) == original
    assert config.apply("Redline") and config.get("spectrum", "primary", 0) == BUILTIN["Redline"]["spectrum.primary"][0]


def test_one_effect_is_reset_and_everything_is_restored():
    config = ColourConfig()
    config.apply("Ultraviolet")
    config.set("vocals", "primary", 2, "#111111")
    config.save_as("Mine")
    assert config.reset_effect("vocals")
    for key in KEYS:  # that effect is the default's again; the others are still the theme's
        expected = BUILTIN[DEFAULT] if key.startswith("vocals.") else BUILTIN["Ultraviolet"]
        assert config.colours[key] == expected[key], key
    assert not config.reset_effect("nothing")
    config.restore_defaults()
    assert config.colours == BUILTIN[DEFAULT] and config.mode == "automatic" and config.active == DEFAULT
    assert "Mine" in config.names()  # the user's themes are kept


def test_everything_is_kept_across_a_restart_and_bad_data_does_no_harm():
    config = ColourConfig()
    config.apply("Redline")
    config.set("lighting", "primary", 1, "#22446680")
    config.save_as("Evening")
    config.set("particles", "highlight", 4, "#abcdef")  # an edit after saving
    config.note_recent("#abcdef")
    config.add_swatch("#123456")
    saved = json.loads(json.dumps(config.to_dict()))  # as the settings file holds it
    again = ColourConfig()
    again.restore(saved)
    assert again.to_dict() == config.to_dict()
    assert again.active == "Evening" and again.modified and again.mode == "custom"
    assert again.resolve(one(1)).rgb("lighting", "primary") == "#224466"
    assert again.recent == ["#abcdefff"] and again.swatches == ["#123456ff"]
    # Damaged or foreign data: what can be read is, the rest is the default's; nothing breaks.
    broken = ColourConfig()
    broken.restore({"mode": "custom", "active": "Gone", "colours": {"spectrum.primary": ["#fff", 3, None, "x", "#00000000"]},
                    "themes": {DEFAULT: {}, "Odd": {"core.glow": "no"}, "": {}}, "recent": ["zz", "#010101"], "swatches": 7})  # fmt: skip
    assert broken.active == DEFAULT and list(broken.custom) == ["Odd"] and broken.recent == ["#010101ff"]
    assert broken.get("spectrum", "primary", 0) == "#ffffffff" and broken.get("spectrum", "primary", 4) == "#000000ff"[:7] + "00"
    assert broken.get("spectrum", "primary", 1) == BUILTIN[DEFAULT]["spectrum.primary"][1]
    assert broken.custom["Odd"] == BUILTIN[DEFAULT]
    for junk in (None, [], "text", {"colours": 5}):
        untouched = ColourConfig()
        untouched.restore(junk)
        assert untouched.colours == BUILTIN[DEFAULT]


def test_colour_codes_are_read_in_every_usual_form():
    assert normal("#abc") == "#aabbccff" and normal("AABBCC") == "#aabbccff" and normal(" #AaBbCc80 ") == "#aabbcc80"
    assert normal("#abcd") is None and normal("#gggggg") is None and normal(12) is None


# -- the picker ------------------------------------------------------------------------------------


@pytest.fixture
def picker(app):
    from gmv.app.colour_picker import ColourPicker

    widget = ColourPicker(ColourConfig())
    yield widget
    widget.close()
    widget.deleteLater()  # destroyed now, while the application still exists
    app.processEvents()


def numbers(picker):
    return {name: spin.value() for name, spin in picker.spins.items()}


def test_hex_rgb_and_hsv_always_say_the_same_colour(picker):
    seen = []
    picker.changed.connect(seen.append)
    picker.hex.setText("#3366CC")
    picker.hex.editingFinished.emit()
    assert numbers(picker) == {"r": 51, "g": 102, "b": 204, "h": 220, "s": 75, "v": 80}
    assert picker.colour() == "#3366ccff" and seen[-1] == "#3366ccff"
    picker.spins["r"].setValue(255)
    picker.spins["g"].setValue(128)
    picker.spins["b"].setValue(0)
    assert picker.hex.text() == "#FF8000" and numbers(picker)["h"] == 30 and numbers(picker)["s"] == 100
    picker.spins["h"].setValue(120)
    picker.spins["s"].setValue(50)
    picker.spins["v"].setValue(100)
    assert picker.hex.text() == "#80FF80" and (picker.spins["r"].value(), picker.spins["g"].value()) == (128, 255)
    assert seen[-1] == "#80ff80ff" and len(seen) >= 6  # announced at every step: the preview is live
    # Every colour that can be typed comes back exactly.
    for colour in ("#000000", "#FFFFFF", "#123456", "#FEDCBA", "#7F7F7F", "#010203"):
        picker.hex.setText(colour)
        picker.hex.editingFinished.emit()
        assert picker.hex.text() == colour and picker.colour() == colour.lower() + "ff"
        r, g, b = (picker.spins[name].value() for name in "rgb")
        assert f"#{r:02X}{g:02X}{b:02X}" == colour


def test_a_mistyped_hex_changes_nothing(picker):
    picker.set_colour("#445566")
    seen = []
    picker.changed.connect(seen.append)
    for text in ("", "#12", "hello", "#12345g"):
        picker.hex.setText(text)
        picker.hex.editingFinished.emit()
        assert picker.hex.text() == "#445566" and picker.colour() == "#445566ff"
    assert seen == []


def test_the_hue_survives_grey_and_black(picker):
    picker.set_colour("#ff0080")
    hue = picker.spins["h"].value()
    picker.spins["s"].setValue(0)
    assert picker.colour() == "#ffffffff" and picker.spins["h"].value() == hue
    picker.spins["v"].setValue(0)
    picker.spins["s"].setValue(100)
    picker.spins["v"].setValue(100)
    assert picker.spins["h"].value() == hue and picker.colour() == "#ff0080ff"


def test_opacity_only_where_the_effect_has_it(picker):
    picker.set_alpha_enabled(True)
    picker.hex.setText("#11223380")
    picker.hex.editingFinished.emit()
    assert picker.colour() == "#11223380" and picker.opacity.value() == 128 and picker.hex.text() == "#11223380"
    picker.opacity.setValue(255)
    assert picker.colour() == "#112233ff" and picker.hex.text() == "#112233"
    picker.set_alpha_enabled(False)
    picker.hex.setText("#11223340")
    picker.hex.editingFinished.emit()
    assert picker.colour() == "#112233ff" and not picker.opacity.isEnabled()


def test_the_field_and_the_hue_bar_pick_by_position(picker):
    picker.resize(360, 620)
    picker.show()
    picker.set_colour("#ff0000")
    seen = []
    picker.changed.connect(seen.append)
    picker.field.moved.emit(0.5, 0.5)  # what a press in the middle of the field reports
    assert picker.colour() == "#804040ff" and seen[-1] == "#804040ff"
    picker.bar.moved.emit(2 / 3)  # two thirds down the bar: blue
    assert picker.colour() == "#404080ff"


def test_previous_recent_and_saved_colours(picker):
    picker.set_colour("#102030")
    assert picker.preview.previous == "#102030ff"
    picker.choose("#405060")
    assert picker.preview.new == "#405060ff" and picker.preview.previous == "#102030ff"
    picker.choose("#708090")
    assert picker.config.recent[:2] == ["#708090ff", "#405060ff"]
    assert picker.recent[0].colour == "#708090ff" and picker.recent[1].colour == "#405060ff"
    picker.add_swatch.click()
    assert picker.config.swatches == ["#708090ff"] and picker.saved[0].colour == "#708090ff"
    picker.preview.reverted.emit()  # back to the previous colour
    assert picker.colour() == "#102030ff"
    picker.saved[0].chosen.emit("#708090ff")
    assert picker.colour() == "#708090ff"
    picker.saved[0].removed.emit("#708090ff")
    assert picker.config.swatches == [] and picker.saved[0].colour is None


# -- the Colors window, live ------------------------------------------------------------------------


@pytest.fixture
def studio(window):
    from gmv.app.colour_studio import ColourStudio

    window.set_character(True)
    play_view(window)
    found = ColourStudio(window)
    yield found
    found.close()
    found.deleteLater()


def test_the_window_lists_every_effect_with_a_colour_for_each_state(studio):
    assert studio.effects.count() == len(EFFECTS) and len(studio.headers) == 5
    assert [label.text().split()[-1] for label in studio.headers] == ["CALM", "BUILDING", "DRIVING", "INTENSE", "EXPLOSIVE"]
    for row, effect in enumerate(EFFECTS):
        studio.effects.setCurrentRow(row)
        assert studio.title.text() == effect.title
        assert set(studio.cells) == {(role[0], state) for role in effect.roles for state in range(5)}
        for (role, state), cell in studio.cells.items():
            assert cell.colour == studio.config.get(effect.key, role, state)
        assert studio.picker.alpha_enabled == effect.alpha


def test_a_colour_changed_in_the_picker_is_drawn_at_once(studio):
    view = studio.view
    canvas = view.canvas
    state = view.state.energy.state
    canvas.advance(0.014, perf_counter())
    before = view.grab().toImage()
    studio.effects.setCurrentRow([effect.key for effect in EFFECTS].index("spectrum"))
    studio.select("primary", state)
    studio.picker.hex.setText("#00FF00")
    studio.picker.hex.editingFinished.emit()
    assert studio.config.get("spectrum", "primary", state) == "#00ff00ff" and studio.config.mode == "custom"
    assert studio.customized.isChecked() and studio.cells[("primary", state)].colour == "#00ff00ff"
    canvas.advance(0.014, perf_counter())  # the very next frame, no restart
    assert canvas.response.colours.rgb("spectrum", "primary") == "#00ff00"
    assert view.grab().toImage() != before
    # The other states and the other effects are as they were.
    for other in range(5):
        if other != state:
            assert studio.config.get("spectrum", "primary", other) == BUILTIN[DEFAULT]["spectrum.primary"][other]


def test_themes_are_switched_and_managed_while_music_plays(studio):
    view, config = studio.view, studio.config
    canvas = view.canvas
    state = view.state.energy.state

    def drawn():
        canvas.advance(0.014, perf_counter())
        return canvas.response.colours.rgb("lighting", "secondary")

    default = drawn()
    assert studio.apply_theme("Redline") and drawn() == BUILTIN["Redline"]["lighting.secondary"][state][:7] != default
    studio.select("primary", state)
    studio.picker.choose("#00ffff")
    assert studio.save_theme("Night drive") and "Night drive" in [studio.themes.itemData(i) for i in range(studio.themes.count())]
    assert studio.rename_button.isEnabled() and studio.delete_button.isEnabled()
    assert studio.duplicate_theme("Night drive", "Night drive 2") and studio.rename_theme("Night drive 2", "Dawn")
    assert studio.apply_theme("Ultraviolet") and not studio.delete_button.isEnabled()  # built-in: protected
    assert not studio.save_theme("Ultraviolet") and not studio.delete_theme("Ultraviolet")
    assert studio.delete_theme("Dawn") and "Dawn" not in config.names()
    studio.restore_defaults()
    assert drawn() == default and studio.automatic.isChecked() and "Night drive" in config.names()
    # Colours only: the energy states and the analysis are not touched by any of it.
    assert view.state.energy.state == state


def test_resetting_one_effect_from_the_window(studio):
    studio.effects.setCurrentRow([effect.key for effect in EFFECTS].index("shockwave"))
    studio.select("highlight", 2)
    studio.picker.choose("#010101")
    assert studio.config.get("shockwave", "highlight", 2) == "#010101ff"
    studio.reset_button.click()
    assert studio.config.get("shockwave", "highlight", 2) == BUILTIN[DEFAULT]["shockwave.highlight"][2]
    assert studio.cells[("highlight", 2)].colour == BUILTIN[DEFAULT]["shockwave.highlight"][2]
    assert BY_KEY["shockwave"].alpha


def test_the_column_of_the_present_state_is_marked(studio):
    canvas = studio.view.canvas
    canvas.condition = "live"
    studio.mark_state()
    now = studio.view.state.energy.state
    assert [label.property("now") for label in studio.headers] == ["true" if s == now else "false" for s in range(5)]
    canvas.condition = "idle"
    studio.mark_state()
    assert all(label.property("now") == "false" for label in studio.headers)


# -- in the application ------------------------------------------------------------------------------


def test_the_settings_keep_colours_and_themes_across_a_restart(app, tmp_path):
    from gmv.app.window import MainWindow

    main = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    try:
        drawer = main.drawer
        config = main.view.colour_config
        assert drawer.studio.automatic.isChecked() and config.mode == "automatic"  # the default, untouched
        # The colour editor is the content of the Appearance tab, not a window of its own.
        assert not drawer.studio.isWindow() and drawer.isAncestorOf(drawer.studio)
        assert not hasattr(drawer, "customize_colours")
        drawer.studio.apply_theme("Ultraviolet")
        drawer.studio.select("primary", 4)
        drawer.studio.picker.choose("#ff8800")
        drawer.studio.save_theme("Sunset")
        drawer.reduce_flashing.setChecked(True)
        assert drawer.studio.themes.currentData() == "Sunset" and main.view.canvas.reduce_flashing
        saved = json.loads(json.dumps(drawer.remembered()))
    finally:
        main.close()
    other = MainWindow(session_root=tmp_path / "sessions", remember=False, discover_sources=False)
    try:
        other.drawer.restore(saved)
        config = other.view.colour_config
        assert config.active == "Sunset" and config.mode == "custom" and "Sunset" in config.names()
        assert config.get("spectrum", "primary", 4) == "#ff8800ff"
        assert other.drawer.studio.themes.currentData() == "Sunset" and other.drawer.reduce_flashing.isChecked()
        assert other.view.canvas.reduce_flashing
        # Choosing "Automatic" in the settings draws the default again and keeps the theme.
        other.drawer.studio.automatic.setChecked(True)
        assert config.mode == "automatic" and "Sunset" in config.names()
        assert other.drawer.studio.apply_theme("Redline")
        assert config.active == "Redline" and config.colours == BUILTIN["Redline"]
        # Settings saved before any of this existed: the default, automatically.
        other.drawer.restore({})
        assert config.mode == "automatic" and config.colours == BUILTIN[DEFAULT]
    finally:
        other.close()
