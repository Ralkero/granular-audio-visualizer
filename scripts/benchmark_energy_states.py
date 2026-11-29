"""What the energy states cost, and what they look like. Generated frames only: a stand-in
measurement, not live playback.

For each renderer it draws the same generated moment with character-responsive visuals off,
then held in the Calm and in the Explosive state, and reports the time per frame; it draws a
whole change of state (Calm to Explosive and back, a frame at a time) and reports the slowest
frame, which is where pictures kept per colour are made anew; it steps the energy states
through a minute of frames for their own cost; and it watches memory over many changes of
state. Radiant's shaders are measured on the graphics card without a window.

* ``--shots DIR`` writes a PNG of every renderer in each of the five states (an onset still
  ringing, so the waves show), and of the plain picture.
* The QPainter renderers run offscreen. The graphics-card part needs a real Qt platform:
  ``QT_QPA_PLATFORM=wayland python scripts/benchmark_energy_states.py --gpu-only``.

    python scripts/benchmark_energy_states.py [--frames 100] [--shots DIR] [--json OUT]
"""

import argparse
import json
import os
import sys
import tracemalloc
from dataclasses import replace
from pathlib import Path
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))  # the generated band
sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark_character_visuals import INTENSE, KEYS, MODES, stats, view  # noqa: E402

NAMES = ("calm", "building", "driving", "intense", "explosive")


def settled(index):
    from gmv.visualizer.energy import EnergyStates

    energy = EnergyStates()
    energy.state, energy.presence = index, 1.0
    energy.weights = [1.0 if at == index else 0.0 for at in range(5)]
    energy.energy = (0.1, 0.3, 0.5, 0.66, 0.9)[index]
    return energy


def character():
    """A rough, forceful, dense character, fully known: the heavy end of what music gives."""
    from gmv.visualizer.character import CharacterResponse

    found = CharacterResponse()
    found.presence = 1.0
    found.values.update(force=0.85, brightness=0.65, roughness=0.8, density=0.85, regularity=0.5, pace=0.7)
    return found


def hold(window, index, strength=1.0):
    """The canvas drawing the present moment as it is in one state, an onset still ringing."""
    canvas = window.canvas
    canvas._drawn_response = character().respond(
        canvas.base_response, strength, window.state.musical.value, settled(index), canvas.colour_config
    )
    canvas.rings[:] = [[0.18, 1.0, False], [0.45, 0.7, False]]
    canvas.flash, canvas.pulse, canvas.strobe = 0.7, 0.5, 0.0


def timed(window, frames):
    window.grab()
    times = []
    for _ in range(frames):
        start = perf_counter()
        picture = window.grab()
        times.append((perf_counter() - start) * 1e3)
    return times, picture


def painters(frames, shots):
    from gmv.visualizer.energy import EnergyStates
    from gmv.visualizer.response import BASELINE

    report = {}
    for title, mode, theme in MODES:
        window = view(mode, theme, (1280, 720), INTENSE)
        canvas = window.canvas
        slug = title.lower().replace(" ", "-").replace("(", "").replace(")", "")
        canvas._drawn_response = BASELINE
        row = {"off": stats(timed(window, frames)[0])}
        if shots:
            window.grab().save(str(Path(shots) / f"{slug}-off.png"))
        for index, name in enumerate(NAMES):
            hold(window, index)
            times, picture = timed(window, frames if name in ("calm", "explosive") else 2)
            if name in ("calm", "explosive"):
                row[name] = stats(times)
            if shots:
                picture.save(str(Path(shots) / f"{slug}-{index + 1}-{name}.png"))
        # A whole change of state, a frame (1/60 s) at a time: Calm to Explosive and back.
        energy, worst = EnergyStates(), 0.0
        energy.presence = 1.0
        for target in (4, 0, 2, 4, 1, 3, 0):
            energy._change(target)
            for _ in range(30):
                for index in range(5):
                    goal = 1.0 if index == energy.state else 0.0
                    energy.weights[index] += (goal - energy.weights[index]) * 0.22
                canvas._drawn_response = character().respond(
                    canvas.base_response, 1.0, 0.8, energy, canvas.colour_config
                )
                start = perf_counter()
                window.grab()
                worst = max(worst, (perf_counter() - start) * 1e3)
        row["slowest_frame_in_a_change_ms"] = round(worst, 2)
        report[title] = row
        window.close()
    return report


def own_cost():
    """What the energy states cost per analysis frame, and the response per drawn frame."""
    from test_character import sound

    from gmv.visualizer.colours import ColourConfig
    from gmv.visualizer.energy import EnergyStates
    from gmv.visualizer.intensity import MusicalIntensity
    from gmv.visualizer.response import BASELINE

    frames = [sound(index * 0.02, level=-30.0 + 20.0 * ((index // 150) % 2)) for index in range(3000)]
    musical, energy = MusicalIntensity(), EnergyStates()
    for frame in frames:
        musical.step(frame)
    start = perf_counter()
    for frame in frames:
        energy.step(frame, musical)
    step = (perf_counter() - start) / len(frames)
    found, config = character(), ColourConfig()
    start = perf_counter()
    for _ in range(2000):
        found.respond(BASELINE, 1.0, 0.8, energy, config)
    respond = (perf_counter() - start) / 2000
    return {"energy_us_per_analysis_frame": round(step * 1e6, 1), "respond_us_per_drawn_frame": round(respond * 1e6, 1)}


def memory():
    """Python memory over many changes of state and of colour: it must level off."""
    from gmv.visualizer.energy import EnergyStates

    window = view("radial", "classic", (1280, 720), INTENSE)
    canvas, config = window.canvas, window.canvas.colour_config
    energy = EnergyStates()
    energy.presence = 1.0

    def churn(rounds):
        for count in range(rounds):
            energy._change(count % 5)
            for step in range(6):
                for index in range(5):
                    goal = 1.0 if index == energy.state else 0.0
                    energy.weights[index] += (goal - energy.weights[index]) * 0.4
                if step == 0 and count % 7 == 0:
                    config.set("spectrum", "primary", count % 5, f"#{(count * 2654435761) % 0xFFFFFF:06x}")
                canvas._drawn_response = character().respond(canvas.base_response, 1.0, 0.8, energy, config)
                window.grab()

    churn(60)
    tracemalloc.start()
    before = tracemalloc.take_snapshot()
    churn(300)
    first = sum(stat.size_diff for stat in tracemalloc.take_snapshot().compare_to(before, "filename"))
    churn(300)
    second = sum(stat.size_diff for stat in tracemalloc.take_snapshot().compare_to(before, "filename"))
    churn(600)
    third = sum(stat.size_diff for stat in tracemalloc.take_snapshot().compare_to(before, "filename"))
    tracemalloc.stop()
    window.close()
    return {"kib_after_300_changes": round(first / 1024, 1), "kib_after_600_changes": round(second / 1024, 1),
            "kib_after_1200_changes": round(third / 1024, 1),
            "glow_pictures_kept": len(canvas._glow_pictures)}  # fmt: skip


def gpu(shots=None):
    from plasma_gpu_probe import PLAYING, view_of
    from PySide6.QtGui import QGuiApplication

    from gmv.visualizer.character import state_palette
    from gmv.visualizer.colours import ColourConfig
    from gmv.visualizer.response import BASELINE
    from gmv.visualizer.themes import radiant_geometry as geometry
    from gmv.visualizer.themes.radiant_gpu import frame
    from gmv.visualizer.themes.radiant_gpu import scene as composition
    from gmv.visualizer.themes.radiant_gpu.offscreen import Offscreen
    from gmv.visualizer.themes.radiant_gpu.resources import ShaderError
    from gmv.visualizer.themes.radiant_palette import KEYS as ROLES
    from gmv.visualizer.themes.radiant_palette import RadiantPalette

    try:
        plasma = Offscreen()
    except ShaderError as error:
        return {"available": False, "reason": str(error)}
    palette, config = RadiantPalette(), ColourConfig()
    found = {"available": True, "platform": QGuiApplication.platformName(), "context": plasma.renderer.info}

    def values(size, response, intensity):
        lay = composition.layout(size[0] / 2, size[1] / 2, size[1] / 2 - 50, KEYS)
        colours = palette if response.colours is None else state_palette(palette, ROLES, response.colours)
        scene_view, spectrum = view_of(lay, geometry, level=intensity, intensity=intensity, flash=0.5, pulse=0.6,
                                       onsets=[(0.18, 1.0, 12.12), (0.45, 0.7, 11.85)])  # fmt: skip
        out = frame.values(lay, scene_view, colours, response, size=size, area=(0, size[1]), spectrum=spectrum,
                           instrument=lambda key: colours[key])  # fmt: skip
        for key in KEYS:
            out.update(PLAYING[key])
        return out

    def state(index):
        return character().respond(BASELINE, 1.0, 0.8, settled(index), config)

    for size in ((1280, 800), (1920, 1080), (2560, 1440)):
        for name, response in (("off", BASELINE), ("calm", state(0)), ("explosive", state(4))):
            told = values(size, response, 0.85)
            plasma.image(told, *size)
            start = perf_counter()
            for _ in range(20):
                plasma.image(told, *size)
            found[f"{size[0]}x{size[1]} {name} ms per frame with read-back"] = round((perf_counter() - start) * 50, 2)
    if shots:
        plasma.image(values((1280, 720), BASELINE, 0.85), 1280, 720).save(str(Path(shots) / "radiant-gpu-off.png"))
        for index, name in enumerate(NAMES):
            level = (0.25, 0.4, 0.6, 0.75, 0.9)[index]
            plasma.image(values((1280, 720), state(index), level), 1280, 720).save(
                str(Path(shots) / f"radiant-gpu-{index + 1}-{name}.png")
            )
        # One effect at a time, in the top state, to see what each does.
        still = dict(warp=0.0, shock=0.0, chroma=0.0, atmosphere=0.0, contrast=0.0)
        for name in still:
            only = replace(state(4), **(still | {name: 1.0}))
            plasma.image(values((1280, 720), only, 0.9), 1280, 720).save(str(Path(shots) / f"radiant-gpu-only-{name}.png"))
    plasma.close()
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--frames", type=int, default=100)
    parser.add_argument("--shots")
    parser.add_argument("--json")
    parser.add_argument("--gpu-only", action="store_true", help="Run only the graphics-card part (needs a real Qt platform)")
    args = parser.parse_args(argv)
    if args.shots:
        Path(args.shots).mkdir(parents=True, exist_ok=True)
    from PySide6.QtWidgets import QApplication

    application = QApplication.instance() or QApplication([])
    if args.gpu_only:
        report = {"radiant_gpu": gpu(args.shots)}
    else:
        report = {"painters_1280x720": painters(args.frames, args.shots), "own_cost": own_cost(), "memory": memory()}
    print(json.dumps(report, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    del application
    return 0


if __name__ == "__main__":
    sys.exit(main())
