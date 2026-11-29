"""What character-responsive visuals cost, on and off, and pictures of the difference (Phase C).

Generated frames only (the band the tests play: no recording, no music file).

* **QPainter renderers** (Spectrum bars, Classic, the reduced Radiant), offscreen: the same
  moment of an intense passage is drawn again and again with the character off and on, and
  the time per frame is reported, with what the character's own work costs per analysis frame.
* **Radiant on the graphics card**: the shaders are run without a window at two sizes with the
  character at rest and fully applied (read-back included in both).
* ``--shots DIR`` writes PNGs of each renderer without and with the character, for an intense
  and a calm moment.

Usage::

    python scripts/benchmark_character_visuals.py [--frames 120] [--shots DIR] [--json OUT]
"""

import argparse
import json
import os
import statistics
import sys
from dataclasses import replace
from pathlib import Path
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))  # the generated band


MODES = (("Spectrum bars", "bars", "classic"), ("Classic", "radial", "classic"), ("Radiant (QPainter)", "radial", "radiant"))
INTENSE = dict(level=-9.0, spectral_flux=0.24, rhythmic_density=5.0, spectral_centroid_hz=2600.0)
CALM = dict(level=-30.0, spectral_flux=0.05, rhythmic_density=0.6, spectral_centroid_hz=350.0)
KEYS = ("vocals", "guitar", "bass", "drums")


def view(mode, theme, size, sound):
    from test_character_renderers import play

    from gmv.visualizer.window import VisualizerWindow

    window = VisualizerWindow()
    window.timer.stop()
    window.resize(*size)
    window.set_mode(mode)
    window.set_radial_theme(theme)
    play(window, **sound)
    return window


def draw(window, enabled, frames, musical=None):
    """Draw the same moment ``frames`` times; returns (ms per frame, the last picture)."""
    window.set_character(enabled)
    canvas, clock = window.canvas, window.state.last_arrival
    if musical is not None:
        window.state.musical.value = musical
    canvas.advance(1 / 60, clock)
    window.grab()
    times = []
    for _ in range(frames):
        start = perf_counter()
        canvas.advance(1 / 60, clock)
        picture = window.grab()
        times.append((perf_counter() - start) * 1e3)
    return times, picture


def stats(times):
    ordered = sorted(times)
    return {"mean_ms": round(statistics.mean(times), 2), "p95_ms": round(ordered[int(len(ordered) * 0.95)], 2)}


def tracker_cost():
    """What the character's own work costs per analysis frame (the tracker and its readings)."""
    from test_character_live import stream

    from gmv.visualizer.character import CharacterResponse

    messages = stream(60.0)
    response = CharacterResponse()
    start = perf_counter()
    for message in messages:
        response.consume(message)
    spent = perf_counter() - start
    frames = sum(1 for m in messages if type(m).__name__ == "FeatureFrame")
    start = perf_counter()
    for _ in range(2000):
        response.respond(__import__("gmv.visualizer.response", fromlist=["BASELINE"]).BASELINE, 1.0, 0.8)
    return {"us_per_analysis_frame": round(spent / frames * 1e6, 1),
            "respond_us_per_drawn_frame": round((perf_counter() - start) / 2000 * 1e6, 1)}  # fmt: skip


def gpu(shots=None):
    from PySide6.QtGui import QGuiApplication

    from gmv.visualizer.character import CharacterResponse, toned_palette
    from gmv.visualizer.response import BASELINE
    from gmv.visualizer.themes import radiant_geometry as geometry
    from gmv.visualizer.themes.radiant_gpu import frame
    from gmv.visualizer.themes.radiant_gpu import scene as composition
    from gmv.visualizer.themes.radiant_gpu.offscreen import Offscreen
    from gmv.visualizer.themes.radiant_gpu.resources import ShaderError
    from gmv.visualizer.themes.radiant_palette import KEYS as ROLES
    from gmv.visualizer.themes.radiant_palette import RadiantPalette
    from plasma_gpu_probe import PLAYING, view_of

    try:
        plasma = Offscreen()
    except ShaderError as error:
        return {"available": False, "reason": str(error)}
    palette = RadiantPalette()
    character = CharacterResponse()
    character.presence = 1.0
    character.values.update(force=0.9, brightness=0.7, roughness=0.85, density=0.9, regularity=0.6, pace=0.7)
    character.tone = 0.8
    shaped = character.respond(BASELINE, 1.0, 0.95)
    found = {"available": True, "platform": QGuiApplication.platformName(), "context": plasma.renderer.info}

    def values(size, response, intensity=0.85):
        lay = composition.layout(size[0] / 2, size[1] / 2, size[1] / 2 - 50, KEYS)
        colours = toned_palette(palette, ROLES, response)
        scene_view, spectrum = view_of(lay, geometry, level=intensity, intensity=intensity, flash=0.5, pulse=0.6,
                                       onsets=[(0.05, 0.9, 12.25)])  # fmt: skip
        out = frame.values(lay, scene_view, colours, response, size=size, area=(0, size[1]), spectrum=spectrum,
                           instrument=lambda key: colours[key])  # fmt: skip
        for key in KEYS:
            out.update(PLAYING[key])
        return out

    for size in ((1920, 1080), (2560, 1440)):
        for name, response in (("off", BASELINE), ("on", shaped)):
            told = values(size, response)
            plasma.image(told, *size)
            start = perf_counter()
            for _ in range(20):
                plasma.image(told, *size)
            found[f"{size[0]}x{size[1]} {name} ms per frame with read-back"] = round((perf_counter() - start) * 50, 2)
    if shots:
        for name, response in (("off", BASELINE), ("on", shaped)):
            plasma.image(values((1280, 720), response), 1280, 720).save(str(Path(shots) / f"radiant-gpu-intense-{name}.png"))
        calm = replace(character.respond(BASELINE, 1.0, 0.1))
        plasma.image(values((1280, 720), calm, 0.2), 1280, 720).save(str(Path(shots) / "radiant-gpu-calm-on.png"))
        plasma.image(values((1280, 720), BASELINE, 0.2), 1280, 720).save(str(Path(shots) / "radiant-gpu-calm-off.png"))
    plasma.close()
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--frames", type=int, default=120)
    parser.add_argument("--shots")
    parser.add_argument("--json")
    parser.add_argument("--gpu-only", action="store_true", help="Run only the graphics-card part (needs a real Qt platform)")
    args = parser.parse_args(argv)
    if args.shots:
        Path(args.shots).mkdir(parents=True, exist_ok=True)
    if args.gpu_only:
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication(sys.argv[:1])  # noqa: F841
        report = {"radiant_gpu": gpu(args.shots)}
        print(json.dumps(report, indent=1))
        if args.json:
            Path(args.json).write_text(json.dumps(report, indent=1), encoding="utf-8")
        return 0
    from gmv.app.window import application

    app = application()  # noqa: F841
    report = {"size": "1280x720", "frames": args.frames, "renderers": {}, "character": tracker_cost()}
    for title, mode, theme in MODES:
        window = view(mode, theme, (1280, 720), INTENSE)
        off, plain = draw(window, False, args.frames, musical=0.95)
        on, shaped = draw(window, True, args.frames, musical=0.95)
        report["renderers"][title] = {"off": stats(off), "on": stats(on)}
        print(title, report["renderers"][title], flush=True)
        if args.shots:
            slug = title.lower().replace(" ", "-").replace("(", "").replace(")", "")
            plain.save(str(Path(args.shots) / f"{slug}-intense-off.png"))
            shaped.save(str(Path(args.shots) / f"{slug}-intense-on.png"))
            calm = view(mode, theme, (1280, 720), CALM)
            draw(calm, False, 1, musical=0.1)[1].save(str(Path(args.shots) / f"{slug}-calm-off.png"))
            draw(calm, True, 1, musical=0.1)[1].save(str(Path(args.shots) / f"{slug}-calm-on.png"))
            calm.close()
        window.close()
    print(json.dumps(report["character"]), flush=True)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
