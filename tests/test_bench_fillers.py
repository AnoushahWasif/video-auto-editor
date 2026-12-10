import importlib.util
import itertools
import sys
from pathlib import Path

import numpy as np
import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))
_spec = importlib.util.spec_from_file_location("fillers_bench", BENCH / "fillers.py")
fb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fb)

LOUD = -10.0
QUIET = -80.0


def db_with_speech(spans, seconds=3.0):
    """Frame loudness that is loud inside the given spans and quiet elsewhere."""
    frames = int(seconds / 0.02)
    db = np.full(frames, QUIET, dtype=np.float32)
    for start, end in spans:
        db[int(round(start / 0.02)) : int(round(end / 0.02))] = LOUD
    return db


def test_overlap():
    assert fb.overlap((0, 1), (0.5, 2)) == 0.5
    assert fb.overlap((0, 1), (1, 2)) == 0
    assert fb.overlap((0, 3), (1, 2)) == 1


def test_perfect_cut():
    truth = [(1.0, 1.2)]
    db = db_with_speech([(0.5, 0.9), (1.0, 1.2), (1.3, 1.8)])
    s = fb.score(truth, [(1.0, 1.2)], db, -40)
    assert (s["recall"], s["precision"]) == (1.0, 1.0)
    assert s["left_in_ms_median"] == 0
    assert s["clipped_ms_median"] == 0
    assert s["start_error_ms_median"] == 0


def test_late_cut_leaves_filler_and_clips_the_next_word():
    truth = [(1.0, 1.2)]
    db = db_with_speech([(1.0, 1.2), (1.2, 1.6)])
    s = fb.score(truth, [(1.1, 1.3)], db, -40)
    assert s["left_in_ms_median"] == 100
    assert s["clipped_ms_median"] == 100
    assert s["start_error_ms_median"] == 100
    assert s["cuts_clipping_over_30ms"] == 1


def test_cut_into_silence_is_not_clipping():
    truth = [(1.0, 1.2)]
    db = db_with_speech([(1.0, 1.2)])
    s = fb.score(truth, [(0.8, 1.4)], db, -40)
    assert s["clipped_ms_median"] == 0


def test_missed_and_extra_cuts():
    truth = [(1.0, 1.2), (2.0, 2.2)]
    s = fb.score(truth, [(1.0, 1.2), (2.5, 2.6)], db_with_speech([]), -40)
    assert s["recall"] == 0.5
    assert s["precision"] == 0.5


def test_no_cuts():
    s = fb.score([(1.0, 1.2)], [], db_with_speech([]), -40)
    assert s["recall"] == 0
    assert s["precision"] is None


def test_script_never_puts_a_filler_after_a_pause():
    parts = fb.script(3.0)
    kinds = [k for k, _ in parts]
    assert "filler" in kinds
    assert ("pause", "filler") not in set(itertools.pairwise(kinds))


@pytest.mark.parametrize("minutes", [0.5, 2.0])
def test_script_is_repeatable(minutes):
    assert fb.script(minutes) == fb.script(minutes)
