import pytest

from vidcut import detect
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
