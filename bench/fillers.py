"""How well filler words are found and cut, against their true times.

    uv run python bench/fillers.py                # writes reports/fillers.json
    uv run python bench/fillers.py --minutes 1

The Windows voice reads the speed benchmark's sentences with "um" and "uh" put inside them, and
SSML bookmarks give each filler's true start and end. A cut is then scored on:

- found: it overlaps a true filler (recall over true fillers, precision over cuts)
- left in: how much of the true filler the cut misses
- clipped: how much *other* speech the cut removes (loud frames outside the true filler)

A synthetic voice says "um" cleanly and on cue; people don't. These numbers are a best case.
"""

import argparse
import json
import random
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "bench"))

from speed import SENTENCES  # noqa: E402

CLIPPED_MS = 30  # removing more than this of real speech is audible


def script(minutes: float, seed: int = 11) -> list[tuple[str, object]]:
    """Sentences with a filler after a random word in about two of every three."""
    rng = random.Random(seed)
    parts: list[tuple[str, object]] = []
    seconds = 0.0
    while seconds < minutes * 60:
        for sentence in rng.sample(SENTENCES, len(SENTENCES)):
            words = sentence.split()
            if rng.random() < 0.67:
                at = rng.randint(1, len(words) - 2)
                parts += [
                    ("say", " ".join(words[:at])),
                    ("filler", rng.choice(["um", "uh"])),
                    ("say", " ".join(words[at:])),
                ]
            else:
                parts.append(("say", sentence))
            parts.append(("pause", rng.choice([0.3, 0.8])))
            seconds += len(words) / 2.6 + 1.2
            if seconds >= minutes * 60:
                break
    return parts


def overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def score(truth: list[tuple[float, float]], cuts: list[tuple[float, float]], db, line) -> dict:
    from vidcut.detect import FRAME

    matched = [c for c in cuts if any(overlap(c, t) > 0 for t in truth)]
    found = [t for t in truth if any(overlap(c, t) > 0 for c in cuts)]
    left_in, clipped, starts, ends = [], [], [], []
    for t in found:
        c = max(cuts, key=lambda c: overlap(c, t))
        left_in.append(t[1] - t[0] - overlap(c, t))
        starts.append(c[0] - t[0])
        ends.append(c[1] - t[1])
        # loud frames the cut removes that aren't the filler
        frames = range(int(c[0] / FRAME), int(np.ceil(c[1] / FRAME)))
        outside = [i for i in frames if not (t[0] <= i * FRAME < t[1]) and i < len(db)]
        clipped.append(sum(FRAME for i in outside if db[i] >= line))
    ms = [round(1000 * x) for x in clipped]
    return {
        "true_fillers": len(truth),
        "cuts": len(cuts),
        "recall": round(len(found) / len(truth), 3) if truth else None,
        "precision": round(len(matched) / len(cuts), 3) if cuts else None,
        "start_error_ms_median": round(1000 * float(np.median(starts))) if starts else None,
        "end_error_ms_median": round(1000 * float(np.median(ends))) if ends else None,
        "left_in_ms_median": round(1000 * float(np.median(left_in))) if left_in else None,
        "clipped_ms_median": int(np.median(ms)) if ms else None,
        f"cuts_clipping_over_{CLIPPED_MS}ms": sum(1 for m in ms if m > CLIPPED_MS),
    }


def run_one(model: str, samples_path: Path, truth_path: Path) -> dict:
    from vidcut import audio, detect
    from vidcut.transcribe import transcribe

    samples = audio.load(samples_path)
    truth = [tuple(t) for t in json.loads(truth_path.read_text("utf-8"))]
    t = transcribe(samples, model)
    db = detect.loudness(samples)
    line = detect.threshold(db)
    found = detect.fillers(t.words)
    edged = detect.filler_edges(found, db)
    auto = [(r.start, r.end) for r in edged if r.kind == "filler"]
    return {
        "model": model,
        "transcript_times": score(truth, [(r.start, r.end) for r in found], db, line),
        "audio_edges": {
            **score(truth, auto, db, line),
            "sent_to_review": sum(1 for r in edged if r.kind == "filler-review"),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=4.0)
    parser.add_argument("--models", nargs="+", default=["base", "small"])
    # dev (seed 11) is what the edge settings were chosen on; test (seed 23) is scored once
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--one", nargs=3, metavar=("MODEL", "SAMPLES", "TRUTH"))
    args = parser.parse_args()

    if args.one:
        model, samples, truth = args.one
        print(json.dumps(run_one(model, Path(samples), Path(truth))))
        return

    from speech import speak_marked

    from vidcut import audio

    work = ROOT / "work" / "bench"
    work.mkdir(parents=True, exist_ok=True)
    name = "fillers" if args.split == "dev" else "fillers-test"
    seed = 11 if args.split == "dev" else 23
    truth = speak_marked(work / f"{name}.wav", script(args.minutes, seed))
    (work / f"{name}-truth.json").write_text(json.dumps(truth), encoding="utf-8")
    audio.extract(work / f"{name}.wav", work / f"{name}.f32")

    results = []
    for model in args.models:
        out = subprocess.run(
            [
                sys.executable,
                __file__,
                "--one",
                model,
                str(work / f"{name}.f32"),
                str(work / f"{name}-truth.json"),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        row = json.loads(out.stdout.strip().splitlines()[-1])
        print(row)
        results.append(row)

    report = {
        "speech": "Windows voice (Microsoft Zira), speed-benchmark sentences with um/uh inside",
        "truth": "SSML bookmarks around each filler",
        "split": args.split,
        "seed": seed,
        "audio_seconds": round(len(audio.load(work / f"{name}.f32")) / 16000, 1),
        "results": results,
    }
    out_path = ROOT / "reports" / ("fillers.json" if args.split == "dev" else "fillers-test.json")
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {out_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
