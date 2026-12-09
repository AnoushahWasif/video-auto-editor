import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "speed", Path(__file__).resolve().parents[1] / "bench" / "speed.py"
)
speed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(speed)


@pytest.mark.parametrize(
    ("ref", "hyp", "expected"),
    [
        ("a b c d", "a b c d", 0.0),
        ("a b c d", "a x c d", 0.25),  # one substitution
        ("a b c d", "a c d", 0.25),  # one deletion
        ("a b c d", "a b b c d", 0.25),  # one insertion
        ("a b c d", "", 1.0),
        ("a b", "x y z w", 2.0),  # can pass 1 when the model invents words
    ],
)
def test_word_error_rate(ref, hyp, expected):
    assert speed.wer(ref.split(), hyp.split()) == pytest.approx(expected)


def test_words_ignore_case_and_punctuation():
    assert speed.words("Don't stop, Release 2.") == ["don't", "stop", "release", "2"]


def test_script_is_repeatable_and_long_enough():
    a, b = speed.script(2.0), speed.script(2.0)
    assert a == b
    said = [v for k, v in a if k == "say"]
    pauses = [v for k, v in a if k == "pause"]
    assert len(said) == len(pauses)
    estimate = sum(len(s.split()) / 2.6 for s in said) + sum(pauses)
    assert estimate >= 120
