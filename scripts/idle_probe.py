"""What the visualizer costs when there is nothing to show: open with no session, playing,
minimised while playing, and asked to show again (a Wayland desktop leaves a window
minimised until its user brings it back, and each phase says whether it was shown).

    python scripts/idle_probe.py --session SESSION [--theme radiant] [--screen eDP]

For each phase (eight seconds, the first two not counted): this process's CPU as a share of
one core, how busy the graphics chip is, frames painted a second and timer ticks a second.
A replayed session stands in for playback, so nothing is captured. Prints one JSON object.
"""

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter

import psutil
from PySide6.QtCore import QTimer

from gmv.app.window import application
from gmv.visualizer.replay import ReplaySession
from gmv.visualizer.window import VisualizerWindow

PHASE_S, SKIP_S = 8.0, 2.0


def busy():
    for path in sorted(Path("/sys/class/drm").glob("card?/device/gpu_busy_percent")):
        try:
            return float(path.read_text())
        except (OSError, ValueError):
            pass
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", required=True)
    parser.add_argument("--theme", default="radiant", choices=("classic", "radiant"))
    parser.add_argument("--mode", default="radial", choices=("bars", "radial"))
    parser.add_argument("--screen", default="")
    args = parser.parse_args()
    app = application()
    window = VisualizerWindow()
    window.set_mode(args.mode)
    window.set_radial_theme(args.theme)
    screen = next((s for s in app.screens() if args.screen and args.screen.lower() in s.name().lower()), None)
    if screen is not None:  # Wayland lets a program choose the display of a full-screen window
        window.setGeometry(screen.geometry())
        window.winId()
        window.windowHandle().setScreen(screen)
    window.showFullScreen()
    session = ReplaySession(args.session)
    process = psutil.Process()
    ticks = {"count": 0}
    tick = window.tick

    def counted():
        ticks["count"] += 1
        tick()

    window.tick = counted
    report, samples, mark = {}, [], {}

    def begin():
        process.cpu_percent()
        samples.clear()
        mark.update(at=perf_counter(), painted=window.canvas.painted, ticks=ticks["count"])

    def end(name):
        seconds = perf_counter() - mark["at"]
        known = [value for value in samples if value is not None]
        report[name] = {
            "cpu_percent_of_one_core": round(process.cpu_percent(), 1),
            "gpu_busy_percent": round(sum(known) / len(known), 1) if known else None,
            "frames_painted_per_second": round((window.canvas.painted - mark["painted"]) / seconds, 1),
            "ticks_per_second": round((ticks["count"] - mark["ticks"]) / seconds, 1),
            "frame_rate": window.frame_rate_report(),
            # A Wayland desktop does not let a program bring its own minimised window back:
            # there the last phase stays unseen, and this says so.
            "shown_by_the_system": not window.out_of_sight(),
        }
        print(f"{name}: {report[name]}", file=sys.stderr, flush=True)

    sampler = QTimer()
    sampler.timeout.connect(lambda: samples.append(busy()))
    sampler.start(250)

    def play():
        window.attach(session.bus, source="Idle probe replay")
        session.start()

    steps = [
        ("open, no session", lambda: None),
        ("playing", play),
        ("playing, minimised", window.showMinimized),
        ("playing, asked to show again", window.showFullScreen),
    ]
    for index, (name, action) in enumerate(steps):
        start = int(index * PHASE_S * 1000)
        QTimer.singleShot(start, action)
        QTimer.singleShot(start + int(SKIP_S * 1000), begin)
        QTimer.singleShot(start + int(PHASE_S * 1000) - 20, lambda name=name: end(name))

    def finish():
        report["messages_dropped_by_window"] = window.subscription.dropped if window.subscription else None
        report["counts"] = window.canvas.perf.stats()["counts"]
        window.close()
        session.stop()
        print(json.dumps(report, indent=1))
        app.quit()

    QTimer.singleShot(int(len(steps) * PHASE_S * 1000) + 200, finish)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
