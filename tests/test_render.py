import json
import re
import subprocess
from fractions import Fraction

import av
import numpy as np
import pytest
from clips import signal, write_clip

from vidcut import cards, cutlist, render
from vidcut.cards import CardError
from vidcut.cutlist import Cut, CutList, CutListError, Source
from vidcut.probe import probe
from vidcut.render import Plan, RenderError
from vidcut.work import file_hash

FPS = 10
# the only words a filter graph may contain: filter and option names, stream labels
GRAPH_WORDS = {"trim", "atrim", "setpts", "asetpts", "afade", "concat", "PTS", "STARTPTS"}
GRAPH_WORDS |= {"start", "end", "t", "in", "out", "d", "st", "n", "v", "a", "outv", "outa"}
GRAPH_WORDS |= {"apad", "whole_dur", "setsar"}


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
        render.check_output(tmp_path / "out.exe", p)
    with pytest.raises(RenderError, match="has video"):
        render.check_output(tmp_path / "out.wav", p)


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


def test_audio_that_stops_early_is_padded_with_silence(tmp_path):
    # the video runs 3 s but the sound stops at 2.5 s, inside the last kept segment
    samples = signal([("tone", 1.0), ("silence", 1.0), ("tone", 1.0)])
    src = write_clip(tmp_path / "talk.mp4", samples, video=(64, 48, FPS), audio_until=2.5)
    cl = cut_list(src, [(1.0, 2.0)])
    checked = render.render(src, tmp_path / "edited.mp4", render.plan(cl, probe(src)))
    assert checked["problems"] == []
    assert checked["audio"] == pytest.approx(checked["video"], abs=0.05)
    sound, rate = decode_audio(tmp_path / "edited.mp4")
    assert np.abs(sound[round(1.6 * rate) :]).max() < 0.01  # silence where there was none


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


@pytest.mark.parametrize("chunk", [20, 1])  # 1: the join is also where two chunks meet
def test_joins_are_faded_so_they_dont_click(tmp_path, monkeypatch, chunk):
    monkeypatch.setattr(render, "CHUNK", chunk)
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


# segments that start and end halfway between 10 fps frames: the video keeps 2 frames of each
# while the audio keeps 0.25 s, and concat holds a frame to cover every gap
UNSNAPPED = tuple((0.05 + 0.4 * i, 0.30 + 0.4 * i) for i in range(6))


def test_render_returns_a_passing_sync_check(tmp_path, clip):
    cl = cut_list(clip, [(1.0, 2.0)])
    checked = render.render(clip, tmp_path / "edited.mp4", render.plan(cl, probe(clip)))
    assert checked["problems"] == []
    assert checked["video"] == pytest.approx(2.0, abs=0.11)
    assert checked["allowed"] == pytest.approx(0.15)


def test_sync_check_spots_frames_held_by_unsnapped_cuts(tmp_path, clip):
    checked = render.render(clip, tmp_path / "a.mp4", Plan(UNSNAPPED, video=True, fps=FPS))
    assert checked["problems"] == []  # the lengths still match...
    assert checked["frames"] == 12
    assert checked["warnings"] == ["12 video frames where 15 fit: some held or skipped"]

    snapped = tuple((render.snap(s, FPS), render.snap(e, FPS)) for s, e in UNSNAPPED)
    checked = render.render(clip, tmp_path / "b.mp4", Plan(snapped, video=True, fps=FPS))
    assert checked["warnings"] == []
    assert abs(checked["frames"] - 18) <= 1  # six 0.3 s pieces at 10 fps


def test_out_of_sync_render_is_refused_and_removed(tmp_path, clip, monkeypatch):
    out = tmp_path / "edited.mp4"
    p = Plan(((0.0, 1.0),), video=True, fps=FPS)
    monkeypatch.setattr(render, "measure", lambda path: {"audio": 1.0, "video": 1.4, "frames": 10})
    with pytest.raises(RenderError, match="out of sync: video is 1.400 s, audio is 1.000 s"):
        render.render(clip, out, p)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["talk.mp4"]


def test_sync_check_needs_both_streams(tmp_path):
    src = write_clip(tmp_path / "video-only.mp4", signal([("tone", 1.0)]), video=(64, 48, FPS),
                     audio=False)  # fmt: skip
    checked = render.sync(src, Plan(((0.0, 1.0),), video=True, fps=FPS))
    assert checked["problems"] == ["no audio in the output"]


def run_dir(tmp_path, clip, reviewed=True):
    path = tmp_path / "talk.cutlist.json"
    cutlist.save(cut_list(clip, [(1.0, 2.0)], reviewed=reviewed), path)
    return path


def test_run_renders_and_writes_a_log(tmp_path, clip):
    cl_path = run_dir(tmp_path, clip)
    log = render.run(clip, cl_path)
    out = tmp_path / "talk.edited.mp4"
    assert out.is_file()
    saved = json.loads((tmp_path / "talk.edited.mp4.render.json").read_text("utf-8"))
    assert saved == log
    assert log["source"]["sha256"] == file_hash(clip)
    assert log["cut_list"]["sha256"] == file_hash(cl_path)
    assert log["output"]["sha256"] == file_hash(out)
    assert log["ffmpeg"].startswith("ffmpeg version")
    assert log["segments"] == 2 and log["cut_list"]["cuts"] == 1
    assert log["sync"]["problems"] == []


def test_run_refuses_unreviewed_before_rendering(tmp_path, clip):
    cl_path = run_dir(tmp_path, clip, reviewed=False)
    with pytest.raises(CutListError, match="not reviewed"):
        render.run(clip, cl_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["talk.cutlist.json", "talk.mp4"]


def test_run_never_overwrites_without_force(tmp_path, clip):
    cl_path = run_dir(tmp_path, clip)
    (tmp_path / "talk.edited.mp4").write_bytes(b"an earlier render")
    with pytest.raises(RenderError, match="already exists"):
        render.run(clip, cl_path)
    assert (tmp_path / "talk.edited.mp4").read_bytes() == b"an earlier render"
    render.run(clip, cl_path, force=True)
    assert probe(tmp_path / "talk.edited.mp4").duration == pytest.approx(2.0, abs=0.1)


@pytest.mark.parametrize("target", ["talk.mp4", "talk.cutlist.json"])
def test_run_never_writes_over_its_inputs_even_with_force(tmp_path, clip, target):
    cl_path = run_dir(tmp_path, clip)
    before = file_hash(tmp_path / target)
    with pytest.raises(RenderError, match="won't write over"):
        render.run(clip, cl_path, out=tmp_path / "." / target, force=True)
    assert file_hash(tmp_path / target) == before


@pytest.mark.parametrize(
    ("name", "video", "expected"),
    [
        ("talk.mp4", True, "talk.edited.mp4"),
        ("talk.MKV", True, "talk.edited.mkv"),
        ("talk.webm", True, "talk.edited.mp4"),
        ("talk.wav", False, "talk.edited.wav"),
        ("talk.mp3", False, "talk.edited.m4a"),
    ],
)
def test_default_output(tmp_path, name, video, expected):
    p = Plan(((0.0, 1.0),), video=video)
    assert render.default_output(tmp_path / name, p).name == expected


def test_chunks_restart_their_times_at_zero():
    p = Plan(((0.0, 1.0), (2.0, 3.0), (4.0, 4.5)), video=True, fps=10)
    parts = render.chunks(p, size=2)
    assert [c.offset for c in parts] == [0.0, 4.0]
    assert parts[0].segments == ((0.0, 1.0), (2.0, 3.0))
    assert parts[1].segments == ((0.0, 0.5),)
    assert sum(c.duration for c in parts) == p.duration


def test_many_chunks_give_the_same_edit(tmp_path, clip, monkeypatch):
    cl = cut_list(clip, [(0.3, 0.5), (1.0, 2.0), (2.2, 2.4)])
    p = render.plan(cl, probe(clip))
    one = render.render(clip, tmp_path / "one.mp4", p)
    monkeypatch.setattr(render, "CHUNK", 1)
    many = render.render(clip, tmp_path / "many.mp4", p)
    assert many["problems"] == [] and many["warnings"] == []
    assert (many["audio"], many["video"], many["frames"]) == (
        one["audio"],
        one["video"],
        one["frames"],
    )
    a, _ = decode_audio(tmp_path / "one.mp4")
    b, _ = decode_audio(tmp_path / "many.mp4")
    n = min(len(a), len(b))
    assert np.abs(a[:n] - b[:n]).max() < 0.05


def stand_in_card(out, fmt):
    """A card made by the same conversion as a real one, from a test pattern (no HyperFrames)."""
    raw = out.with_name("raw.mp4")
    pattern = "testsrc2=size=320x240:rate=30:duration=3"
    # tagged BT.709, limited range, like HyperFrames' own output
    subprocess.run(
        [render.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", pattern,
         "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709",
         "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", str(raw)],
        check=True,
    )  # fmt: skip
    subprocess.run(cards.convert_command(raw, out, fmt), check=True, capture_output=True)
    raw.unlink()
    return {"hyperframes": "stand-in", "chrome": "none", "gsap": "none", "seconds": 0.0}


@pytest.fixture
def stand_in(monkeypatch):
    asked = []

    def fake(title, out, fmt, subtitle=""):
        asked.append((title, subtitle, fmt))
        return stand_in_card(out, fmt)

    monkeypatch.setattr(render.cards, "render_card", fake)
    return asked


def test_title_card_goes_in_front(tmp_path, clip, stand_in):
    log = render.run(clip, run_dir(tmp_path, clip), title="  Why tests fail ", subtitle="part 1")
    s = log["sync"]
    assert s["planned"] == pytest.approx(5.0, abs=0.05)
    assert s["problems"] == [] and s["warnings"] == [] and s["frames"] == 50
    assert log["card"]["title"] == "Why tests fail" and log["card"]["hyperframes"] == "stand-in"
    _, subtitle, fmt = stand_in[0]
    assert subtitle == "part 1"
    assert (fmt.width, fmt.height, fmt.fps, fmt.rate, fmt.channels) == (64, 48, 10.0, 16000, 1)

    sound, rate = decode_audio(tmp_path / "talk.edited.mp4")
    assert np.abs(sound[: int(2.9 * rate)]).max() < 0.01  # the card is silent
    assert np.abs(sound[int(3.2 * rate) : int(3.8 * rate)]).max() > 0.3  # then the talk
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "talk.cutlist.json", "talk.edited.mp4", "talk.edited.mp4.render.json", "talk.mp4"
    ]  # fmt: skip


def test_title_card_on_an_ntsc_source(tmp_path, stand_in):
    samples = signal([("tone", 1.0), ("silence", 1.0), ("tone", 1.0)])
    src = write_clip(tmp_path / "talk.mp4", samples, video=(64, 48, Fraction(30000, 1001)))
    log = render.run(src, run_dir(tmp_path, src), title="NTSC")
    s = log["sync"]
    assert stand_in[0][2].fps == pytest.approx(30000 / 1001)
    assert s["problems"] == [] and s["warnings"] == []
    assert abs(s["video"] - s["audio"]) < 0.04


def test_title_needs_a_video_source(tmp_path, stand_in):
    src = write_clip(tmp_path / "talk.wav", signal([("tone", 1.0), ("silence", 1.0)]))
    cutlist.save(cut_list(src, [(1.0, 2.0)]), tmp_path / "talk.cutlist.json")
    with pytest.raises(RenderError, match="need a source with video"):
        render.run(src, tmp_path / "talk.cutlist.json", title="Title")
    assert stand_in == []


def test_bad_title_is_refused_before_anything_is_written(tmp_path, clip):
    cl_path = run_dir(tmp_path, clip)
    with pytest.raises(CardError, match="control characters"):
        render.run(clip, cl_path, title="Intro\x1b[2J")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["talk.cutlist.json", "talk.mp4"]


def h264(path):
    with av.open(str(path)) as f:
        cc = f.streams.video[0].codec_context
        return cc.name, cc.profile, cc.format.name, cc.width, cc.height, bytes(cc.extradata)


def tagged_clip(path, size, tags):
    """A 2 s clip with a test pattern and a tone, its colour tags set by ffmpeg options."""
    subprocess.run(
        [render.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=10:d=2",
         "-f", "lavfi", "-i", "sine=d=2", *tags, "-pix_fmt", "yuv420p", "-shortest", str(path)],
        check=True,
    )  # fmt: skip
    return path


@pytest.mark.parametrize(
    "source",
    [
        "untagged",
        "untagged-ntsc",
        "bt709",
        "full-range",  # phones often record full range
        "untagged-hd",
    ],
)
def test_card_and_chunks_have_the_same_h264_headers(tmp_path, source):
    # joined by stream copy, so the card's headers stand in for the chunks' too
    samples = signal([("tone", 1.0), ("silence", 1.0)])
    if source == "untagged":
        src = write_clip(tmp_path / "talk.mp4", samples, video=(64, 48, FPS))
    elif source == "untagged-ntsc":
        src = write_clip(tmp_path / "talk.mp4", samples, video=(64, 48, Fraction(30000, 1001)))
    elif source == "bt709":
        tags = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
        src = tagged_clip(tmp_path / "talk.mp4", "64x48", [*tags, "-color_range", "tv"])
    elif source == "full-range":
        src = tagged_clip(tmp_path / "talk.mp4", "64x48", ["-color_range", "pc"])
    else:
        src = tagged_clip(tmp_path / "talk.mp4", "1280x720", [])
    info = probe(src)
    p = render.plan(cut_list(src, [(1.0, 1.5)]), info)
    v, a = info.video, info.audio
    stand_in_card(
        tmp_path / "card.mkv", cards.Format(v.width, v.height, p.fps, a.rate, a.channels, v.color)
    )

    graph = tmp_path / "g.txt"
    chunk = render.chunks(p)[0]
    graph.write_text(render.filter_graph(chunk), encoding="utf-8")
    args = render.piece_command(src, chunk, graph, tmp_path / "chunk.mkv")
    subprocess.run(args, check=True, capture_output=True)
    assert h264(tmp_path / "card.mkv") == h264(tmp_path / "chunk.mkv")


def test_non_square_pixels_are_refused(tmp_path):
    src = tmp_path / "dv.mp4"
    subprocess.run(
        [render.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=10:d=2",
         "-f", "lavfi", "-i", "sine=d=2", "-vf", "setsar=4/3", "-shortest", str(src)],
        check=True,
    )  # fmt: skip
    info = probe(src)
    assert info.video.sar == pytest.approx(4 / 3)
    with pytest.raises(RenderError, match="non-square pixels"):
        render.plan(cut_list(src, [(0.5, 1.0)]), info)


def chapters(*spec):
    from vidcut.cutlist import Chapter

    return tuple(Chapter(f"chapter-{i + 1}", s, t, a) for i, (s, t, a) in enumerate(spec))


def test_chapter_file_uses_accepted_chapters_on_the_edit_timeline():
    p = Plan(((0.0, 10.0), (20.0, 40.0)), True, 10.0)
    text = render.chapter_file(
        chapters((2.0, "Intro", True), (15.0, "Not ticked", False), (25.0, "Second", True)), p
    )
    assert text == (
        ";FFMETADATA1\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=15000\ntitle=Intro\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=15000\nEND=30000\ntitle=Second\n"
    )


def test_chapters_move_after_a_title_card_but_the_first_covers_it():
    p = Plan(((0.0, 30.0),), True, 10.0)
    text = render.chapter_file(chapters((0.0, "A", True), (10.0, "B", True)), p, offset=3.0)
    assert "START=0\nEND=13000\ntitle=A" in text and "START=13000\nEND=33000\ntitle=B" in text


def test_chapters_squeezed_together_by_cuts_are_dropped():
    p = Plan(((0.0, 10.0), (20.0, 30.0)), True, 10.0)
    # 12 s and 19 s are both cut, so both land on 10 s in the edit
    cs = chapters((0.0, "A", True), (12.0, "B", True), (19.0, "C", True), (29.5, "D", True))
    text = render.chapter_file(cs, p)
    assert re.findall(r"title=(\w)", text) == [
        "A",
        "B",
    ]  # C lands on B, D is under 1 s from the end
    assert render.chapter_file(chapters((5.0, "x", False)), p) is None
    assert render.chapter_file((), p) is None


@pytest.mark.parametrize(
    ("title", "escaped"),
    [
        ("a=b", "a\\=b"),
        ("x; y", "x\\; y"),
        ("#1 tip", "\\#1 tip"),
        ("back\\slash", "back\\\\slash"),
        ("[CHAPTER] fake", "[CHAPTER] fake"),
    ],
)
def test_chapter_titles_are_escaped_for_ffmetadata(title, escaped):
    text = render.chapter_file(chapters((0.0, title, True)), Plan(((0.0, 5.0),), True, 10.0))
    assert text.endswith(f"title={escaped}\n") and text.count("\n[CHAPTER]") == 1


def test_render_writes_accepted_chapters_into_the_file(tmp_path, clip):
    from dataclasses import replace

    hostile = "Part=2; #notes \\ </script>"
    cl = replace(
        cut_list(clip, [(1.0, 2.0)]),
        chapters=chapters((0.0, "Intro", True), (1.5, "Skipped", False), (2.0, hostile, True)),
    )
    cl_path = tmp_path / "talk.cutlist.json"
    cutlist.save(cl, cl_path)
    log = render.run(clip, cl_path)
    assert log["chapters"] == 2
    with av.open(str(tmp_path / "talk.edited.mp4")) as f:
        got = [
            (round(float(c["start"] * c["time_base"]), 2), c["metadata"].get("title"))
            for c in f.chapters()
        ]
    assert got == [(0.0, "Intro"), (1.0, hostile)]
