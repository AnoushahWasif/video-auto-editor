"""How far Whisper's word start times are from the true ones.

    uv run python bench/timing.py                # writes reports/timing.json
    uv run python bench/timing.py --minutes 1

The Windows voice reads the speed benchmark's sentences with an SSML bookmark before every word.
Whisper transcribes the audio, its words are paired with the script's, and each pair gives a
lag: Whisper's start minus the true start (positive = Whisper is late).

Two kinds of "true start" are reported:
- bookmark: when the voice began the word. Not trusted for a word right after a pause, because
  the voice reports that bookmark at the pause's start; those words are left out.
- sound: the first loud 10 ms frame at or after the bookmark, which is what a listener hears and
  where a cut or a subtitle should line up. Words that run straight on from the previous word
  have no quiet edge, so this only counts words with a dip before them.

A synthetic voice is clean and evenly paced; people aren't. These are best-case numbers.
"""

import argparse
import difflib
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "bench"))

from speed import script as speed_script  # noqa: E402

RATE = 16000
FRAME = 160  # 10 ms
SEARCH = 0.4  # seconds after a bookmark to look for the sound starting
QUIET_BELOW = 25.0  # dB under the loudest frame counts as quiet


def norm(word: str) -> str:
    return re.sub(r"[^a-z0-9']", "", word.lower())


def pair(truth: list[str], heard: list[str]) -> list[tuple[int, int]]:
    """(truth index, heard index) for words that line up and are spelled the same."""
    a, b = [norm(w) for w in truth], [norm(w) for w in heard]
    out = []
    for block in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        out += [(block.a + k, block.b + k) for k in range(block.size) if a[block.a + k]]
    return out


def frame_db(samples: np.ndarray) -> np.ndarray:
    n = len(samples) // FRAME
    frames = samples[: n * FRAME].reshape(n, FRAME).astype(np.float64)
    return 10 * np.log10(np.mean(frames**2, axis=1) + 1e-12)


def onset(db: np.ndarray, t: float, line: float) -> float | None:
    """The first loud frame at or after t, if the word starts from quiet within SEARCH."""
    i = int(t * 100)
    end = min(i + int(SEARCH * 100), len(db))
    if i >= end or db[i] >= line:
        return None  # already loud at the bookmark: runs on from the last word
    for k in range(i, end):
        if db[k] >= line:
            return k / 100
    return None


def stats(lags: list[float]) -> dict:
    if not lags:
        return {"words": 0}
    x = np.array(lags) * 1000
    return {
        "words": len(lags),
        "median_ms": round(float(np.median(x))),
        "p10_ms": round(float(np.percentile(x, 10))),
        "p90_ms": round(float(np.percentile(x, 90))),
        "late_over_100ms": round(float(np.mean(x > 100)), 3),
    }


def run_one(model: str, samples_path: Path, truth_path: Path) -> dict:
    from vidcut import audio
    from vidcut.transcribe import transcribe

    samples = audio.load(samples_path)
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    heard = transcribe(samples, model).words
    pairs = pair([w for w, _, _ in truth], [w.text for w in heard])

    db = frame_db(samples)
    line = float(db.max()) - QUIET_BELOW
    by_mark, by_sound = [], []
    for ti, hi in pairs:
        _, mark, after_pause = truth[ti]
        if not after_pause:
            by_mark.append(heard[hi].start - mark)
        sound = onset(db, mark, line)
        if sound is not None and not after_pause:
            by_sound.append(heard[hi].start - sound)
    return {
        "model": model,
        "script_words": len(truth),
        "heard_words": len(heard),
        "paired": len(pairs),
        "start_vs_bookmark": stats(by_mark),
        "start_vs_sound": stats(by_sound),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=3.0)
    parser.add_argument("--models", nargs="+", default=["base", "small"])
    parser.add_argument("--one", nargs=3, metavar=("MODEL", "SAMPLES", "TRUTH"))
    args = parser.parse_args()

    if args.one:
        model, samples, truth = args.one
        print(json.dumps(run_one(model, Path(samples), Path(truth))))
        return

    from speech import speak_words

    from vidcut import audio

    work = ROOT / "work" / "bench"
    work.mkdir(parents=True, exist_ok=True)
    seed = 31
    truth = speak_words(work / "timing.wav", speed_script(args.minutes, seed))
    (work / "timing-truth.json").write_text(json.dumps(truth), encoding="utf-8")
    audio.extract(work / "timing.wav", work / "timing.f32")

    results = []
    for model in args.models:
        out = subprocess.run(
            [sys.executable, __file__, "--one", model,
             str(work / "timing.f32"), str(work / "timing-truth.json")],
            check=True, capture_output=True, text=True,
        )  # fmt: skip
        row = json.loads(out.stdout.strip().splitlines()[-1])
        print(row)
        results.append(row)

    report = {
        "speech": "Windows voice (Microsoft Zira), speed-benchmark sentences",
        "truth": "SSML bookmark before every word; sound = first loud 10 ms frame after it",
        "lag": "Whisper word start minus true start, positive = late",
        "seed": seed,
        "audio_seconds": round(len(audio.load(work / "timing.f32")) / RATE, 1),
        "results": results,
    }
    out_path = ROOT / "reports" / "timing.json"
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {out_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
