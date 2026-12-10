import json

import pytest

from vidcut import cutlist
from vidcut.cutlist import CutListError, Source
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
        (lambda d: d.update(format=2), "format"),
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
