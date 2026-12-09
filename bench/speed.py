"""Transcription speed, memory and word error rate on this machine.

    uv run python bench/speed.py                 # all models, writes reports/speed.json
    uv run python bench/speed.py --minutes 1     # quicker

Speech comes from the Windows built-in voice reading a fixed script, so the words are known.
A synthetic voice is clearer than a person talking, so the error rates here are a floor.
Each model runs in its own process, so its memory peak isn't mixed with another's.
"""

import argparse
import json
import platform
import random
import re
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))  # the speech helper lives with the tests

SENTENCES = [
    "Today we are looking at how a small team reviews access before every release.",
    "The first thing to check is who can still log in after they leave the company.",
    "Most of the problems we found were not clever attacks but forgotten accounts.",
    "A build that passes every test can still ship a secret in its history.",
    "We started by listing every system that holds customer data.",
    "Then we asked each owner to confirm who should have access and why.",
    "That took three weeks, which was longer than anyone expected.",
    "The slowest part was not the tooling but finding the right person to ask.",
    "Our scanner flagged two hundred findings, and most of them were noise.",
    "So we tuned the rules on last month's data and measured again.",
    "False alarms dropped by half, and nobody missed the ones we removed.",
    "Logging matters most when something has already gone wrong.",
    "If you cannot tell who changed a setting, you cannot tell if it was an attack.",
    "We keep every audit record for a year and test that we can read them back.",
    "Backups that have never been restored are only a hope.",
    "The next step is to rotate keys without taking the service down.",
    "We tried it on a Friday afternoon, which was a mistake.",
    "The rollback worked, but only because someone remembered the old password.",
    "Since then every change has a written plan and a way back.",
    "Let me show you the dashboard we use for this.",
    "On the left you can see open findings by team.",
    "On the right is the time it takes to close each one.",
    "Critical findings are closed in about four days on average.",
    "Low findings can sit for months, and that is a choice we made on purpose.",
    "Questions usually start with the cost, so let me answer that now.",
    "The whole setup runs on two small servers and costs less than lunch for the team.",
    "What it really costs is attention, a few hours every week.",
    "If I had to start again, I would write the threat model first.",
    "It would have saved us from building features nobody needed.",
    "Thank you for listening, and I am happy to take questions.",
]


def script(minutes: float, seed: int = 7) -> list[tuple[str, object]]:
    rng = random.Random(seed)
    parts: list[tuple[str, object]] = []
    seconds = 0.0
    while seconds < minutes * 60:
        for sentence in rng.sample(SENTENCES, len(SENTENCES)):
            pause = rng.choice([0.3, 0.6, 1.0, 2.5])
            parts += [("say", sentence), ("pause", pause)]
            seconds += len(sentence.split()) / 2.6 + pause  # about 155 words a minute
            if seconds >= minutes * 60:
                break
    return parts


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def wer(reference: list[str], hypothesis: list[str]) -> float:
    """Word error rate: (substitutions + deletions + insertions) / reference words."""
    prev = list(range(len(hypothesis) + 1))
    for i, r in enumerate(reference, 1):
        cur = [i] + [0] * len(hypothesis)
        for j, h in enumerate(hypothesis, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1] / len(reference)


def run_one(model: str, samples_path: Path, reference: str) -> dict:
    """Runs inside a fresh process."""
    from vidcut import audio
    from vidcut.transcribe import transcribe

    samples = audio.load(samples_path)
    started = time.perf_counter()
    t = transcribe(samples, model)
    took = time.perf_counter() - started
    info = psutil.Process().memory_info()
    peak = getattr(info, "peak_wset", None) or info.rss  # peak_wset is Windows only
    return {
        "model": model,
        "audio_seconds": round(t.duration, 1),
        "seconds": round(took, 1),
        "real_time_factor": round(took / t.duration, 3),
        "peak_memory_mb": round(peak / 2**20),
        "word_error_rate": round(wer(words(reference), words(t.text)), 3),
        "words": len(t.words),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=5.0)
    parser.add_argument("--models", nargs="+", default=["tiny", "base", "small"])
    parser.add_argument("--one", nargs=3, metavar=("MODEL", "SAMPLES", "REFERENCE"))
    args = parser.parse_args()

    if args.one:
        model, samples, reference = args.one
        print(json.dumps(run_one(model, Path(samples), Path(reference).read_text("utf-8"))))
        return

    from speech import speak

    from vidcut import audio

    work = ROOT / "work" / "bench"
    work.mkdir(parents=True, exist_ok=True)
    parts = script(args.minutes)
    reference = " ".join(str(v) for k, v in parts if k == "say")
    (work / "reference.txt").write_text(reference, encoding="utf-8")
    speak(work / "speech.wav", parts)
    audio.extract(work / "speech.wav", work / "speech.f32")

    vm = psutil.virtual_memory()
    results = []
    for model in args.models:
        out = subprocess.run(
            [
                sys.executable,
                __file__,
                "--one",
                model,
                str(work / "speech.f32"),
                str(work / "reference.txt"),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        row = json.loads(out.stdout.strip().splitlines()[-1])
        print(row)
        results.append(row)

    report = {
        "machine": {
            "cpu": platform.processor(),
            "logical_cores": psutil.cpu_count(),
            "ram_gb": round(vm.total / 2**30, 1),
            "ram_free_gb_at_start": round(vm.available / 2**30, 1),
            "os": platform.platform(terse=True),
        },
        "speech": "Windows voice (Microsoft Zira), fixed script, pauses 0.3 to 2.5 s",
        "settings": "faster-whisper int8 on CPU, word timestamps, VAD on, filler prompt",
        "results": results,
    }
    out_path = ROOT / "reports" / "speed.json"
    out_path.parent.mkdir(exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {out_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
