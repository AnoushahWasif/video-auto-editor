import numpy as np
import pytest

from vidcut import detect
from vidcut.detect import Range
from vidcut.transcribe import Word


@pytest.mark.parametrize("text", [" um,", " Uh.", " UMM", " er", " hmm...", " Mm-hmm"])
def test_fillers_recognised(text):
    assert detect.is_filler(text) is (text.strip(" .,").lower() != "mm-hmm")


@pytest.mark.parametrize("text", [" umbrella", " the", " ahead", " her", " ", ""])
def test_ordinary_words_are_not_fillers(text):
    assert not detect.is_filler(text)


def test_filler_ranges_keep_the_transcript_times():
    words = [
        Word(0.0, 0.3, " So", 0.9),
        Word(0.35, 0.6, " um,", 0.42),
        Word(0.7, 1.0, " today", 0.95),
        Word(1.1, 1.2, " uh", 0.3),
    ]
    found = detect.fillers(words)
    assert [(r.start, r.end) for r in found] == [(0.35, 0.6), (1.1, 1.2)]
    assert found[0].kind == "filler"
    assert found[0].reason == '"um," (confidence 0.42)'


def test_zero_length_filler_is_skipped():
    assert detect.fillers([Word(1.0, 1.0, " um", 0.5)]) == []


LOUD, DIP = -10.0, -40.0


def db_frames(seconds, dips):
    """Loud speech throughout, with quiet dips at the given (start, end) times."""
    db = np.full(int(seconds / detect.FRAME), LOUD, dtype=np.float32)
    for start, end in dips:
        db[round(start / detect.FRAME) : round(end / detect.FRAME)] = DIP
    return db


def late(start, end):
    return Range(start, end, "filler", '"um" (confidence 0.80)')


def test_cut_moves_onto_the_dips_before_late_edges():
    # true filler 1.00-1.30 with dips around it; the transcript says 1.18-1.48
    db = db_frames(3.0, [(0.96, 1.00), (1.30, 1.34)])
    [r] = detect.filler_edges([late(1.18, 1.48)], db)
    assert r.kind == "filler"
    assert (r.start, r.end) == (pytest.approx(0.98), pytest.approx(1.32))
    assert r.reason.endswith("cut at quiet edges")


def test_no_dip_means_review_not_cut():
    db = db_frames(3.0, [(0.96, 1.00)])  # nothing near the end: runs into the next word
    [r] = detect.filler_edges([late(1.18, 1.48)], db)
    assert r.kind == "filler-review"
    assert (r.start, r.end) == (1.18, 1.48)
    assert "check by ear" in r.reason


def test_dip_after_the_edge_is_not_used():
    # the only quiet frames are after the transcript's edges, inside the next word's span
    db = db_frames(3.0, [(1.20, 1.24), (1.50, 1.54)])
    [r] = detect.filler_edges([late(1.18, 1.48)], db)
    assert r.kind == "filler-review"


def test_dip_is_relative_to_the_loudness_nearby():
    db = db_frames(3.0, [(0.96, 1.00), (1.30, 1.34)]) - 30  # a quiet speaker
    [r] = detect.filler_edges([late(1.18, 1.48)], db)
    assert r.kind == "filler"


def test_edges_too_close_together_go_to_review():
    db = db_frames(3.0, [(1.14, 1.18)])  # one dip serves as both edges
    [r] = detect.filler_edges([late(1.18, 1.20)], db)
    assert r.kind == "filler-review"


def test_other_ranges_pass_through():
    silence = Range(0.5, 1.5, "silence", "quiet")
    assert detect.filler_edges([silence], db_frames(3.0, [])) == [silence]


def test_filler_past_the_audio_goes_to_review():
    [r] = detect.filler_edges([late(5.0, 5.2)], db_frames(3.0, []))
    assert r.kind == "filler-review"
    assert r.reason.endswith("no audio to check")


def test_find_puts_silences_and_fillers_in_time_order():
    from clips import signal

    x = signal([("tone", 1.0), ("silence", 1.5), ("tone", 1.0), ("silence", 1.0), ("tone", 1.0)])
    words = [
        Word(0.0, 0.9, " Hello", 0.9),
        Word(2.9, 3.1, " um", 0.5),  # mid-tone: no dips within 0.25 s, so review
        Word(3.1, 3.4, " there", 0.9),
    ]
    found = detect.find(x, words)
    assert [r.kind for r in found] == ["silence", "filler-review", "silence"]
    assert found == sorted(found, key=lambda r: r.start)
