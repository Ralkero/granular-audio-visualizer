"""Where Radiant's time on the graphics card goes: each pass alone, and all together.

    QT_QPA_PLATFORM=wayland python scripts/profile_radiant_passes.py [--size 1280x800] [--json OUT]

No window: frames are drawn into a buffer and finished (``glFinish``), nothing is read back.
For each of three moments (the plain picture; the Calm state; the Explosive state with
sixteen beats, onsets and bolts) it times the whole frame and then the frame with only one
scene pass drawn. A pass alone still pays for the bloom and the composite, so the row "post
only" (no scene pass) is what to take off each. Generated frames only: a stand-in
measurement of the shaders' cost, not of the application.

``--scales 1,0.7,0.5`` repeats the whole frame at other scene scales where this version of
the renderer has them, and ``--shots DIR`` saves each moment as a PNG for comparing pictures
before and after a change.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def moments(size):
    from benchmark_character_visuals import KEYS
    from benchmark_energy_states import character, settled
    from plasma_gpu_probe import PLAYING, view_of

    from gmv.visualizer.character import state_palette
    from gmv.visualizer.colours import ColourConfig
    from gmv.visualizer.response import BASELINE
    from gmv.visualizer.themes import radiant_geometry as geometry
    from gmv.visualizer.themes.radiant_gpu import frame
    from gmv.visualizer.themes.radiant_gpu import scene as composition
    from gmv.visualizer.themes.radiant_palette import KEYS as ROLES
    from gmv.visualizer.themes.radiant_palette import RadiantPalette

    palette, config = RadiantPalette(), ColourConfig()
    # The application's layout at this size: the header above, the timeline below.
    top, bottom = 56, size[1] - 150
    lay = composition.layout(size[0] / 2, (top + bottom) / 2, (bottom - top) / 2 - 24, KEYS)

    def values(response, intensity, beats, onsets, attacks):
        colours = palette if response.colours is None else state_palette(palette, ROLES, response.colours)
        scene_view, spectrum = view_of(lay, geometry, level=intensity, intensity=intensity, flash=0.5 * intensity,
                                       pulse=0.6 * intensity, onsets=onsets, attacks=attacks, beats=beats)  # fmt: skip
        out = frame.values(lay, scene_view, colours, response, size=size, area=(top, bottom), spectrum=spectrum,
                           instrument=lambda key: colours[key])  # fmt: skip
        for key in KEYS:
            out.update(PLAYING[key])
        return out

    def state(index):
        return character().respond(BASELINE, 1.0, 0.8, settled(index), config)

    many = [(0.05 + 0.11 * n, 1.0 - 0.04 * n) for n in range(16)]
    ringing = [(0.05 + 0.07 * n, 1.0 - 0.1 * n, 12.2 - 0.07 * n) for n in range(8)]
    struck = {key: (band, [(0.03 + 0.05 * n, 0.9, 12.2 - 0.05 * n) for n in range(3)]) for band, key in enumerate(KEYS)}
    return {
        "plain": values(BASELINE, 0.6, [(0.2, 0.8)], [(0.18, 1.0, 12.12)], {}),
        "calm": values(state(0), 0.25, [(0.4, 0.5)], [], {}),
        "explosive": values(state(4), 0.95, many, ringing, struck),
    }


def timed(plasma, values, size, only, frames):
    gl = plasma.context.functions()

    def draw():
        plasma.renderer.render(values, size[0], size[1], plasma.target.handle(), only)
        gl.glFinish()

    for _ in range(4):
        draw()
    times = []
    for _ in range(frames):
        start = perf_counter()
        draw()
        times.append((perf_counter() - start) * 1e3)
    return round(statistics.median(times), 2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", default="1280x800")
    parser.add_argument("--frames", type=int, default=30)
    parser.add_argument("--scales", default="")
    parser.add_argument("--shots", default="")
    parser.add_argument("--json", default="")
    args = parser.parse_args()
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication(sys.argv[:1])  # noqa: F841
    from gmv.visualizer.themes.radiant_gpu import SHADERS
    from gmv.visualizer.themes.radiant_gpu.offscreen import Offscreen

    size = tuple(map(int, args.size.split("x")))
    plasma = Offscreen()
    found = {"size": args.size, "context": plasma.renderer.info, "scene_scale": plasma.renderer.scale, "ms": {}}
    told = moments(size)
    for name, values in told.items():
        picture = plasma.image(values, *size)  # makes the target, and the buffers
        if args.shots:
            Path(args.shots).mkdir(parents=True, exist_ok=True)
            picture.save(str(Path(args.shots) / f"{name}-{args.size}.png"))
        row = {"whole frame": timed(plasma, values, size, None, args.frames),
               "post only": timed(plasma, values, size, (), args.frames)}  # fmt: skip
        for shader in SHADERS:
            row[shader] = timed(plasma, values, size, (shader,), args.frames)
        found["ms"][name] = row
        print(f"{name:<10} " + "  ".join(f"{key} {value:.2f}" for key, value in row.items()), flush=True)
    for scale in [float(s) for s in args.scales.split(",") if s]:
        plasma.renderer.scale = scale
        found["ms"][f"scale {scale:g}"] = {name: timed(plasma, values, size, None, args.frames) for name, values in told.items()}
        print(f"scale {scale:<5g} " + "  ".join(f"{k} {v:.2f}" for k, v in found["ms"][f"scale {scale:g}"].items()), flush=True)
    plasma.close()
    if args.json:
        Path(args.json).write_text(json.dumps(found, indent=1))


if __name__ == "__main__":
    main()
