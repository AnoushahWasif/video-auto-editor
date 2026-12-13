import json

import pytest
from clips import signal, write_clip

from vidcut import work
from vidcut.models import ModelError
from vidcut.probe import MediaError
from vidcut.transcribe import Segment, Transcript, TranscriptError, Word


@pytest.fixture
def clip(tmp_path):
    return write_clip(tmp_path / "talk.wav", signal([("tone", 1.0), ("silence", 0.5)]))


@pytest.fixture
def fake_model(monkeypatch):
    """Stands in for Whisper and counts how often it runs."""
    calls = []

    def transcribe(samples, model, root):
        calls.append(len(samples))
        seg = Segment(0.0, 1.0, " Hi.", (Word(0.1, 0.6, " Hi.", 0.9),))
        return Transcript(model, "en", len(samples) / 16000, (seg,))

    monkeypatch.setattr(work, "transcribe", transcribe)
    return calls


def test_folder_is_named_by_content(tmp_path, clip):
    renamed = tmp_path / "renamed.wav"
    renamed.write_bytes(clip.read_bytes())
    root = tmp_path / "work"
    assert work.folder(clip, root) == work.folder(renamed, root)
    assert work.folder(clip, root).name == work.file_hash(clip)[:16]


def test_different_content_gets_a_different_folder(tmp_path, clip):
    other = write_clip(tmp_path / "other.wav", signal([("tone", 1.5)]))
    root = tmp_path / "work"
    assert work.folder(clip, root) != work.folder(other, root)


def test_missing_source(tmp_path):
    with pytest.raises(MediaError, match="no such file"):
        work.folder(tmp_path / "nope.mp4", tmp_path / "work")
    assert not (tmp_path / "work").exists()


def test_audio_is_decoded_once(tmp_path, clip, monkeypatch):
    root = tmp_path / "work"
    first = work.get_audio(clip, root)
    monkeypatch.setattr(work.audio, "extract", lambda *a, **k: pytest.fail("decoded again"))
    second = work.get_audio(clip, root)
    assert len(first) == len(second) == 24000


def test_transcript_is_made_once(tmp_path, clip, fake_model):
    root = tmp_path / "work"
    t1, cached1 = work.get_transcript(clip, "tiny", root)
    t2, cached2 = work.get_transcript(clip, "tiny", root)
    assert (cached1, cached2) == (False, True)
    assert t1 == t2
    assert fake_model == [24000]


def test_each_model_has_its_own_transcript(tmp_path, clip, fake_model):
    root = tmp_path / "work"
    work.get_transcript(clip, "tiny", root)
    work.get_transcript(clip, "base", root)
    assert len(fake_model) == 2
    names = sorted(p.name for p in work.folder(clip, root).glob("transcript-*.json"))
    assert names == ["transcript-base-ebe41f70.json", "transcript-tiny-d90ca5fe.json"]


def test_tampered_cached_transcript_is_refused(tmp_path, clip, fake_model):
    root = tmp_path / "work"
    work.get_transcript(clip, "tiny", root)
    path = work.transcript_path(clip, "tiny", root)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["segments"][0]["words"][0]["end"] = 999
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(TranscriptError, match="outside"):
        work.get_transcript(clip, "tiny", root)


def test_unknown_model_fails_before_any_work(tmp_path, clip, fake_model):
    with pytest.raises(ModelError, match="unknown model"):
        work.get_transcript(clip, "huge", tmp_path / "work")
    assert fake_model == []


def test_plan_builds_a_valid_cut_list(tmp_path, fake_model):
    from vidcut import cutlist

    src = write_clip(
        tmp_path / "talk.wav", signal([("tone", 1.0), ("silence", 1.5), ("tone", 1.0)])
    )
    cl = work.plan(src, "tiny", tmp_path / "work")
    assert cl.source.name == "talk.wav"
    assert cl.source.sha256 == work.file_hash(src)
    assert cl.source.duration == 3.5
    assert cl.reviewed is False
    assert [c.kind for c in cl.cuts] == ["silence"]
    assert cl.transcript == "tiny@" + work.models.get("tiny").revision[:8]
    assert cutlist.loads(cutlist.dumps(cl)) == cl
