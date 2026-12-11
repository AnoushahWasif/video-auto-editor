"""The review page: one HTML file showing the transcript with the proposed cuts, where a person
switches each cut on or off and saves the result as a new cut list.

There is no server. The page is written next to the video and opened from disk. Everything
shown in it comes from a recording or from a file someone could edit, so it goes in as JSON data
that the page's script reads and sets with textContent. A Content-Security-Policy lets only the
page's own script and style run (pinned by hash) and blocks every network request.
"""

import base64
import hashlib
import html
import json
import os
import re
from pathlib import Path

from vidcut import cutlist, work
from vidcut.cutlist import CutList, CutListError
from vidcut.transcribe import Transcript

TEMPLATE_DIR = Path(__file__).with_name("review")


def _source_hash(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"


def _data(obj: object) -> str:
    """JSON that is safe inside a <script> element: no '<', '>' or '&' can close it early."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def page(cl: CutList, transcript: Transcript | None, save_as: str) -> str:
    template = (TEMPLATE_DIR / "page.html").read_text("utf-8")
    style = (TEMPLATE_DIR / "page.css").read_text("utf-8")
    script = (TEMPLATE_DIR / "review.js").read_text("utf-8")
    words = []
    if transcript:
        words = [[round(w.start, 3), round(w.end, 3), w.text.strip()] for w in transcript.words]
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


def run(
    src: Path,
    cl_path: Path,
    out: Path | None = None,
    model: str = "small",
    root: Path = work.WORK_DIR,
) -> tuple[Path, CutList]:
    out = out or default_output(src)
    if out.resolve() in (src.resolve(), cl_path.resolve()):
        raise CutListError(f"{out}: would overwrite the video or the cut list")
    cl = cutlist.load(cl_path)
    if not cutlist.matches(cl, work.file_hash(src)):
        raise CutListError(f"{cl_path} was made for a different file than {src.name}")
    transcript, _ = work.get_transcript(src, model, root)
    part = out.with_name(out.name + ".part")
    part.write_text(page(cl, transcript, cl_path.name), encoding="utf-8", newline="\n")
    os.replace(part, out)
    return out, cl
