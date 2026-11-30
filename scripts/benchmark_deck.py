"""The Steam Deck benchmark: every renderer replaying one session through the real window,
full screen, while the device itself is watched.

    python scripts/benchmark_deck.py --session SESSION --out results/baseline
    python scripts/benchmark_deck.py --session SESSION --out results/after --configs radiant_gpu,classic --fps 90,45,30

Each run is ``benchmark_ui.py`` in a process of its own (frame pacing, paint times, time on
the graphics card, memory), and while it runs this script reads, twice a second and without
any privilege: how busy the graphics chip is and its clock, the processor's and the chip's
temperature, the power the processor and graphics chip draw together (the driver's
"PPT" figure), the fan, the battery's rate when it is discharging, and the benchmark
process's CPU time. Nothing is changed on the system: no power profile, clock, governor or
refresh rate. Progress is printed as it goes; one JSON file per run and a ``summary.json``
are written to ``--out``, and a table at the end. The files hold no device names, serial
numbers, user names or anything about what was played: the workload is a session, which holds
analysis messages only (``deck_fixture.py`` makes a generated one).

Made for the Deck but not tied to it: figures a machine does not offer are left out.
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
ALL = "timeline,details,notes"
# name: benchmark_ui arguments. "full" is the heaviest picture the application can be asked for.
CONFIGS = {
    "bars": ["--mode", "bars"],
    "bars_character": ["--mode", "bars", "--character"],
    "classic": ["--mode", "radial", "--theme", "classic"],
    "classic_character": ["--mode", "radial", "--theme", "classic", "--character"],
    "radiant_gpu": ["--mode", "radial", "--theme", "radiant"],
    "radiant_gpu_character": ["--mode", "radial", "--theme", "radiant", "--character"],
    "radiant_gpu_full": ["--mode", "radial", "--theme", "radiant", "--character", "--strength", "2",
                         "--expressive", "--palette", "multicolor_energy", "--sections", ALL],  # fmt: skip
    "radiant_cpu": ["--mode", "radial", "--theme", "radiant", "--effects", "off"],
    "radiant_cpu_character": ["--mode", "radial", "--theme", "radiant", "--effects", "off", "--character"],
    "classic_full": ["--mode", "radial", "--theme", "classic", "--character", "--strength", "2",
                     "--expressive", "--sections", ALL],  # fmt: skip
}
DEFAULT = "bars,classic,radiant_gpu,radiant_gpu_character,radiant_gpu_full,radiant_cpu,classic_character,bars_character"


def read(path, scale=1.0):
    try:
        return float(Path(path).read_text().split()[0]) * scale
    except (OSError, ValueError, IndexError):
        return None


class Device:
    """Where this machine reports its state. Found once, by driver name."""

    def __init__(self):
        self.hwmon = {}
        for folder in Path("/sys/class/hwmon").glob("hwmon*"):
            try:
                self.hwmon.setdefault((folder / "name").read_text().strip(), folder)
            except OSError:
                pass
        cards = sorted(Path("/sys/class/drm").glob("card?/device/gpu_busy_percent"))
        self.busy = cards[0] if cards else None
        supplies = Path("/sys/class/power_supply")
        self.battery = next(iter(sorted(supplies.glob("BAT*"))), None)
        self.mains = [p / "online" for p in supplies.glob("*") if (p / "online").exists()]
        self.clocks = sorted(Path("/sys/devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_cur_freq"))
        psutil.cpu_percent(percpu=True)

    def sensor(self, driver, name, scale):
        folder = self.hwmon.get(driver)
        return read(folder / name, scale) if folder else None

    def sample(self):
        cores = psutil.cpu_percent(percpu=True)
        clocks = [v for v in (read(p, 1e-3) for p in self.clocks) if v is not None]
        found = {
            "gpu_busy_percent": read(self.busy) if self.busy else None,
            "gpu_clock_mhz": self.sensor("amdgpu", "freq1_input", 1e-6),
            "gpu_temp_c": self.sensor("amdgpu", "temp1_input", 1e-3),
            "soc_power_w": self.sensor("amdgpu", "power1_average", 1e-6) or self.sensor("amdgpu", "power1_input", 1e-6),
            "cpu_temp_c": self.sensor("k10temp", "temp1_input", 1e-3),
            "fan_rpm": self.sensor("steamdeck_hwmon", "fan1_input", 1.0),
            "cpu_clock_mhz": statistics.mean(clocks) if clocks else None,
            "system_cpu_percent_all_cores": sum(cores),
            "busiest_core_percent": max(cores) if cores else None,
        }
        if self.battery is not None and (read_text(self.battery / "status") or "").lower() == "discharging":
            power = read(self.battery / "power_now", 1e-6)
            if power is None:
                current, voltage = read(self.battery / "current_now", 1e-6), read(self.battery / "voltage_now", 1e-6)
                power = current * voltage if current is not None and voltage is not None else None
            found["battery_discharge_w"] = power
        return found

    def conditions(self):
        """What the run was made under. Nothing here identifies the machine or its owner."""
        cpu = Path("/sys/devices/system/cpu/cpu0/cpufreq")
        return {
            "on_mains": any(read(p) == 1 for p in self.mains) if self.mains else None,
            "battery_percent": read(self.battery / "capacity") if self.battery else None,
            "battery_status": read_text(self.battery / "status") if self.battery else None,
            "cpu_governor": read_text(cpu / "scaling_governor"),
            "energy_preference": read_text(cpu / "energy_performance_preference"),
            "soc_power_cap_w": self.sensor("amdgpu", "power1_cap", 1e-6),
            "memory_available_mib": round(psutil.virtual_memory().available / 2**20),
        }


def read_text(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def summarize(samples):
    report = {}
    for key in sorted({k for s in samples for k in s}):
        values = sorted(s[key] for s in samples if s.get(key) is not None)
        if values:
            report[key] = {
                "mean": round(statistics.mean(values), 2),
                "p95": round(values[min(len(values) - 1, int(len(values) * 0.95))], 2),
                "max": round(values[-1], 2),
            }
    return report


def family(process):
    try:
        return [process, *process.children(recursive=True)]
    except psutil.Error:
        return []


def run(name, extra, args, device, fps, repeat):
    label = f"{name}@{fps:g}" if fps else name
    command = [sys.executable, str(HERE / "benchmark_ui.py"), "--session", args.session, "--label", label,
               "--seconds", str(args.seconds), "--size", args.size, *CONFIGS[name], *extra]  # fmt: skip
    if "--sections" not in CONFIGS[name]:
        command += ["--sections", "timeline"]  # the application's default
    if args.screen:
        command += ["--screen", args.screen]
    if not args.windowed:
        command += ["--fullscreen"]
    if fps:
        command += ["--fps", str(fps)]
    environment = dict(os.environ)
    if args.src:
        environment["PYTHONPATH"] = args.src
    print(f"[{time.strftime('%H:%M:%S')}] {label} (run {repeat}) ...", flush=True)
    child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
    process = psutil.Process(child.pid)
    began, samples, seen = time.monotonic(), [], {}
    while child.poll() is None:
        time.sleep(0.5)
        sample = device.sample()
        cpu = rss = 0.0
        for member in family(process):
            try:
                tracked = seen.get(member.pid)
                if tracked is None:
                    tracked = seen[member.pid] = member
                    tracked.cpu_percent()
                else:
                    cpu += tracked.cpu_percent()
                rss += tracked.memory_info().rss
            except psutil.Error:
                pass
        sample["benchmark_cpu_percent_of_one_core"], sample["benchmark_rss_mib"] = cpu, rss / 2**20
        elapsed = time.monotonic() - began
        if elapsed > 5.0:  # the window's own figures leave out the first four seconds too
            samples.append(sample)
        if int(elapsed * 2) % 10 == 0:
            shown = "  ".join(
                f"{title} {sample[key]:.0f}{unit}"
                for title, key, unit in (("gpu", "gpu_busy_percent", "%"), ("clock", "gpu_clock_mhz", " MHz"),
                                         ("soc", "soc_power_w", " W"), ("chip", "gpu_temp_c", " C"),
                                         ("cpu", "benchmark_cpu_percent_of_one_core", "%"))  # fmt: skip
                if sample.get(key) is not None
            )
            print(f"    {elapsed:5.0f} s  {shown}", flush=True)
    out, err = child.communicate()
    try:
        result = json.loads(out[out.index("{") :])
    except ValueError:
        print(f"    FAILED (exit {child.returncode}): {err.strip()[-600:]}", flush=True)
        return {"label": label, "failed": True, "exit": child.returncode, "stderr": err.strip()[-2000:]}
    result["device"] = summarize(samples)
    result["config"], result["repeat"], result["requested_fps"] = name, repeat, fps or None
    return result


def line(result):
    if result.get("failed"):
        return f"{result['label']:<28} FAILED"
    timing, device = result.get("timings_ms") or {}, result.get("device") or {}
    interval, paint = timing.get("frame interval") or {}, timing.get("paint") or {}
    card = (result.get("card_ms") or {}).get("gpu") or {}
    over = result.get("frames_over") or {}

    def mean(key):
        return (device.get(key) or {}).get("mean", float("nan"))

    return (
        f"{result['label']:<28} {result['frames_per_second']:6.1f}/{result['target_fps']:<5.4g}"
        f" {interval.get('p50', 0):6.2f} {interval.get('p95', 0):6.2f} {interval.get('p99', 0):6.2f} {interval.get('max', 0):7.2f}"
        f" {over.get('33.33', 0):5}"
        f" {paint.get('p50', 0):6.2f} {paint.get('p95', 0):6.2f}"
        f" {card.get('p50', float('nan')):6.2f} {card.get('p95', float('nan')):6.2f}"
        f" {mean('gpu_busy_percent'):5.0f} {mean('gpu_clock_mhz'):6.0f} {mean('soc_power_w'):5.1f} {mean('gpu_temp_c'):5.0f}"
        f" {mean('benchmark_cpu_percent_of_one_core'):5.0f} {result['process_memory_mib']:5}"
    )


HEADER = (
    f"{'run':<28} {'fps/target':>12} {'int50':>6} {'int95':>6} {'int99':>6} {'intmax':>7} {'>33ms':>5}"
    f" {'pnt50':>6} {'pnt95':>6} {'card50':>6} {'card95':>6} {'gpu%':>5} {'gpuMHz':>6} {'socW':>5} {'chipC':>5} {'cpu%':>5} {'MiB':>5}"
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", required=True, help="a recorded session to replay (deck_fixture.py makes one)")
    parser.add_argument("--out", required=True, help="folder for the results")
    parser.add_argument("--configs", default=DEFAULT, help=f"comma list of: {', '.join(CONFIGS)}")
    parser.add_argument("--fps", default="0", help="comma list of frame rates; 0 is the window's own choice")
    parser.add_argument("--seconds", type=float, default=34, help="per run; the first 4 are not measured")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--screen", default="eDP", help="part of the display's name; '' for the primary one")
    parser.add_argument("--size", default="1280x800", help="window size when --windowed")
    parser.add_argument("--windowed", action="store_true")
    parser.add_argument("--src", default="", help="measure another checkout's src folder instead of this one")
    parser.add_argument("--pause", type=float, default=6, help="seconds between runs, for the device to settle")
    parser.add_argument("extra", nargs="*", help="after --: more benchmark_ui arguments for every run")
    args = parser.parse_args()
    names = [name for name in args.configs.split(",") if name]
    unknown = [name for name in names if name not in CONFIGS]
    if unknown:
        raise SystemExit(f"unknown configuration: {unknown}; known: {list(CONFIGS)}")
    rates = [float(rate) for rate in args.fps.split(",")]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    device = Device()
    total = len(names) * len(rates) * args.repeats
    print(f"{total} runs of {args.seconds:g} s, about {total * (args.seconds + args.pause + 3) / 60:.0f} minutes. "
          f"Leave the window alone while it runs.", flush=True)  # fmt: skip
    conditions = device.conditions()
    print(f"conditions: {conditions}", flush=True)
    time.sleep(2)
    idle = [device.sample() for _ in range(6) if not time.sleep(0.5)]
    results = []
    for repeat in range(1, args.repeats + 1):
        for name in names:
            for fps in rates:
                result = run(name, args.extra, args, device, fps, repeat)
                results.append(result)
                (out / f"{result['label'].replace('@', '_at_')}_run{repeat}.json").write_text(json.dumps(result, indent=1))
                print("    " + HEADER, flush=True)
                print("    " + line(result), flush=True)
                time.sleep(args.pause)
    summary = {"conditions": conditions, "device_before_the_runs": summarize(idle), "seconds_per_run": args.seconds,
               "source": "another checkout (--src)" if args.src else "this checkout", "runs": results}  # fmt: skip
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print("\n" + HEADER)
    for result in results:
        print(line(result))
    print(f"\nwritten to {out}/", flush=True)


if __name__ == "__main__":
    main()
