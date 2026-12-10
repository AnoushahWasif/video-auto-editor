import pytest

from vidcut import cutlist
from vidcut.cutlist import Cut, CutList, Source


def cl(*cuts, duration=10.0):
    return CutList(
        Source("t.mp4", "a" * 64, duration),
        False,
        tuple(
            Cut(f"silence-{i}", s, e, "silence", "r", action)
            for i, (s, e, action) in enumerate(cuts, 1)
        ),
    )


def test_no_cuts_keeps_everything():
    assert cutlist.segments(cl()) == [(0.0, 10.0)]


def test_one_cut_in_the_middle():
    assert cutlist.segments(cl((2.0, 3.0, "cut"))) == [(0.0, 2.0), (3.0, 10.0)]


def test_kept_cuts_are_ignored():
    assert cutlist.segments(cl((2.0, 3.0, "keep"))) == [(0.0, 10.0)]


def test_overlapping_and_touching_cuts_merge():
    c = cl((2.0, 3.0, "cut"), (2.5, 4.0, "cut"), (4.0, 5.0, "cut"))
    assert cutlist.segments(c) == [(0.0, 2.0), (5.0, 10.0)]


def test_cuts_out_of_order():
    assert cutlist.segments(cl((6.0, 7.0, "cut"), (1.0, 2.0, "cut"))) == [
        (0.0, 1.0),
        (2.0, 6.0),
        (7.0, 10.0),
    ]


def test_sliver_between_cuts_is_dropped():
    assert cutlist.segments(cl((2.0, 3.0, "cut"), (3.05, 4.0, "cut"))) == [(0.0, 2.0), (4.0, 10.0)]


def test_tiny_cut_is_ignored():
    assert cutlist.segments(cl((2.0, 2.05, "cut"))) == [(0.0, 10.0)]


def test_cuts_at_both_ends():
    assert cutlist.segments(cl((0.0, 1.0, "cut"), (9.0, 10.0, "cut"))) == [(1.0, 9.0)]


def test_sliver_at_the_edges_is_dropped():
    assert cutlist.segments(cl((0.05, 1.0, "cut"), (9.0, 9.95, "cut"))) == [(1.0, 9.0)]


def test_everything_cut():
    assert cutlist.segments(cl((0.0, 10.0, "cut"))) == []


def test_summary():
    s = cutlist.summary(cl((2.0, 3.0, "cut"), (5.0, 5.5, "cut")))
    assert s == {"duration": 10.0, "kept": 8.5, "cut": 1.5, "joins": 2, "left_for_review": 0}


def test_summary_counts_fillers_left_for_review():
    c = CutList(
        Source("t.mp4", "a" * 64, 10.0),
        False,
        (Cut("filler-review-1", 1.0, 1.2, "filler-review", "r", "keep"),),
    )
    assert cutlist.summary(c)["left_for_review"] == 1


@pytest.mark.parametrize("seed", range(20))
def test_kept_plus_cut_is_the_whole(seed):
    import random

    rng = random.Random(seed)
    cuts = []
    for _ in range(rng.randint(0, 15)):
        s = rng.uniform(0, 9.9)
        cuts.append((s, min(s + rng.uniform(0.01, 2.0), 10.0), rng.choice(["cut", "keep"])))
    keep = cutlist.segments(cl(*cuts))
    assert all(e - s >= cutlist.MIN_PIECE for s, e in keep)
    assert all(a[1] < b[0] for a, b in zip(keep, keep[1:], strict=False))
    for s, e, action in cuts:
        if action == "cut" and e - s >= cutlist.MIN_PIECE:
            assert not any(ks < e and s < ke for ks, ke in keep), (s, e, keep)
