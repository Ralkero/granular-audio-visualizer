"""Measure the visualizer's own cost by replaying a recorded session through the real
window, on screen, at playing speed.

    python scripts/benchmark_ui.py --session PATH --mode radial --size 1440x900
    python scripts/benchmark_ui.py --session PATH --mode bars --sections timeline,details,notes

A session's ``messages.jsonl`` holds analysis messages only (never audio), so the same
workload can be measured before and after a change: message consumption, every part of the
paint, frame pacing. No capture and no analysis run here; for those see ``benchmark.py``
and ``benchmark_visualizer.py``. Prints one JSON object. The window opens on screen for the
duration of the run.
"""

import argparse
import json
import sys
import time

import psutil
from PySide6.QtCore import Qt, QTimer

from gmv.app.window import application
from gmv.visualizer.replay import ReplaySession
from gmv.visualizer.window import VisualizerWindow


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", required=True)
    parser.add_argument("--size", default="1440x900")
    parser.add_argument("--mode", default="radial", choices=("bars", "radial"))
    parser.add_argument("--seconds", type=float, default=36)
    parser.add_argument(
        "--sections", default="timeline,details,notes", help="comma list; '' for none"
    )
    parser.add_argument("--layers", default="vocals,guitar,bass,drums")
    parser.add_argument("--label", default="")
    parser.add_argument("--screen", default="", help="part of the name of the display to open on")
    parser.add_argument("--fps", type=float, default=0, help="0: the window's own choice")
    parser.add_argument(
        "--rings", default="live", choices=("live", "history"), help="radial instrument rings"
    )
    parser.add_argument("--expressive", action="store_true", help="Expressive Mode")
    parser.add_argument("--theme", default="classic", choices=("classic", "radiant"), help="radial theme")
    parser.add_argument("--palette", default="", help="a Radiant preset, e.g. multicolor_energy")
    parser.add_argument("--effects", default="auto", choices=("auto", "off"), help="Radiant: shaders or phase 1")
    parser.add_argument("--shot", default="", help="save a picture of the window here at the end")
    parser.add_argument("--shots", default="", help="folder: save a picture of the window every second")
    parser.add_argument("--hide-beats", action="store_true", help="beats not shown (no beat-driven effects)")
    parser.add_argument(
        "--neutral-background", action="store_true", help="no instrument-reactive glow"
    )
    parser.add_argument(
        "--plain-spectrum", action="store_true", help="do not colour the spectrum by intensity"
    )
    parser.add_argument("--fullscreen", action="store_true", help="full screen on the chosen display (its own size)")
    parser.add_argument("--character", action="store_true", help="character-responsive visuals (energy states) on")
    parser.add_argument("--strength", type=float, default=1.0, help="character strength, 0 to 2")
    parser.add_argument("--set", action="append", default=[], metavar="METHOD=VALUE",
                        help="call window.METHOD(VALUE) if this version has it, e.g. set_radiant_quality=balanced")
    args = parser.parse_args()
    app = application()
    session = ReplaySession(args.session)
    width, height = map(int, args.size.split("x"))
    window = VisualizerWindow()
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    place(app, window, args.screen, width, height, args.fullscreen)
    window.set_mode(args.mode)
    window.set_intensity_colour(not args.plain_spectrum)
    window.set_radial_rings(args.rings)
    window.set_expressive(args.expressive)
    window.set_radiant_effects(args.effects)
    window.set_radial_theme(args.theme)
    window.set_beats(not args.hide_beats)
    if args.palette:
        window.set_radiant_preset(args.palette)
    if hasattr(window, "set_character"):
        window.set_character(args.character)
        window.set_character_strength(args.strength)
    applied = {}
    for item in args.set:  # options newer than this script's fixed list; skipped where absent
        method, _, value = item.partition("=")
        applied[item] = hasattr(window, method)
        if applied[item]:
            getattr(window, method)(json.loads(value) if value[:1] in "0123456789-[{tfn" else value)
    window.set_reactive_background(not args.neutral_background)
    if args.fps and hasattr(window, "set_frame_rate"):
        window.set_frame_rate(args.fps)
    shown = {name for name in args.sections.split(",") if name}
    layers = {name for name in args.layers.split(",") if name}
    configure(window, shown, layers)
    window.attach(
        session.bus,
        source="Benchmark replay",
        activity_model=session.configuration.get("activity_model_path"),
        recognition_model=session.configuration.get("recognition_model_path"),
        instruments=session.configuration.get("instrument_analyzers") or (),
        band_edges=session.configuration.get("band_edges"),
    )
    window.showFullScreen() if args.fullscreen else window.show()
    session.start()
    process = psutil.Process()
    process.cpu_percent()
    began = time.perf_counter()
    warm = {"done": False}
    card = {"gpu": [], "submit": [], "last": None}

    def sample_card():  # Radiant's timer-query result, collected as it changes (not every frame is timed)
        report = window.renderer_report()
        if warm["done"] and report.get("backend") == "gpu" and report.get("gpu_ms") is not None:
            if (report["gpu_ms"], report["submit_ms"]) != card["last"]:
                card["last"] = (report["gpu_ms"], report["submit_ms"])
                card["gpu"].append(report["gpu_ms"])
                card["submit"].append(report["submit_ms"])

    sampler = QTimer()
    sampler.timeout.connect(sample_card)
    sampler.start(50)

    def settle():  # leave the first seconds (window creation, caches) out of the figures
        window.canvas.perf.size = 30000  # the whole run, at any frame rate
        window.canvas.perf.clear()
        process.cpu_percent()
        warm["done"], warm["at"], warm["painted"] = True, time.perf_counter(), window.canvas.painted

    def finish():
        if args.shot:  # what is on the display, effects layer included
            on_display(window).save(args.shot)
        elapsed = time.perf_counter() - warm.get("at", began)
        perf = window.canvas.perf.stats()
        intervals = perf.get("frame interval") or {}
        result = {
            "label": args.label,
            "options": applied,
            "character": args.character,
            "fullscreen": args.fullscreen,
            "platform": app.platformName(),
            "frame_rate": window.frame_rate_report() if hasattr(window, "frame_rate_report") else None,
            "renderer": window.renderer_report(),
            "card_ms": {
                name: {
                    "samples": len(values),
                    "p50": round(sorted(values)[len(values) // 2], 3),
                    "p95": round(sorted(values)[min(len(values) - 1, int(len(values) * 0.95))], 3),
                }
                for name, values in (("gpu", card["gpu"]), ("submit", card["submit"]))
                if values
            },
            "window": f"{window.width()}x{window.height()}",
            "device_pixel_ratio": window.devicePixelRatioF(),
            "mode": args.mode,
            "theme": args.theme if args.mode == "radial" else None,
            "sections": sorted(shown),
            "layers": sorted(layers),
            "measured_seconds": round(elapsed, 1),
            "target_fps": round(1 / window.frame_s, 2) if hasattr(window, "frame_s") else 60.0,
            "screen": f"{window.screen().size().width()}x{window.screen().size().height()} at {window.screen().refreshRate():.0f} Hz",
            "frames_over": {
                limit: int(
                    sum(
                        v > float(limit) for v in window.canvas.perf.series["frame interval"].values
                    )
                )
                for limit in ("16.67", "20", "25", "33.33")
            }
            if intervals
            else None,
            # How many frames took each whole number of milliseconds: shows whether a rate is
            # held evenly or is a mix of one, two and three refreshes of the display.
            "interval_histogram_ms": histogram(window.canvas.perf.series["frame interval"].values)
            if intervals
            else None,
            "frames_per_second": round(
                (window.canvas.painted - warm.get("painted", 0)) / elapsed, 1
            ),
            "frames_over_25ms": int(
                sum(v > 25 for v in window.canvas.perf.series["frame interval"].values)
            )
            if intervals
            else None,
            "timings_ms": {
                k: v
                for k, v in perf.items()
                if k != "counts" and k not in ("backlog", "messages per tick")
            },
            "backlog_messages": perf.get("backlog"),
            "messages_per_tick": perf.get("messages per tick"),
            "counts": perf["counts"] | strips(window),
            "messages_dropped_by_window": window.subscription.dropped
            if window.subscription
            else None,
            "process_cpu_percent_of_one_core": round(process.cpu_percent()),
            "process_memory_mib": round(process.memory_info().rss / 2**20),
            "replay_error": session.error,
        }
        window.close()
        session.stop()
        print(json.dumps(result, indent=1))
        app.quit()

    QTimer.singleShot(4000, settle)
    if args.shots:  # what is on the display, once a second, effects layer included
        from pathlib import Path

        folder = Path(args.shots)
        folder.mkdir(parents=True, exist_ok=True)
        for second in range(5, int(args.seconds)):
            QTimer.singleShot(second * 1000, lambda s=second: on_display(window).save(str(folder / f"t{s:03d}.png")))
    QTimer.singleShot(int(args.seconds * 1000), finish)
    return app.exec()


def histogram(values):
    counts = {}
    for value in values:
        counts[round(value)] = counts.get(round(value), 0) + 1
    return {str(key): counts[key] for key in sorted(counts)}


def on_display(window):
    """What the display shows where the window is, the graphics card's layer included. A grab
    of the window itself is not used: once Radiant's OpenGL view is in it, that returns the
    same stale picture every time on Windows, and ``QWidget.grab`` leaves the OpenGL layer
    black."""
    screen = window.screen()
    area, origin = window.frameGeometry(), screen.geometry()
    return screen.grabWindow(0, area.x() - origin.x(), area.y() - origin.y(), area.width(), area.height())


def place(app, window, name, width, height, fullscreen=False):
    """Put the window on the display whose name contains ``name`` (the primary one when
    empty), no larger than that display. Wayland does not let a program choose where a
    window goes, but it does let it choose the display of a full-screen one."""
    screen = next((s for s in app.screens() if name and name.lower() in s.name().lower()), None)
    if name and screen is None:
        raise SystemExit(f"No display named like {name!r}: {[s.name() for s in app.screens()]}")
    if fullscreen:
        window.winId()  # makes the native window, so that it can be given a display
        window.windowHandle().setScreen(screen or app.primaryScreen())
    area = (screen or app.primaryScreen()).geometry()
    window.setGeometry(area.x(), area.y(), min(width, area.width()), min(height, area.height()))


def configure(window, shown, layers):
    """Sections and layers, through whichever interface this version of the window has."""
    canvas = window.canvas
    for key in canvas.layers:
        window.set_layer(key, enabled=key in layers)
    if hasattr(window, "set_section"):
        for name in ("timeline", "details", "notes"):
            window.set_section(name, shown=name in shown)
        return
    # Before sections existed: rows and lanes were hidden one by one.
    from gmv.visualizer.lanes import KNOWN
    from gmv.visualizer.state import ROWS

    for key, _title in ROWS:
        window.set_shown(key, "timeline" in shown)
    for lane in KNOWN:
        window.set_shown(lane.key, "details" in shown)
    window.set_shown("notes", "notes" in shown)


def strips(window):
    canvas = window.canvas
    found = {}
    for name in ("lane_strip", "level_strip", "mark_strip", "note_strip"):
        strip = getattr(canvas, name, None)
        if strip is not None:
            found[f"{name} shifts"], found[f"{name} redraws"] = strip.shifts, strip.redraws
    for key, layer in canvas.layers.items():
        for attribute in ("strip", "sweep"):
            strip = getattr(layer, attribute, None)
            if strip is not None and hasattr(strip, "shifts"):
                found[f"layer {key} {attribute} shifts"] = strip.shifts
                found[f"layer {key} {attribute} redraws"] = strip.redraws
    return found


if __name__ == "__main__":
    sys.exit(main())
