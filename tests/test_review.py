import base64
import hashlib
import json
import re

import pytest

from vidcut import cutlist, review, work
from vidcut.cutlist import Cut, CutListError, Source
from vidcut.detect import Range
from vidcut.transcribe import Segment, Transcript, Word

HOSTILE = "</script><script>alert(1)</script><!-- {{SCRIPT}} &amp;"


def transcript(*words: tuple[float, float, str]) -> Transcript:
    ws = tuple(Word(s, e, t, 0.9) for s, e, t in words)
    return Transcript("small", "en", 60.0, (Segment(0.0, 60.0, " ".join(w.text for w in ws), ws),))


@pytest.fixture
def cl():
    return cutlist.build(
        Source("talk <b>1</b>.mp4", "a" * 64, 60.0),
        [Range(10.0, 11.5, "silence", "1.5 s quiet"), Range(20.0, 20.2, "filler", HOSTILE)],
    )


def blocks(page: str, tag: str) -> list[str]:
    return re.findall(rf"<{tag}[^>]*>(.*?)</{tag}>", page, re.S)


def sha(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


def test_untrusted_text_stays_inside_the_data_block(cl):
    page = review.page(cl, transcript((20.0, 20.2, HOSTILE), (21.0, 21.5, "okay")), "x.json")
    # the only script elements are the page's own two
    assert page.count("<script") == 2 and page.count("</script>") == 2
    assert "alert(1)" not in page.replace(blocks(page, "script")[0], "")
    data = json.loads(blocks(page, "script")[0])
    assert data["words"][0] == [20.0, 20.2, HOSTILE, None]
    assert data["cutlist"]["cuts"][1]["reason"] == HOSTILE
    assert "<title>Review: talk &lt;b&gt;1&lt;/b&gt;.mp4</title>" in page


def test_page_data_round_trips_to_the_same_cut_list(cl):
    data = json.loads(blocks(review.page(cl, None, "talk.cutlist.json"), "script")[0])
    assert cutlist.loads(json.dumps(data["cutlist"])) == cl
    assert data["words"] == [] and data["save_as"] == "talk.cutlist.json"
    assert data["min_piece"] == cutlist.MIN_PIECE


def test_csp_allows_only_the_pages_own_script_and_style(cl):
    page = review.page(cl, None, "x.json")
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', page).group(1)
    rules = dict(r.strip().split(" ", 1) for r in csp.split(";"))
    assert rules["default-src"] == "'none'"
    assert rules["script-src"] == sha(blocks(page, "script")[1])
    assert rules["style-src"] == sha(blocks(page, "style")[0])
    assert rules["base-uri"] == rules["form-action"] == "'none'"
    # the policy comes before anything it governs
    assert page.index("Content-Security-Policy") < page.index("<style")


def test_page_loads_nothing_and_writes_no_markup():
    for name in ("page.html", "page.css", "review.js"):
        text = (review.TEMPLATE_DIR / name).read_text("utf-8")
        assert not re.search(r"https?:|url\(|@import|src=", text), name
    js = (review.TEMPLATE_DIR / "review.js").read_text("utf-8")
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "fetch(",
    ):
        assert sink not in js
    assert "</script" not in js.lower()


@pytest.fixture
def files(tmp_path, cl, monkeypatch):
    src = tmp_path / "talk.mp4"
    src.write_bytes(b"not really a video")
    good = cutlist.CutList(Source("talk.mp4", work.file_hash(src), 60.0), False, cl.cuts)
    path = tmp_path / "talk.cutlist.json"
    cutlist.save(good, path)
    monkeypatch.setattr(work, "get_transcript", lambda *a, **k: (transcript((1, 2, "hi")), True))
    return src, path


def test_run_writes_the_page_next_to_the_video(files):
    src, path = files
    out, cl = review.run(src, path)
    assert out == src.with_name("talk.review.html")
    assert len(cl.cuts) == 2
    assert json.loads(blocks(out.read_text("utf-8"), "script")[0])["words"] == [[1, 2, "hi", None]]
    assert sorted(p.name for p in src.parent.iterdir()) == [
        "talk.cutlist.json", "talk.mp4", "talk.review.html"
    ]  # fmt: skip


def test_run_refuses_a_cut_list_for_another_file(files):
    src, path = files
    src.write_bytes(b"a different recording")
    with pytest.raises(CutListError, match="different file"):
        review.run(src, path)
    assert not src.with_name("talk.review.html").exists()


@pytest.mark.parametrize("target", ["src", "cutlist"])
def test_run_refuses_to_overwrite_its_inputs(files, target):
    src, path = files
    before = (src.read_bytes(), path.read_bytes())
    with pytest.raises(CutListError, match="overwrite"):
        review.run(src, path, src if target == "src" else path)
    assert (src.read_bytes(), path.read_bytes()) == before


def words(*spec: tuple[float, float, str]) -> list[Word]:
    return [Word(s, e, t, 0.9) for s, e, t in spec]


def test_a_filler_cut_is_shown_on_the_filler_not_the_word_whisper_puts_there():
    # from the 3.5 minute test recording: Whisper's times run late, so "keep" covers most of
    # the cut that detection placed on the "um"
    ws = words((40.74, 41.0, " We"), (41.0, 41.24, " keep"), (41.24, 41.56, " um"),
               (41.56, 41.82, " every"))  # fmt: skip
    cut = Cut("filler-2", 41.07, 41.34, "filler", '"um"', "cut")
    assert review.owners(ws, (cut,)) == [None, None, "filler-2", None]


def test_each_filler_cut_takes_its_own_filler_word():
    ws = words((1.0, 1.2, "uh,"), (1.3, 1.5, "Um"), (5.0, 5.2, "so"))
    cuts = (
        Cut("filler-1", 0.95, 1.15, "filler", "", "cut"),
        Cut("filler-review-1", 1.25, 1.45, "filler-review", "", "keep"),
        Cut("filler-2", 4.9, 5.1, "filler", "", "cut"),  # no filler word near: a marker instead
    )
    assert review.owners(ws, cuts) == ["filler-1", "filler-review-1", None]


def test_other_cuts_hold_the_words_whose_middle_they_cover():
    ws = words((0.0, 0.4, "a"), (0.9, 1.3, "b"), (1.6, 2.4, "c"), (3.0, 3.2, "d"))
    cuts = (Cut("silence-1", 1.0, 2.1, "silence", "", "cut"),)
    assert review.owners(ws, cuts) == [None, "silence-1", "silence-1", None]
    assert review.owners([], cuts) == [] and review.owners(ws, ()) == [None] * 4


def test_run_replaces_its_own_page_but_no_other_file(files):
    src, path = files
    out, _ = review.run(src, path)
    first = out.read_bytes()
    assert review.ours(out)
    out.write_bytes(first.replace(b"hi", b"old"))
    review.run(src, path)  # an earlier review page is replaced
    assert out.read_bytes() == first

    notes = src.with_name("notes.html")
    notes.write_text("<p>my notes</p>")
    with pytest.raises(CutListError, match="isn't a review page"):
        review.run(src, path, notes)
    assert notes.read_text() == "<p>my notes</p>"
    review.run(src, path, notes, force=True)
    assert review.ours(notes)
