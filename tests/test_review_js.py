"""The review page's JavaScript, run under Node, against the Python rules it has to follow."""

import json
import os
import random
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from vidcut import cutlist, review
from vidcut.cutlist import Chapter, Clip, Cut, CutList, Source
from vidcut.transcribe import Word

NODE = shutil.which("node")
RUNNER = Path(__file__).with_name("review_check.js")
SCRIPT = review.TEMPLATE_DIR / "review.js"

# CI sets VIDCUT_REQUIRE_NODE so these fail there instead of quietly skipping
pytestmark = pytest.mark.skipif(
    NODE is None and not os.environ.get("VIDCUT_REQUIRE_NODE"), reason="needs Node.js"
)

KINDS = ["silence", "filler", "filler-review"]


def random_list(rng: random.Random, n: int) -> CutList:
    duration = round(rng.uniform(5, 600), 3)
    cuts = []
    for i in range(n):
        start = rng.uniform(0, duration - 0.01)
        if rng.random() < 0.15:
            start = 0.0
        length = rng.choice([0.03, 0.09, 0.1, 0.11, rng.uniform(0.05, 4.0)])
        end = min(start + length, duration)
        if rng.random() < 0.05:  # runs to the very end of the file
            start, end = max(duration - length, 0.0), duration
        kind = rng.choice(KINDS)
        reason = rng.choice(["1.3 s below -48 dBFS", '"um", cut at quiet edges', "ünï   ✓"])
        cuts.append(Cut(f"{kind}-{i + 1}", start, end, kind, reason, rng.choice(["cut", "keep"])))
    # touching and overlapping neighbours (no room for one after a cut that ends the file)
    if n and rng.random() < 0.5 and cuts[0].end < duration:
        c = cuts[0]
        cuts.append(Cut("silence-900", c.end, min(c.end + 0.5, duration), "silence", "", "cut"))
        cuts.append(Cut("silence-901", c.start, c.end, "silence", "", "cut"))
    starts = sorted(rng.sample(range(int(duration * 10)), rng.randint(0, 6)))
    chapters = tuple(
        Chapter(
            f"chapter-{i + 1}",
            t / 10,
            rng.choice(["Intro", "ٹیسٹ", "</script>"]),
            rng.random() < 0.5,
        )
        for i, t in enumerate(starts)
    )
    clips = tuple(
        Clip(f"clip-{i + 1}", 1.0, duration, "A whole point", "self-contained", rng.random() < 0.5)
        for i in range(rng.randint(0, 2))
    )
    reviewed = rng.random() < 0.5
    source = Source("talk.mp4", "b" * 64, duration)
    return CutList(source, reviewed, tuple(cuts), chapters, clips)


def random_words(rng: random.Random, duration: float) -> list[Word]:
    words, t = [], 0.0
    while t < duration - 0.5:
        length = rng.uniform(0.1, 0.5)
        words.append(Word(t, t + length, rng.choice([" so", " um", " uh,", " data"]), 0.9))
        t += length + rng.choice([0.0, 0.0, 0.3, 1.5])
    return words


def run_page(cases: list[dict]) -> list[dict]:
    done = subprocess.run(
        [NODE or "node", str(RUNNER), str(SCRIPT)],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=True,
    )
    return json.loads(done.stdout)


@pytest.fixture(scope="module")
def results():
    rng = random.Random(7)
    lists = [random_list(rng, n) for n in [0, 1, 2, 3, 5, 8, 20, 60, 200] * 4]
    lists.append(CutList(Source("x.mp4", "c" * 64, 10.0), False, ()))
    cases, expected = [], []
    for cl in lists:
        words = random_words(rng, cl.source.duration)
        flip = [x.id for x in (*cl.cuts, *cl.chapters, *cl.clips) if rng.random() < 0.3]
        reviewed = rng.random() < 0.5
        owners = review.owners(words, cl.cuts)
        rows = [[w.start, w.end, w.text.strip(), o] for w, o in zip(words, owners, strict=True)]
        cases.append({
            "list": json.loads(cutlist.dumps(cl)),
            "words": rows,
            "minPiece": cutlist.MIN_PIECE,
            "flip": flip,
            "reviewed": reviewed,
        })  # fmt: skip
        cuts = tuple(
            replace(c, action={"cut": "keep", "keep": "cut"}[c.action]) if c.id in flip else c
            for c in cl.cuts
        )

        def toggled(xs, flip=flip):
            return tuple(replace(x, accepted=not x.accepted) if x.id in flip else x for x in xs)

        want = replace(
            cl, reviewed=reviewed, cuts=cuts, chapters=toggled(cl.chapters), clips=toggled(cl.clips)
        )
        expected.append((cl, want, owners))
    return list(zip(expected, run_page(cases), strict=True))


def test_page_totals_use_the_same_segments_as_render(results):
    for (cl, _, _), got in results:
        assert [tuple(s) for s in got["segments"]] == cutlist.segments(cl)
        want = cutlist.summary(cl)
        assert got["summary"]["kept"] == pytest.approx(want["kept"], abs=5e-4)
        assert got["summary"]["joins"] == want["joins"]
        assert got["summary"]["review"] == want["left_for_review"]


def test_saved_cut_list_changes_only_the_choices_made_on_the_page(results):
    flips = 0
    for (cl, want, _), got in results:
        assert cutlist.loads(got["saved"]) == want
        flips += sum(
            a.accepted != b.accepted for a, b in zip(cl.chapters, want.chapters, strict=True)
        )
    assert flips > 10  # chapters really were ticked and unticked in these cases


def test_every_cut_and_chapter_shows_once_in_the_transcript_in_time_order(results):
    for (cl, _, owners), got in results:
        gaps = [cid for kind, cid, _ in got["items"] if kind == "gap"]
        on_words = {cid for kind, cid, _ in got["items"] if kind == "word" and cid}
        heads = [cid for kind, cid, _ in got["items"] if kind == "chapter"]
        assert sorted(gaps + sorted(on_words)) == sorted(c.id for c in cl.cuts)
        assert heads == [c.id for c in cl.chapters]
        assert len(got["items"]) == len(owners) + len(gaps) + len(heads)
        starts = [s for _, _, s in got["items"]]
        assert starts == sorted(starts)


def test_a_broken_page_script_fails_these_tests(tmp_path):
    # the comparison is only worth something if a wrong rule shows up
    broken = tmp_path / "review.js"
    broken.write_text(
        SCRIPT.read_text("utf-8").replace("start - at >= minPiece", "start - at > minPiece"),
        "utf-8",
    )
    cl = CutList(
        Source("t.mp4", "d" * 64, 1.0), False, (Cut("silence-1", 0.1, 0.5, "silence", "", "cut"),)
    )
    case = {"list": json.loads(cutlist.dumps(cl)), "words": [], "minPiece": 0.1, "flip": [],
            "reviewed": False}  # fmt: skip
    good = run_page([case])[0]["segments"]
    done = subprocess.run(
        [NODE or "node", str(RUNNER), str(broken)], input=json.dumps([case]),
        capture_output=True, text=True, timeout=60, check=True,
    )  # fmt: skip
    assert [tuple(s) for s in good] == cutlist.segments(cl) == [(0.0, 0.1), (0.5, 1.0)]
    assert json.loads(done.stdout)[0]["segments"] != good


def node_eval(expr: str) -> object:
    code = f"const p = require({json.dumps(str(SCRIPT))}); console.log(JSON.stringify({expr}));"
    done = subprocess.run([NODE or "node", "-e", code], capture_output=True, text=True,
                          encoding="utf-8", timeout=60, check=True)  # fmt: skip
    return json.loads(done.stdout)


def test_after_saving_the_page_says_how_to_render_it():
    msg = node_eval('p.savedMessage("talk.cutlist.json", true, "my talk.mp4", true)')
    assert msg.startswith("Downloaded talk.cutlist.json, usually into your Downloads folder.")
    assert msg.endswith('vidcut render "my talk.mp4" "path/to/talk.cutlist.json"')
    msg = node_eval('p.savedMessage("edit.json", false, "talk.mp4", false)')
    assert msg == "Saved edit.json. It isn't marked reviewed yet, so render will refuse it."
