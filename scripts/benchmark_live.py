"""The whole application path, measured: capture or a file at playing speed, analysis in
its own process, the messages over the pipe, and the real window drawing them.

    python scripts/benchmark_live.py --file AUDIO --theme radiant --fullscreen --screen eDP
    python scripts/benchmark_live.py --live --mode bars --seconds 60

``--file`` analyses an audio file at playing speed (nothing is played aloud): a stand-in for
playback that is the same every run. ``--live`` captures what the system is playing, as the
application does; what is measured then depends on what is playing. Nothing is saved either
way: no session log, no audio. Reports the window's frame pacing and paint times, the
analysis worker's own figures (analysis time per frame, capture blocks dropped, the capture
queue's high-water mark, the estimated time from capture to publication), messages dropped
anywhere on the way, and each process's CPU and memory. Prints one JSON object.

``--every SECONDS`` adds a sample at that interval (frames a second and late frames since
the last one, both processes' memory, the device's temperatures, power and fan) and prints
each as a line of progress: for a long run, to see whether anything grows or drifts.
"""

import argparse
import json
import statistics
import sys
import time

import psutil
from benchmark_deck import Device
from PySide6.QtCore import Qt, QTimer

from gmv import sources
from gmv.app.window import application
from gmv.models import AnalysisConfig
from gmv.remote import RemoteEngine
from gmv.sources.file import FileAudioSource
from gmv.visualizer.window import VisualizerWindow

WARM_S = 6.0  # the worker takes a couple of seconds to start; then the window settles


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--seconds", type=float, default=50)
    parser.add_argument("--mode", default="radial", choices=("bars", "radial"))
    parser.add_argument("--theme", default="classic", choices=("classic", "radiant"))
    parser.add_argument("--character", action="store_true")
    parser.add_argument("--fps", type=float, default=0)
    parser.add_argument("--size", default="1280x800")
    parser.add_argument("--screen", default="")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--label", default="")
    parser.add_argument("--every", type=float, default=0, help="seconds between samples; 0: none")
    parser.add_argument("--timings", type=int, default=120000,
                        help="frames of timings kept for the report; the window's own 1800 keeps this script's memory flat")  # fmt: skip
    args = parser.parse_args()
    if bool(args.file) == args.live:
        parser.error("give either --file PATH or --live")
    app = application()
    config = AnalysisConfig()
    if args.live:
        engine = RemoteEngine(sources.system_audio_source, (), None, config, logging=False)
    else:
        engine = RemoteEngine(FileAudioSource, (args.file,), {"realtime": True}, config, logging=False)
    window = VisualizerWindow()
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    screen = next((s for s in app.screens() if args.screen and args.screen.lower() in s.name().lower()), None)
    area = (screen or app.primaryScreen()).geometry()
    width, height = map(int, args.size.split("x"))
    window.setGeometry(area.x(), area.y(), min(width, area.width()), min(height, area.height()))
    if args.fullscreen:
        window.winId()
        window.windowHandle().setScreen(screen or app.primaryScreen())
    window.set_mode(args.mode)
    window.set_radial_theme(args.theme)
    window.set_character(args.character)
    if args.fps:
        window.set_frame_rate(args.fps)
    window.attach(engine.bus, source="Benchmark", instruments=config.instrument_analyzers, band_edges=config.band_edges)
    window.showFullScreen() if args.fullscreen else window.show()
    engine.start()
    gui = psutil.Process()
    warm, samples, device = {}, [], Device()
    sampler = QTimer()

    def sample():
        clock, painted = time.perf_counter(), window.canvas.painted
        frames = painted - warm["last painted"]
        recent = list(window.canvas.perf.series["frame interval"].values)[-frames:] if frames else []
        works = list(window.canvas.perf.series["frame work"].values)[-frames:] if frames and "frame work" in window.canvas.perf.series else []
        card = window.renderer_report() or {}
        found = {
            "at_s": round(clock - warm["at"]),
            "frames_per_second": round(frames / (clock - warm["last at"]), 1),
            "frames_over_33_ms": sum(1 for value in recent if value > 33.0),
            "longest_frame_interval_ms": round(max(recent), 1) if recent else None,
            "frame_rate": round(1.0 / window.frame_s, 1),
            "frame_work_ms_median": round(statistics.median(works), 1) if works else None,
            "card_ms": round(card["gpu_ms"], 1) if card.get("gpu_ms") else None,
            "window_memory_mib": round(gui.memory_info().rss / 2**20, 1),
            "analysis_memory_mib": None,
            "dropped_blocks": dict(engine.metrics()).get("dropped_blocks"),
            "messages_dropped": (window.subscription.dropped if window.subscription else 0) + engine.forwarder_dropped,
        }
        try:
            found["analysis_memory_mib"] = round(warm["worker"].memory_info().rss / 2**20, 1)
        except (psutil.Error, AttributeError):
            pass
        state = device.sample()
        found.update({key: round(state[key], 1) for key in ("gpu_temp_c", "cpu_temp_c", "soc_power_w", "fan_rpm", "gpu_busy_percent", "gpu_clock_mhz", "cpu_clock_mhz") if state.get(key) is not None})
        warm["last at"], warm["last painted"] = clock, painted
        samples.append(found)
        print("  ".join(f"{key} {value}" for key, value in found.items()), file=sys.stderr, flush=True)

    def settle():
        window.canvas.perf.size = args.timings
        window.canvas.perf.clear()
        gui.cpu_percent()
        warm["at"], warm["painted"] = time.perf_counter(), window.canvas.painted
        warm["last at"], warm["last painted"] = warm["at"], warm["painted"]
        if args.every:
            sampler.timeout.connect(sample)
            sampler.start(int(args.every * 1000))
        try:
            warm["worker"] = psutil.Process(engine.process_id)
            warm["worker"].cpu_percent()
        except (psutil.Error, TypeError):
            warm["worker"] = None

    def finish():
        sampler.stop()
        elapsed = time.perf_counter() - warm["at"]
        perf, metrics = window.canvas.perf.stats(), dict(engine.metrics())
        worker = warm.get("worker")
        try:
            worker_cpu, worker_rss = round(worker.cpu_percent()), round(worker.memory_info().rss / 2**20)
        except (psutil.Error, AttributeError):
            worker_cpu = worker_rss = None
        keep = ("frames", "events", "dropped_blocks", "dropped_audio_frames", "queue_high_water", "discontinuities",
                "dsp_ms", "instrument_analysis_ms", "queue_ms", "estimated_capture_center_to_publish_ms",
                "logger_dropped_messages", "native_dropped_packets")  # fmt: skip
        result = {
            "label": args.label,
            "source": "live system output" if args.live else "file at playing speed",
            "measured_seconds": round(elapsed, 1),
            "window": f"{window.width()}x{window.height()}",
            "screen": f"{window.screen().size().width()}x{window.screen().size().height()} at {window.screen().refreshRate():.0f} Hz",
            "mode": args.mode,
            "theme": args.theme if args.mode == "radial" else None,
            "character": args.character,
            "frame_rate": window.frame_rate_report(),
            "frames_per_second": round((window.canvas.painted - warm["painted"]) / elapsed, 1),
            "renderer": window.renderer_report(),
            "timings_ms": {k: v for k, v in perf.items() if k in ("frame interval", "paint", "tick", "consume", "frame work")},
            "backlog_messages": perf.get("backlog"),
            "analysis": {key: metrics.get(key) for key in keep},
            "engine_state": engine.state,
            "engine_error": str(engine.error) if engine.error else None,
            "messages_dropped_by_window": window.subscription.dropped if window.subscription else None,
            "messages_dropped_by_forwarder": engine.forwarder_dropped,
            "window_process_cpu_percent_of_one_core": round(gui.cpu_percent()),
            "window_process_memory_mib": round(gui.memory_info().rss / 2**20),
            "analysis_process_cpu_percent_of_one_core": worker_cpu,
            "analysis_process_memory_mib": worker_rss,
            "conditions": device.conditions(),
            "samples": samples,
        }
        window.close()
        engine.stop()
        engine.done.wait(10)
        print(json.dumps(result, indent=1, default=str))
        app.quit()

    QTimer.singleShot(int(WARM_S * 1000), settle)
    QTimer.singleShot(int((WARM_S + args.seconds) * 1000), finish)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
