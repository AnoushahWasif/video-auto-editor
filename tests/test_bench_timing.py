import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))

import timing  # noqa: E402


def test_pairs_line_up_words_that_match_and_skip_the_rest():
    truth = ["So", "we", "tuned", "the", "rules", "today."]
    heard = [" so", " we", " tune", " the", " rules", " today", " uh"]
    assert timing.pair(truth, heard) == [(0, 0), (1, 1), (3, 3), (4, 4), (5, 5)]
    assert timing.pair([], heard) == [] and timing.pair(truth, []) == []


def db_track(loud_from: list[tuple[float, float]], seconds: float = 3.0) -> np.ndarray:
    db = np.full(int(seconds * 100), -80.0)
    for s, e in loud_from:
        db[int(s * 100) : int(e * 100)] = -10.0
    return db


def test_onset_is_the_first_loud_frame_after_the_bookmark():
    db = db_track([(1.05, 1.5)])
    assert timing.onset(db, 1.0, -35.0) == pytest.approx(1.05)


def test_no_onset_when_speech_runs_on_or_starts_too_late():
    db = db_track([(0.5, 1.5)])
    assert timing.onset(db, 1.0, -35.0) is None  # already loud: no quiet edge to measure
    assert timing.onset(db_track([(1.9, 2.0)]), 1.0, -35.0) is None  # beyond the search window
    assert timing.onset(db, 5.0, -35.0) is None  # past the end


def test_stats_in_milliseconds():
    s = timing.stats([0.1, 0.2, 0.3, -0.05])
    assert s["words"] == 4 and s["median_ms"] == 150 and s["late_over_100ms"] == 0.5
    assert timing.stats([]) == {"words": 0}
