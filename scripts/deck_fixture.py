"""Make the generated workload the Steam Deck benchmarks replay: a 52 second synthetic band
that moves through quiet, building, dense and sudden changes, analysed into a session.

    python scripts/deck_fixture.py OUT_FOLDER

Writes ``OUT_FOLDER/deck_band.wav`` and analyses it with ``gmv file`` into
``OUT_FOLDER/sessions/<session>``; prints that session's path, which is what
``benchmark_ui.py --session`` and ``benchmark_deck.py --session`` take. Generated sound only:
nothing is captured, and the session holds analysis messages, never audio. The same script
gives the same audio (fixed seeds), so runs on different days replay the same workload.

Sections (seconds): 0-6 quiet (a pad and a voice), 6-12 building (kick and bass join),
12-20 driving (the whole band), 20-34 dense and loud (sixteenth-note hats, double kicks),
34-39 quiet again at once, 39-52 dense and loud again at once. A 44 second benchmark run
(the first four seconds unmeasured) therefore sees every kind of passage and both sudden
changes.
"""

import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

import synth_instruments as synth  # noqa: E402

SECONDS = 52.0
BEAT = 60 / 150  # 150 beats a minute


def beats(start, stop, step=1.0, offset=0.0):
    return list(np.arange(start + offset * BEAT, stop - 0.05, step * BEAT))


def band():
    quiet = [(0.0, 6.0), (34.0, 39.0)]
    dense = [(20.0, 34.0), (39.0, SECONDS)]
    kicks = beats(6, 12, 2) + beats(12, 20)
    snares = beats(12, 20, 2, offset=1)
    hats = beats(12, 20, 0.5)
    for start, stop in dense:
        kicks += beats(start, stop) + beats(start, stop, 2, offset=0.75)
        snares += beats(start, stop, 2, offset=1) + beats(start, stop, 4, offset=3.5)
        hats += beats(start, stop, 0.25)
    notes = [(t, 40 + (index // 8 % 4) * 3, BEAT * 0.9) for index, t in enumerate(beats(6, 34))]
    notes += [(t, 43 + (index // 8 % 3) * 2, BEAT * 0.9) for index, t in enumerate(beats(39, SECONDS))]
    phrases = [(0.5, 2.5, 60, 64), (3.2, 2.6, 64, 59), (12.5, 3.0, 62, 67), (16.0, 3.5, 67, 62)]
    phrases += [(20.5 + 3.4 * n, 3.0, 64 + n % 3 * 3, 69 - n % 2 * 4) for n in range(4)]
    phrases += [(34.5, 4.0, 60, 62), (39.5, 4.5, 67, 72), (45.0, 4.5, 72, 65)]
    sound = synth.pad(SECONDS, level=0.1)
    sound = sound + synth.kick(SECONDS, sorted(kicks), level=0.55)
    sound = sound + synth.snare(SECONDS, sorted(snares), level=0.4)
    sound = sound + synth.hat(SECONDS, sorted(hats), level=0.2)
    sound = sound + synth.bass(SECONDS, notes, level=0.35)
    sound = sound + synth.voice(SECONDS, phrases, level=0.25)
    t = np.arange(len(sound)) / synth.RATE
    gain = np.full(len(sound), 0.55)
    for start, stop in quiet:
        gain[(t >= start) & (t < stop)] = 0.3
    for start, stop in dense:
        gain[(t >= start) & (t < stop)] = 1.0
    ramp = (t >= 6) & (t < 12)  # building
    gain[ramp] = 0.3 + 0.25 * (t[ramp] - 6) / 6
    sound = sound * gain[:, None]
    return (0.89 * sound / np.abs(sound).max()).astype(np.float32)


def main():
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "deck_fixture").resolve()
    sessions = folder / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    wav = folder / "deck_band.wav"
    soundfile.write(wav, band(), synth.RATE, subtype="FLOAT")
    before = set(sessions.iterdir())
    # At playing speed: a replay gives the messages back as far apart as they were published,
    # so a session analysed as fast as the machine can would replay its 52 seconds in five
    # and leave the benchmark looking at an idle picture.
    print(f"analysing {wav} at playing speed (about a minute) ...", file=sys.stderr, flush=True)
    done = subprocess.run(
        [sys.executable, "-m", "gmv.cli", "file", str(wav), "--realtime", "--sessions", str(sessions)],
        capture_output=True, text=True,
    )  # fmt: skip
    made = sorted(set(sessions.iterdir()) - before)
    if done.returncode or not made:
        sys.stderr.write(done.stdout[-2000:] + done.stderr[-2000:])
        raise SystemExit("the analysis did not leave a session")
    print(made[-1])


if __name__ == "__main__":
    main()
