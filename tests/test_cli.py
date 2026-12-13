import json

import pytest
from clips import signal, write_clip

from vidcut import cli
from vidcut.detect import Range
from vidcut.models import ModelError
from vidcut.transcribe import Segment, Transcript, Word


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert "vidcut 0.1.0" in capsys.readouterr().out


def test_no_arguments_prints_help(capsys):
    assert cli.main([]) == 0
    assert "usage: vidcut" in capsys.readouterr().out


def test_probe_prints_a_summary(tmp_path, capsys):
    clip = write_clip(tmp_path / "talk.mp4", signal([("tone", 1.0)]), video=(64, 48, 10))
    assert cli.main(["probe", str(clip)]) == 0
    out = capsys.readouterr().out
    assert "duration  1.0" in out
    assert "aac, 16000 Hz, 1 channel(s)" in out
    assert "h264, 64x48, 10 fps" in out


def test_probe_audio_only(tmp_path, capsys):
    clip = write_clip(tmp_path / "talk.wav", signal([("tone", 1.0)]))
    assert cli.main(["probe", str(clip)]) == 0
    assert "video     none" in capsys.readouterr().out


def test_probe_json(tmp_path, capsys):
    clip = write_clip(tmp_path / "talk.wav", signal([("tone", 1.0)]))
    assert cli.main(["probe", "--json", str(clip)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["duration"] == 1.0
    assert data["audio"]["rate"] == 16000
    assert data["video"] is None


@pytest.mark.parametrize("content", [None, "not media"])
def test_probe_refusal_is_one_line_and_exit_2(tmp_path, capsys, content):
    path = tmp_path / "bad.mp4"
    if content is not None:
        path.write_text(content)
    assert cli.main(["probe", str(path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("vidcut: ")
    assert captured.err.count("\n") == 1


def test_transcribe_prints_timed_segments(tmp_path, capsys, monkeypatch):
    seg = Segment(61.5, 63.25, " Hello there.", (Word(61.5, 62.0, " Hello", 0.9),))
    t = Transcript("tiny", "en", 70.0, (seg,))
    monkeypatch.setattr(cli.work, "get_transcript", lambda path, model: (t, True))
    monkeypatch.setattr(cli.work, "transcript_path", lambda path, model: tmp_path / "t.json")
    assert cli.main(["transcribe", "talk.mp4", "--model", "tiny"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "[01:01.50 - 01:03.25] Hello there.\n"
    assert "1 words, model tiny, from cache" in captured.err


def test_transcribe_missing_model_is_one_line(tmp_path, capsys, monkeypatch):
    def missing(path, model):
        raise ModelError("model 'small' is missing model.bin; run `vidcut models get small`")

    monkeypatch.setattr(cli.work, "get_transcript", missing)
    assert cli.main(["transcribe", "talk.mp4"]) == 2
    assert capsys.readouterr().err == (
        "vidcut: model 'small' is missing model.bin; run `vidcut models get small`\n"
    )


def test_unknown_model_name_is_rejected_by_argparse(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["models", "get", "huge"])
    assert exc.value.code == 2


def test_detect_lists_ranges_and_totals(tmp_path, capsys, monkeypatch):
    t = Transcript("small", "en", 10.0, ())
    ranges = [
        Range(1.0, 2.0, "silence", "1.3 s below -50 dBFS"),
        Range(3.0, 3.2, "filler-review", '"um", no clean edge: check by ear'),
        Range(5.0, 5.25, "filler", '"uh", cut at quiet edges'),
    ]
    monkeypatch.setattr(cli.work, "get_transcript", lambda path, model: (t, True))
    monkeypatch.setattr(cli.work, "get_audio", lambda path: None)
    monkeypatch.setattr(cli.detect, "find", lambda samples, words: ranges)
    assert cli.main(["detect", "talk.mp4"]) == 0
    out, err = capsys.readouterr()
    assert out.splitlines()[0] == "silence        00:01.00 - 00:02.00  1.3 s below -50 dBFS"
    assert len(out.splitlines()) == 3
    assert "1.2 s of 10.0 s would be cut; 1 filler(s) left in for review" in err

    assert cli.main(["detect", "--json", "talk.mp4"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [r["kind"] for r in data] == ["silence", "filler-review", "filler"]


@pytest.fixture
def planned(tmp_path, monkeypatch):
    from vidcut import cutlist as cl_mod

    cl = cl_mod.build(
        cl_mod.Source("talk.mp4", "a" * 64, 10.0),
        [Range(2.0, 3.0, "silence", "quiet"), Range(5.0, 5.2, "filler-review", "check")],
    )
    calls = []
    monkeypatch.setattr(cli.work, "plan", lambda src, model: calls.append(model) or cl)
    return calls


def test_plan_writes_next_to_the_video(tmp_path, capsys, planned):
    assert cli.main(["plan", str(tmp_path / "talk.mp4")]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "talk.cutlist.json").is_file()
    assert "keeps 9.0 s of 10.0 s (1.0 s cut, 1 joins); 1 filler(s) left for review" in out
    assert planned == ["small"]


def test_plan_never_overwrites_without_force(tmp_path, capsys, planned):
    existing = tmp_path / "talk.cutlist.json"
    existing.write_text("my edits")
    assert cli.main(["plan", str(tmp_path / "talk.mp4")]) == 2
    assert "already exists" in capsys.readouterr().err
    assert existing.read_text() == "my edits"
    assert planned == []  # refused before any work

    assert cli.main(["plan", "--force", str(tmp_path / "talk.mp4")]) == 0
    assert existing.read_text() != "my edits"


def test_plan_output_option(tmp_path, planned):
    out = tmp_path / "elsewhere.json"
    assert cli.main(["plan", "-o", str(out), "--model", "base", str(tmp_path / "talk.mp4")]) == 0
    assert out.is_file()
    assert planned == ["base"]


@pytest.fixture
def reviewed(tmp_path):
    from vidcut import cutlist as cl_mod
    from vidcut.probe import probe
    from vidcut.work import file_hash

    src = write_clip(tmp_path / "talk.mp4", signal([("tone", 1.0), ("silence", 1.0)]),
                     video=(64, 48, 10))  # fmt: skip
    source = cl_mod.Source(src.name, file_hash(src), probe(src).duration)
    cl = cl_mod.build(source, [Range(1.0, 2.0, "silence", "quiet")])
    cl_mod.save(cl, tmp_path / "talk.cutlist.json")
    return src, cl


def test_render_refuses_an_unreviewed_cut_list(tmp_path, capsys, reviewed):
    src, _ = reviewed
    assert cli.main(["render", str(src)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("vidcut: cut list not reviewed") and err.count("\n") == 1
    assert not (tmp_path / "talk.edited.mp4").exists()


def test_render_writes_the_edit_and_its_log(tmp_path, capsys, reviewed):
    from dataclasses import replace

    from vidcut import cutlist as cl_mod

    src, cl = reviewed
    cl_mod.save(replace(cl, reviewed=True), tmp_path / "mine.json")
    assert cli.main(["render", str(src), str(tmp_path / "mine.json")]) == 0
    out = capsys.readouterr().out
    assert out.startswith("wrote talk.edited.mp4: 1.0 s kept of 2.0 s, 1 segments")
    assert (tmp_path / "talk.edited.mp4").is_file()
    assert (tmp_path / "talk.edited.mp4.render.json").is_file()

    assert cli.main(["render", str(src), str(tmp_path / "mine.json")]) == 2
    assert "already exists" in capsys.readouterr().err


def test_render_with_a_title_card(tmp_path, capsys, reviewed, monkeypatch):
    from dataclasses import replace

    from test_render import stand_in_card

    from vidcut import cutlist as cl_mod
    from vidcut import render

    src, cl = reviewed
    cl_mod.save(replace(cl, reviewed=True), tmp_path / "talk.cutlist.json")
    asked = []

    def fake(title, out, fmt, subtitle=""):
        asked.append((title, subtitle))
        return stand_in_card(out, fmt)

    monkeypatch.setattr(render.cards, "render_card", fake)
    args = ["render", str(src), "--title", "<b>Intro</b>", "--subtitle", "part 1"]
    assert cli.main(args) == 0
    assert "1.0 s kept of 2.0 s, 1 segments, after a title card" in capsys.readouterr().out
    assert asked == [("<b>Intro</b>", "part 1")]


def test_bad_title_is_one_line_and_exit_2(tmp_path, capsys, reviewed):
    from dataclasses import replace

    from vidcut import cutlist as cl_mod

    src, cl = reviewed
    cl_mod.save(replace(cl, reviewed=True), tmp_path / "talk.cutlist.json")
    assert cli.main(["render", str(src), "--title", "x" * 500]) == 2
    err = capsys.readouterr().err
    assert err.startswith("vidcut: title: longer than 120") and err.count("\n") == 1


@pytest.fixture
def words(monkeypatch):
    t = Transcript("small", "en", 2.0, (Segment(0, 1, "hello", (Word(0.1, 0.6, "hello", 0.9),)),))
    calls = []
    monkeypatch.setattr(cli.review.work, "get_transcript",
                        lambda src, model, root: calls.append(model) or (t, True))  # fmt: skip
    return calls


def test_review_writes_the_page_next_to_the_video(tmp_path, capsys, reviewed, words):
    src, _ = reviewed
    assert cli.main(["review", str(src), "--model", "base"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"wrote {tmp_path / 'talk.review.html'}")
    assert "1 cuts, 0 filler(s) left for review" in out
    assert "hello" in (tmp_path / "talk.review.html").read_text("utf-8")
    assert words == ["base"]


def test_review_of_a_cut_list_for_another_file_is_one_line(tmp_path, capsys, reviewed, words):
    src, _ = reviewed
    other = tmp_path / "other.mp4"
    other.write_bytes(src.read_bytes() + b"x")
    args = [
        "review",
        str(other),
        str(tmp_path / "talk.cutlist.json"),
        "-o",
        str(tmp_path / "p.html"),
    ]
    assert cli.main(args) == 2
    err = capsys.readouterr().err
    assert "made for a different file" in err and err.count("\n") == 1
    assert not (tmp_path / "p.html").exists() and words == []


def test_review_force_replaces_another_file(tmp_path, capsys, reviewed, words):
    src, _ = reviewed
    notes = tmp_path / "notes.html"
    notes.write_text("mine")
    assert cli.main(["review", str(src), "-o", str(notes)]) == 2
    assert "use --force" in capsys.readouterr().err and notes.read_text() == "mine"
    assert cli.main(["review", str(src), "-o", str(notes), "--force"]) == 0


@pytest.mark.parametrize("command", ["review", "render"])
def test_output_in_a_missing_folder_is_one_line(tmp_path, capsys, reviewed, words, command):
    from dataclasses import replace

    from vidcut import cutlist as cl_mod

    src, cl = reviewed
    cl_mod.save(replace(cl, reviewed=True), tmp_path / "talk.cutlist.json")
    before = sorted(p.name for p in tmp_path.iterdir())
    out = tmp_path / "no-such-dir" / "out.file"
    assert cli.main([command, str(src), "-o", str(out)]) == 2
    err = capsys.readouterr().err
    assert err == f"vidcut: {out.parent}: no such folder\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == before and words == []


@pytest.fixture
def model(monkeypatch):
    t = Transcript("small", "en", 2.0, (
        Segment(0.0, 1.0, " Welcome to the talk.", (Word(0.1, 0.5, " Welcome", 0.9),
                                                  Word(0.5, 0.9, " talk.", 0.9))),
    ))  # fmt: skip
    monkeypatch.setattr(cli.work, "get_transcript", lambda src, model: (t, True))
    prompts = []

    def ask(prompt, name):
        prompts.append((prompt, name))
        return json.dumps({
            "chapters": [{"line": 0, "title": "Welcome"}],
            "clips": [{"first": 0, "last": 0, "title": "Too short", "reason": "r"}],
        })  # fmt: skip

    monkeypatch.setattr(cli.llm, "ask", ask)
    return prompts


def test_suggest_writes_chapters_into_the_cut_list(tmp_path, capsys, reviewed, model):
    from vidcut import cutlist as cl_mod

    src, _ = reviewed
    assert cli.main(["suggest", str(src), "--llm", "qwen3:4b"]) == 0
    out, err = capsys.readouterr()
    assert "1 chapter(s) and 0 clip(s) suggested by qwen3:4b" in out
    assert "none accepted yet" in out and "vidcut review talk.mp4" in out
    assert err.startswith("vidcut: dropped clip 0: 0.8 s long")
    saved = cl_mod.load(tmp_path / "talk.cutlist.json")
    assert [(c.title, c.start, c.accepted) for c in saved.chapters] == [("Welcome", 0.1, False)]
    assert saved.reviewed is False and len(saved.cuts) == 1
    ((prompt, name),) = model
    assert name == "qwen3:4b" and "Welcome to the talk." in prompt


def test_suggest_wont_replace_accepted_chapters_before_asking(tmp_path, capsys, reviewed, model):
    from dataclasses import replace

    from vidcut import cutlist as cl_mod
    from vidcut.cutlist import Chapter

    src, cl = reviewed
    path = tmp_path / "talk.cutlist.json"
    cl_mod.save(replace(cl, chapters=(Chapter("chapter-1", 0.0, "Mine", True),)), path)
    before = path.read_bytes()
    assert cli.main(["suggest", str(src)]) == 2
    assert "use --force" in capsys.readouterr().err
    assert path.read_bytes() == before and model == []
    assert cli.main(["suggest", str(src), "--force"]) == 0


def test_suggest_refuses_a_remote_ollama_in_one_line(tmp_path, capsys, reviewed, monkeypatch):
    src, _ = reviewed
    t = Transcript("small", "en", 2.0, (Segment(0, 1, " hi", (Word(0.1, 0.4, " hi", 0.9),)),))
    monkeypatch.setattr(cli.work, "get_transcript", lambda src, model: (t, True))
    monkeypatch.setenv("OLLAMA_HOST", "ollama.example.com:11434")
    before = (tmp_path / "talk.cutlist.json").read_bytes()
    assert cli.main(["suggest", str(src)]) == 2
    err = capsys.readouterr().err
    assert "only talks to Ollama on this machine" in err and err.count("\n") == 1
    assert (tmp_path / "talk.cutlist.json").read_bytes() == before


@pytest.fixture
def spoken(monkeypatch):
    t = Transcript("small", "en", 2.0, (
        Segment(0.0, 2.0, " Hello there.", (Word(0.1, 0.4, " Hello", 0.9),
                                            Word(0.4, 0.7, " there.", 0.9),
                                            Word(1.2, 1.5, " gone", 0.9))),
    ))  # fmt: skip
    monkeypatch.setattr(cli.work, "get_transcript", lambda src, model: (t, True))


def test_render_writes_subtitles_timed_to_the_edit(tmp_path, capsys, reviewed, spoken):
    from dataclasses import replace

    from vidcut import cutlist as cl_mod

    src, cl = reviewed
    cl_mod.save(replace(cl, reviewed=True), tmp_path / "talk.cutlist.json")
    assert cli.main(["render", str(src), "--srt"]) == 0
    assert "subtitles talk.edited.srt (1 cues)" in capsys.readouterr().out
    # "gone" was said in the cut silence, so it isn't in the edit
    srt = (tmp_path / "talk.edited.srt").read_text("utf-8")
    assert srt == "1\n00:00:00,000 --> 00:00:00,800\nHello there.\n\n"
    log = json.loads((tmp_path / "talk.edited.mp4.render.json").read_text())
    assert log["subtitles"] == {"name": "talk.edited.srt", "cues": 1, "offset": 0.0}


def test_subtitles_start_after_a_title_card(tmp_path, capsys, reviewed, spoken, monkeypatch):
    from dataclasses import replace

    from test_render import stand_in_card

    from vidcut import cutlist as cl_mod
    from vidcut import render

    src, cl = reviewed
    cl_mod.save(replace(cl, reviewed=True), tmp_path / "talk.cutlist.json")
    monkeypatch.setattr(render.cards, "render_card",
                        lambda title, out, fmt, subtitle="": stand_in_card(out, fmt))  # fmt: skip
    assert cli.main(["render", str(src), "--srt", "--title", "Intro"]) == 0
    srt = (tmp_path / "talk.edited.srt").read_text("utf-8")
    assert srt.startswith("1\n00:00:03,000 --> 00:00:03,800\n")


def test_an_existing_srt_is_refused_before_rendering(tmp_path, capsys, reviewed, spoken):
    from dataclasses import replace

    from vidcut import cutlist as cl_mod

    src, cl = reviewed
    cl_mod.save(replace(cl, reviewed=True), tmp_path / "talk.cutlist.json")
    (tmp_path / "talk.edited.srt").write_text("mine")
    assert cli.main(["render", str(src), "--srt"]) == 2
    assert "talk.edited.srt already exists" in capsys.readouterr().err
    assert not (tmp_path / "talk.edited.mp4").exists()
    assert (tmp_path / "talk.edited.srt").read_text() == "mine"


@pytest.mark.parametrize(("recorded", "given", "used"), [
    ("base@1a2b3c4d", None, "base"),
    ("base@1a2b3c4d", "small", "small"),
    (None, None, "small"),
])  # fmt: skip
def test_review_uses_the_transcript_the_cut_list_came_from(
    tmp_path, capsys, reviewed, monkeypatch, recorded, given, used
):
    from dataclasses import replace

    from vidcut import cutlist as cl_mod

    src, cl = reviewed
    cl_mod.save(replace(cl, transcript=recorded), tmp_path / "talk.cutlist.json")
    asked = []
    t = Transcript("small", "en", 2.0, ())
    monkeypatch.setattr(cli.review.work, "get_transcript",
                        lambda src, model, root: asked.append(model) or (t, True))  # fmt: skip
    args = ["review", str(src)] + (["--model", given] if given else [])
    assert cli.main(args) == 0
    assert asked == [used]
