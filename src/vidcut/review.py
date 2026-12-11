"""The review page: one HTML file showing the transcript with the proposed cuts, where a person
switches each cut on or off and saves the result as a new cut list.

There is no server. The page is written next to the video and opened from disk. Everything
shown in it comes from a recording or from a file someone could edit, so it goes in as JSON data
that the page's script reads and sets with textContent. A Content-Security-Policy lets only the
page's own script and style run (pinned by hash) and blocks every network request.
"""

import base64
import bisect
import hashlib
import html
import json
import os
import re
from pathlib import Path

from vidcut import cutlist, detect, work
from vidcut.cutlist import Cut, CutList, CutListError
from vidcut.transcribe import Transcript, Word

TEMPLATE_DIR = Path(__file__).with_name("review")
# in every page this module writes; an existing file without it is never overwritten
MARK = b'<meta name="generator" content="vidcut review">'


def _source_hash(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"


def _data(obj: object) -> str:
    """JSON that is safe inside a <script> element: no '<', '>' or '&' can close it early."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


FILLER_KINDS = {"filler", "filler-review"}
NEAR = 0.6  # seconds between a filler cut's middle and the filler word's middle


def owners(words: list[Word], cuts: tuple[Cut, ...]) -> list[str | None]:
    """The id of the cut each word is shown under, or None.

    Whisper's word times run about 0.2 s late, and detection moves each filler cut onto the
    quiet edges it hears in the audio. Matched by time alone, a filler cut lands on the word
    before the "um". So a filler cut takes the nearest filler word, and any other cut takes the
    words whose middle it holds.
    """
    out: list[str | None] = [None] * len(words)
    mids = [(w.start + w.end) / 2 for w in words]
    for c in cuts:
        if c.kind not in FILLER_KINDS:
            continue
        middle = (c.start + c.end) / 2
        lo, hi = bisect.bisect_left(mids, middle - NEAR), bisect.bisect_right(mids, middle + NEAR)
        free = [i for i in range(lo, hi) if out[i] is None and detect.is_filler(words[i].text)]
        if free:
            out[min(free, key=lambda i: abs(mids[i] - middle))] = c.id

    rest = sorted((c for c in cuts if c.kind not in FILLER_KINDS), key=lambda c: (c.start, c.end))
    starts = [c.start for c in rest]
    for i, m in enumerate(mids):
        j = bisect.bisect_right(starts, m) - 1
        if out[i] is None and j >= 0 and m < rest[j].end:
            out[i] = rest[j].id
    return out


def page(cl: CutList, transcript: Transcript | None, save_as: str) -> str:
    template = (TEMPLATE_DIR / "page.html").read_text("utf-8")
    style = (TEMPLATE_DIR / "page.css").read_text("utf-8")
    script = (TEMPLATE_DIR / "review.js").read_text("utf-8")
    words = []
    if transcript:
        ws = transcript.words
        words = [
            [round(w.start, 3), round(w.end, 3), w.text.strip(), cut]
            for w, cut in zip(ws, owners(ws, cl.cuts), strict=True)
        ]
    data = {
        "cutlist": json.loads(cutlist.dumps(cl)),
        "words": words,
        "save_as": save_as,
        "min_piece": cutlist.MIN_PIECE,
    }
    csp = (
        f"default-src 'none'; script-src {_source_hash(script)}; "
        f"style-src {_source_hash(style)}; base-uri 'none'; form-action 'none'"
    )
    parts = {
        "CSP": csp,
        "TITLE": html.escape(f"Review: {cl.source.name}"),
        "STYLE": style,
        "DATA": _data(data),
        "SCRIPT": script,
    }
    # one pass, so text inside the data can never be read as another placeholder
    return re.sub(r"\{\{([A-Z]+)\}\}", lambda m: parts[m.group(1)], template)


def default_output(src: Path) -> Path:
    return src.with_name(src.stem + ".review.html")


def ours(path: Path) -> bool:
    """Whether path is a page vidcut review wrote."""
    try:
        with path.open("rb") as f:
            return MARK in f.read(1024)
    except OSError:
        return False


def run(
    src: Path,
    cl_path: Path,
    out: Path | None = None,
    model: str = "small",
    root: Path = work.WORK_DIR,
    force: bool = False,
) -> tuple[Path, CutList]:
    out = out or default_output(src)
    if not out.parent.is_dir():
        raise CutListError(f"{out.parent}: no such folder")
    if out.resolve() in (src.resolve(), cl_path.resolve()):
        raise CutListError(f"{out}: would overwrite the video or the cut list")
    if out.exists() and not force and not ours(out):
        raise CutListError(
            f"{out} already exists and isn't a review page; use --force to replace it"
        )
    cl = cutlist.load(cl_path)
    if not cutlist.matches(cl, work.file_hash(src)):
        raise CutListError(f"{cl_path} was made for a different file than {src.name}")
    transcript, _ = work.get_transcript(src, model, root)
    part = out.with_name(out.name + ".part")
    part.write_text(page(cl, transcript, cl_path.name), encoding="utf-8", newline="\n")
    os.replace(part, out)
    return out, cl
