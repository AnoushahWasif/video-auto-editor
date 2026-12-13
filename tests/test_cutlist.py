import json

import pytest

from vidcut import cutlist
from vidcut.cutlist import Chapter, Clip, CutListError, Source
from vidcut.detect import Range

SHA = "a" * 64
SOURCE = Source("talk.mp4", SHA, 60.0)
RANGES = [
    Range(30.0, 30.3, "filler-review", '"um", no clean edge: check by ear'),
    Range(10.0, 11.5, "silence", "1.8 s below -48 dBFS"),
    Range(20.0, 20.2, "filler", '"uh", cut at quiet edges'),
    Range(40.0, 41.0, "silence", "1.3 s below -48 dBFS"),
]


@pytest.fixture
def cl():
    return cutlist.build(SOURCE, RANGES)


def raw(cl):
    return json.loads(cutlist.dumps(cl))


def test_build_orders_numbers_and_sets_actions(cl):
    assert [c.id for c in cl.cuts] == ["silence-1", "filler-1", "filler-review-1", "silence-2"]
    assert [c.action for c in cl.cuts] == ["cut", "cut", "keep", "cut"]
    assert cl.reviewed is False


def test_round_trip(tmp_path, cl):
    cutlist.save(cl, tmp_path / "talk.cutlist.json")
    assert cutlist.load(tmp_path / "talk.cutlist.json") == cl
    assert [p.name for p in tmp_path.iterdir()] == ["talk.cutlist.json"]


def test_matches_checks_the_hash(cl):
    assert cutlist.matches(cl, SHA)
    assert not cutlist.matches(cl, "b" * 64)


def test_empty_cut_list_is_fine():
    cl = cutlist.build(SOURCE, [])
    assert cutlist.loads(cutlist.dumps(cl)) == cl


def edit(cl, change):
    data = raw(cl)
    change(data)
    return json.dumps(data)


def cut0(**fields):
    return lambda d: d["cuts"][0].update(fields)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(format=3), "format"),
        (lambda d: d.update(format=0), "format"),
        (lambda d: d.update(format=True), "format"),
        (lambda d: d.update(extra=1), "unknown"),
        (lambda d: d.pop("reviewed"), "missing"),
        (lambda d: d.update(reviewed="yes"), "reviewed"),
        (lambda d: d["source"].update(sha256="A" * 64), "sha256"),
        (lambda d: d["source"].update(sha256="a" * 63), "sha256"),
        (lambda d: d["source"].update(duration=0), "duration"),
        (lambda d: d["source"].update(duration="60"), "not a number"),
        (lambda d: d["source"].update(path="/etc/passwd"), "unknown"),
        (lambda d: d["source"].update(name="x" * 300), "too long"),
        (lambda d: d.update(cuts={}), "list"),
        (cut0(start=-1), "not inside"),
        (cut0(end=61), "not inside"),
        (cut0(start=12, end=11), "not inside"),
        (cut0(start=5, end=5), "not inside"),
        (cut0(start=None), "not a number"),
        (cut0(end=True), "not a number"),
        (cut0(kind="music"), "kind"),
        (cut0(kind=["silence"]), "kind"),
        (cut0(action="delete"), "action"),
        (cut0(action={"cut": 1}), "action"),
        (cut0(reason="x" * 301), "too long"),
        (cut0(reason="line one\nline two"), "control"),
        (cut0(id="silence-1; rm -rf /"), "id"),
        (cut0(id="filler-1"), "repeated"),
        (cut0(filter="volume=0"), "unknown"),
        (lambda d: d["cuts"].append("silence"), "object"),
    ],
)
def test_tampered_cut_list_is_refused(cl, change, message):
    with pytest.raises(CutListError, match=message):
        cutlist.loads(edit(cl, change))


def test_nan_is_refused(cl):
    text = cutlist.dumps(cl).replace('"start": 10.0', '"start": NaN', 1)
    with pytest.raises(CutListError, match="not a number"):
        cutlist.loads(text)


@pytest.mark.parametrize("text", ["", "[]", "{", "null", "[" * 100_000])
def test_not_a_cut_list(text):
    with pytest.raises(CutListError):
        cutlist.loads(text)


def test_too_many_cuts(cl, monkeypatch):
    monkeypatch.setattr(cutlist, "MAX_CUTS", 3)
    with pytest.raises(CutListError, match="more than 3"):
        cutlist.loads(cutlist.dumps(cl))


def test_file_too_big(tmp_path, cl, monkeypatch):
    path = tmp_path / "c.json"
    cutlist.save(cl, path)
    monkeypatch.setattr(cutlist, "MAX_BYTES", 100)
    with pytest.raises(CutListError, match="larger than 100 bytes"):
        cutlist.load(path)


def test_unreadable_file(tmp_path):
    (tmp_path / "c.json").write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(CutListError, match="cannot read"):
        cutlist.load(tmp_path / "c.json")
    with pytest.raises(CutListError, match="cannot read"):
        cutlist.load(tmp_path / "missing.json")


CHAPTERS = (
    Chapter("chapter-1", 0.0, "Why costs matter", False),
    Chapter("chapter-2", 25.5, "ٹیسٹ کیوں ناکام ہوئے", True),
)
CLIPS = (Clip("clip-1", 12.0, 40.0, "Attention is the cost", "a whole point in 28 s", False),)


@pytest.fixture
def full(cl):
    return cutlist.CutList(cl.source, cl.reviewed, cl.cuts, CHAPTERS, CLIPS)


def test_chapters_and_clips_round_trip(tmp_path, full):
    assert raw(full)["format"] == 2
    cutlist.save(full, tmp_path / "c.json")
    assert cutlist.load(tmp_path / "c.json") == full


def test_format_1_still_loads_with_no_chapters_or_clips(cl):
    data = raw(cl)
    data.update(format=1)
    del data["chapters"], data["clips"], data["transcript"]
    old = cutlist.loads(json.dumps(data))
    assert old == cl and old.chapters == () and old.clips == ()
    data["chapters"] = []  # format 1 never had them
    with pytest.raises(CutListError, match="unknown"):
        cutlist.loads(json.dumps(data))


def test_format_2_needs_both_lists(full):
    for key in ("chapters", "clips"):
        data = raw(full)
        del data[key]
        with pytest.raises(CutListError, match="missing"):
            cutlist.loads(json.dumps(data))


def chapter(i, **fields):
    return lambda d: d["chapters"][i].update(fields)


def clip0(**fields):
    return lambda d: d["clips"][0].update(fields)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (chapter(0, start=-0.1), "not inside"),
        (chapter(1, start=60.0), "not inside"),
        (chapter(1, start=0.0), "in order"),
        (lambda d: d["chapters"].reverse(), "in order"),
        (chapter(0, title=""), "empty"),
        (chapter(0, title="   "), "empty"),
        (chapter(0, title=" padded"), "spaces"),
        (chapter(0, title="x" * 121), "too long"),
        (chapter(0, title="line\nbreak"), "control"),
        (chapter(0, title="esc\x1b[31m"), "control"),
        (chapter(0, title="c1\x9b31m"), "control"),
        (chapter(0, title=["Why"]), "not text"),
        (chapter(0, accepted="yes"), "true or false"),
        (chapter(0, accepted=1), "true or false"),
        (chapter(0, id="clip-1"), "repeated"),  # ids are unique across the whole file
        (chapter(0, id="silence-1"), "repeated"),
        (chapter(0, end=5.0), "unknown"),
        (lambda d: d.update(chapters={}), "list"),
        (clip0(start=41.0), "not inside"),
        (clip0(end=60.5), "not inside"),
        (clip0(title="<b>ok</b>" * 20), "too long"),
        (clip0(reason="a\tb"), "control"),
        (clip0(accepted=None), "true or false"),
        (clip0(command="rm"), "unknown"),
        (lambda d: d["clips"].append(42), "object"),
    ],
)
def test_tampered_chapters_and_clips_are_refused(full, change, message):
    with pytest.raises(CutListError, match=message):
        cutlist.loads(edit(full, change))


def test_markup_in_a_title_is_kept_as_text(full):
    data = raw(full)
    data["chapters"][0]["title"] = "</script><img src=x onerror=alert(1)>"
    assert cutlist.loads(json.dumps(data)).chapters[0].title.startswith("</script>")


@pytest.mark.parametrize(("key", "limit"), [("chapters", "MAX_CHAPTERS"), ("clips", "MAX_CLIPS")])
def test_too_many_chapters_or_clips(full, monkeypatch, key, limit):
    monkeypatch.setattr(cutlist, limit, 0)
    with pytest.raises(CutListError, match=f"{key}: more than 0"):
        cutlist.loads(cutlist.dumps(full))


def test_the_transcript_it_came_from_round_trips(cl):
    from dataclasses import replace

    with_model = replace(cl, transcript="small@1a2b3c4d")
    assert cutlist.loads(cutlist.dumps(with_model)) == with_model
    assert cutlist.transcript_model(with_model) == "small"
    assert cutlist.transcript_model(cl) is None


def test_format_2_files_from_before_the_transcript_field_still_load(cl):
    data = raw(cl)
    del data["transcript"]
    assert cutlist.loads(json.dumps(data)) == cl


@pytest.mark.parametrize(
    "value", ["small", "small@XYZ", "../x@1a2b3c4d", "small@1a2b3c4d5", 5, "", "Small@1a2b3c4d"]
)
def test_a_malformed_transcript_field_is_refused(cl, value):
    data = raw(cl)
    data["transcript"] = value
    with pytest.raises(CutListError, match="transcript"):
        cutlist.loads(json.dumps(data))
