import json

import numpy as np
import pytest
import speech

from vidcut import audio, models
from vidcut.models import ModelError
from vidcut.transcribe import (
    Segment,
    Transcript,
    TranscriptError,
    Word,
    dumps,
    load,
    loads,
    save,
    transcribe,
)

T = Transcript(
    model="base",
    language="en",
    duration=4.0,
    segments=(
        Segment(
            0.0,
            1.2,
            " Hello there.",
            (Word(0.0, 0.5, " Hello", 0.98), Word(0.5, 1.2, " there.", 0.9)),
        ),
        Segment(
            2.0, 3.1, " Um, bye.", (Word(2.0, 2.4, " Um,", 0.4), Word(2.5, 3.1, " bye.", 0.95))
        ),
    ),
)


def test_round_trip(tmp_path):
    save(T, tmp_path / "t.json")
    assert load(tmp_path / "t.json") == T
    assert [p.name for p in tmp_path.iterdir()] == ["t.json"]


def test_words_and_text():
    assert [w.text for w in T.words] == [" Hello", " there.", " Um,", " bye."]
    assert T.text == "Hello there. Um, bye."


def edit(change):
    data = json.loads(dumps(T))
    change(data)
    return json.dumps(data)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(format=2), "format"),
        (lambda d: d.update(duration=0), "duration"),
        (lambda d: d.update(duration=True), "duration"),
        (lambda d: d.update(segments={}), "segments"),
        (lambda d: d["segments"][0].update(start=-1), "outside"),
        (lambda d: d["segments"][0].update(end=99), "outside"),
        (lambda d: d["segments"][0].update(start=1.5), "ends before"),
        (lambda d: d["segments"][0].update(words="x"), "malformed"),
        (lambda d: d["segments"][0]["words"][0].update(start="0"), "not a number"),
        (lambda d: d["segments"][0]["words"][0].update(end=True), "not a number"),
        (lambda d: d["segments"][0]["words"][1].update(end=0.1), "ends before"),
        (lambda d: d["segments"][1]["words"][0].update(start=0.2), "previous word"),
        (lambda d: d["segments"][0]["words"][0].update(probability=1.5), "outside"),
        (lambda d: d["segments"][0]["words"][0].update(text=None), "not text"),
        (lambda d: d.update(model=["base"]), "not text"),
    ],
)
def test_bad_transcript_is_refused(change, message):
    with pytest.raises(TranscriptError, match=message):
        loads(edit(change))


@pytest.mark.parametrize("text", ["", "[]", "{", '{"format": 1, "duration": NaN}'])
def test_not_a_transcript(text):
    with pytest.raises(TranscriptError):
        loads(text)


def test_nan_time_is_refused():
    text = dumps(T).replace('"start": 0.5', '"start": NaN', 1)
    with pytest.raises(TranscriptError, match="not a number"):
        loads(text)


def test_missing_model_says_how_to_get_it(tmp_path):
    with pytest.raises(ModelError, match="vidcut models get base"):
        transcribe(np.zeros(16000, dtype=np.float32), "base", root=tmp_path)


def _have(model):
    try:
        models.verify(model)
        return True
    except ModelError:
        return False


@pytest.mark.skipif(not speech.AVAILABLE, reason="needs the Windows speech voice")
@pytest.mark.skipif(not _have("tiny"), reason="tiny model not downloaded")
def test_tiny_model_on_known_speech(tmp_path):
    wav = speech.speak(
        tmp_path / "s.wav",
        [
            ("say", "The quick brown fox jumps over the lazy dog."),
            ("pause", 2.0),
            ("say", "Security reviews happen before every release."),
        ],
    )
    t = transcribe(audio.extract(wav, tmp_path / "s.f32"), "tiny")
    words = [w.text.strip(" .,").lower() for w in t.words]
    assert words[:3] == ["the", "quick", "brown"]
    assert "release" in words
    # the two-second pause sits between "dog" and "security"
    dog = next(w for w in t.words if "dog" in w.text.lower())
    security = next(w for w in t.words if "security" in w.text.lower())
    assert security.start - dog.end > 1.5
    assert t.duration == pytest.approx(len(audio.load(tmp_path / "s.f32")) / 16000, abs=0.001)
    assert loads(dumps(t)) == t
