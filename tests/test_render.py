import re

import av
import numpy as np
import pytest
from clips import signal, write_clip

from vidcut import render
from vidcut.cutlist import Cut, CutList, CutListError, Source
from vidcut.probe import probe
from vidcut.render import Plan, RenderError
from vidcut.work import file_hash

FPS = 10
# the only words a filter graph may contain: filter and option names, stream labels
GRAPH_WORDS = {"trim", "atrim", "setpts", "asetpts", "afade", "concat", "PTS", "STARTPTS"}
GRAPH_WORDS |= {"start", "end", "t", "in", "out", "d", "st", "n", "v", "a", "outv", "outa"}


def cut_list(src, cuts, reviewed=True, duration=None):
    info = probe(src)
    source = Source(src.name, file_hash(src), duration or info.duration)
    rows = tuple(
        Cut(f"silence-{i + 1}", s, e, "silence", "test", "cut") for i, (s, e) in enumerate(cuts)
    )
    return CutList(source, reviewed, rows)


def decode_audio(path):
    with av.open(str(path)) as f:
        chunks = [fr.to_ndarray()[0] for fr in f.decode(audio=0)]
        rate = f.streams.audio[0].rate
    samples = np.concatenate(chunks)
    if samples.dtype == np.int16:
        samples = samples / 32768
    return samples.astype(np.float32), rate


@pytest.fixture
def clip(tmp_path):
    # 1 s of 440 Hz, 1 s of silence, 1 s of 880 Hz, with a 10 fps video track
    samples = signal([("tone", 1.0, 440), ("silence", 1.0), ("tone", 1.0, 880)])
    return write_clip(tmp_path / "talk.mp4", samples, video=(64, 48, FPS))


def test_unreviewed_cut_list_is_refused(clip):
    cl = cut_list(clip, [(1.0, 2.0)], reviewed=False)
    with pytest.raises(CutListError, match="not reviewed"):
        render.check(cl, file_hash(clip))


def test_cut_list_for_another_file_is_refused(clip):
    cl = cut_list(clip, [(1.0, 2.0)])
    with pytest.raises(CutListError, match="different file"):
        render.check(cl, "b" * 64)
    render.check(cl, file_hash(clip))


def test_plan_snaps_to_frames(clip):
    cl = cut_list(clip, [(1.04, 1.96)])
    p = render.plan(cl, probe(clip))
    assert p.video
    for s, e in p.segments:
        assert s * FPS == pytest.approx(round(s * FPS))
        assert e * FPS == pytest.approx(round(e * FPS))
    assert p.segments[0][1] == pytest.approx(1.0)


def test_plan_refuses_a_cut_list_for_a_different_length(clip):
    cl = cut_list(clip, [(1.0, 2.0)], duration=60.0)
    with pytest.raises(CutListError, match="the file is"):
        render.plan(cl, probe(clip))


def test_plan_refuses_cutting_everything(clip):
    info = probe(clip)
    cl = cut_list(clip, [(0.0, info.duration)])
    with pytest.raises(CutListError, match="nothing left"):
        render.plan(cl, info)


def test_plan_refuses_too_many_joins(clip, monkeypatch):
    monkeypatch.setattr(render, "MAX_SEGMENTS", 2)
    cl = cut_list(clip, [(0.5, 0.7), (1.0, 2.0), (2.3, 2.5)])
    with pytest.raises(CutListError, match="too many joins"):
        render.plan(cl, probe(clip))


def test_filter_graph_is_numbers_and_fixed_words():
    p = Plan(((0.0, 1.5), (2.25, 3.0)), video=True)
    graph = render.filter_graph(p)
    assert set(re.findall(r"[A-Za-z_]+", graph)) <= GRAPH_WORDS
    assert re.fullmatch(r"[A-Za-z_0-9.=:,;\[\]\n-]+", graph)
    assert "concat=n=2:v=1:a=1[outv][outa]" in graph


def test_output_type_is_checked(tmp_path, clip):
    p = Plan(((0.0, 1.0),), video=True)
    with pytest.raises(RenderError, match="must be one of"):
        render.command(clip, tmp_path / "out.exe", p, tmp_path / "g.txt")
    with pytest.raises(RenderError, match="has video"):
        render.command(clip, tmp_path / "out.wav", p, tmp_path / "g.txt")


def test_render_keeps_only_the_kept_parts(tmp_path, clip):
    cl = cut_list(clip, [(1.0, 2.0)])
    out = tmp_path / "edited.mp4"
    render.render(clip, out, render.plan(cl, probe(clip)))

    info = probe(out)
    assert info.duration == pytest.approx(2.0, abs=0.1)
    assert info.video and info.video.width == 64
    samples, rate = decode_audio(out)
    # loud the whole way through: the silent second is gone
    frames = samples[: len(samples) // 800 * 800].reshape(-1, 800)
    rms = np.sqrt((frames**2).mean(axis=1))
    assert (rms[2:-2] > 0.1).all()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["edited.mp4", "talk.mp4"]


def test_audio_only_source(tmp_path):
    src = write_clip(tmp_path / "talk.wav", signal([("tone", 1.0), ("silence", 1.0)]))
    cl = cut_list(src, [(1.0, 2.0)])
    p = render.plan(cl, probe(src))
    assert not p.video
    render.render(src, tmp_path / "edited.wav", p)
    assert probe(tmp_path / "edited.wav").duration == pytest.approx(1.0, abs=0.01)


def join_jump(tmp_path, name):
    """Largest step between neighbouring samples around a join from a peak to a trough."""
    src = write_clip(tmp_path / f"{name}.wav", signal([("tone", 1.0, 440), ("tone", 1.0, 660)]))
    peak = 300.25 / 440  # 440 Hz at +0.5
    trough = 1 + 200.75 / 660  # 660 Hz at -0.5
    cl = cut_list(src, [(peak, trough)])
    out = tmp_path / f"{name}-out.wav"
    render.render(src, out, render.plan(cl, probe(src)))
    samples, rate = decode_audio(out)
    at = round(peak * rate)
    return np.abs(np.diff(samples[at - 50 : at + 50])).max()


def test_joins_are_faded_so_they_dont_click(tmp_path, monkeypatch):
    steady = 0.5 * 2 * np.pi * 660 / 16000  # largest step inside a clean 660 Hz tone
    assert join_jump(tmp_path, "faded") < steady * 1.2
    monkeypatch.setattr(render, "FADE", 1e-6)
    assert join_jump(tmp_path, "hard") > steady * 3  # and without the fade it does click


def test_hostile_file_name_is_just_a_path(tmp_path):
    src = write_clip(tmp_path / "a;b'[0:v]concat -y.wav", signal([("tone", 1.0), ("silence", 1.0)]))
    cl = cut_list(src, [(1.0, 2.0)])
    render.render(src, tmp_path / "edited.wav", render.plan(cl, probe(src)))
    assert (tmp_path / "edited.wav").is_file()


def test_ffmpeg_failure_leaves_nothing_behind(tmp_path, clip):
    p = Plan(((0.0, 1.0),), video=True)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video at all")
    with pytest.raises(RenderError, match="ffmpeg failed"):
        render.render(broken, tmp_path / "edited.mp4", p)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["broken.mp4", "talk.mp4"]


def test_ffmpeg_time_limit(tmp_path, clip):
    cl = cut_list(clip, [(1.0, 2.0)])
    with pytest.raises(RenderError, match="gave up"):
        render.render(clip, tmp_path / "edited.mp4", render.plan(cl, probe(clip)), timeout=0.01)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["talk.mp4"]
