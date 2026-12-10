import numpy as np
import pytest
from clips import signal

from vidcut import detect
from vidcut.detect import Range
from vidcut.transcribe import Word


def noisy(parts, noise_db=-55.0, seed=1):
    """The clip plus steady background noise at noise_db, like a quiet room."""
    x = signal(parts)
    rng = np.random.default_rng(seed)
    amplitude = 10 ** (noise_db / 20) * np.sqrt(3)  # uniform noise with that RMS
    return (x + rng.uniform(-amplitude, amplitude, len(x))).astype(np.float32)


def test_loudness_of_known_levels():
    db = detect.loudness(signal([("tone", 0.2), ("silence", 0.2)]))
    assert len(db) == 20
    assert db[:10] == pytest.approx(-9.03, abs=0.1)  # sine at 0.5 amplitude
    assert (db[10:] == detect.SILENT_DB).all()


def test_loudness_is_the_same_in_chunks(monkeypatch):
    x = noisy([("tone", 1.0), ("silence", 1.0), ("tone", 0.5)])
    whole = detect.loudness(x)
    monkeypatch.setattr(detect, "CHUNK_FRAMES", 7)
    assert np.array_equal(detect.loudness(x), whole)


def test_silence_found_where_it_was_written():
    x = noisy([("tone", 1.0), ("silence", 2.0), ("tone", 1.0)])
    [r] = detect.silences(x)
    assert r.kind == "silence"
    assert r.start == pytest.approx(1.0 + 0.15, abs=0.02)
    assert r.end == pytest.approx(3.0 - 0.15, abs=0.02)
    assert "2.0 s below" in r.reason


def test_short_pause_is_kept():
    x = noisy([("tone", 1.0), ("silence", 0.4), ("tone", 1.0)])
    assert detect.silences(x) == []


def test_several_silences_in_order():
    x = noisy([("tone", 0.5), ("silence", 1.0), ("tone", 0.5), ("silence", 0.8), ("tone", 0.5)])
    found = detect.silences(x)
    assert [r.start for r in found] == pytest.approx([0.65, 2.15], abs=0.02)
    assert all(type(r.start) is float for r in found)


def test_leading_and_trailing_silence():
    x = noisy([("silence", 1.5), ("tone", 1.0), ("silence", 1.5)])
    found = detect.silences(x)
    assert len(found) == 2
    assert found[0].start == pytest.approx(0.15, abs=0.02)
    assert found[1].end == pytest.approx(4.0 - 0.15, abs=0.02)


def test_threshold_follows_the_room():
    quiet_room = detect.threshold(detect.loudness(noisy([("silence", 1)], -70)))
    loud_room = detect.threshold(detect.loudness(noisy([("silence", 1)], -48)))
    assert quiet_room < loud_room
    assert -60 <= quiet_room <= -30 and -60 <= loud_room <= -30


def test_noisy_room_still_finds_the_pause():
    x = noisy([("tone", 1.0), ("silence", 1.5), ("tone", 1.0)], noise_db=-40)
    assert len(detect.silences(x)) == 1


@pytest.mark.parametrize("parts", [[("silence", 3.0)], [("tone", 3.0)]])
def test_all_silent_or_all_sound(parts):
    found = detect.silences(signal(parts))
    if parts[0][0] == "tone":
        assert found == []
    else:
        assert len(found) == 1 and found[0].length == pytest.approx(2.7, abs=0.02)


def test_empty_and_tiny_input():
    assert detect.silences(np.zeros(0, dtype=np.float32)) == []
    assert detect.silences(np.zeros(100, dtype=np.float32)) == []


def test_fixed_threshold():
    x = noisy([("tone", 1.0), ("silence", 1.0), ("tone", 1.0)], noise_db=-40)
    assert detect.silences(x, limit_db=-50) == []


R = Range(1.0, 3.0, "silence", "test")


def w(start, end):
    return Word(start, end, " x", 0.9)


def test_word_inside_splits_the_range():
    assert [(r.start, r.end) for r in detect.outside_words([R], [w(1.8, 2.1)])] == [
        (1.0, 1.8),
        (2.1, 3.0),
    ]


def test_word_overlapping_an_edge_trims_it():
    assert [(r.start, r.end) for r in detect.outside_words([R], [w(0.5, 1.4), w(2.7, 3.5)])] == [
        (1.4, 2.7)
    ]


def test_pieces_too_short_are_dropped():
    assert detect.outside_words([R], [w(1.1, 2.9)]) == []


def test_words_elsewhere_leave_it_alone():
    assert detect.outside_words([R], [w(0.0, 1.0), w(3.0, 3.5)]) == [R]


def test_word_covering_everything():
    assert detect.outside_words([R], [w(0.0, 5.0)]) == []
