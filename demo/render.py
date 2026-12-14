"""Render the README's pipeline animation with HyperFrames and turn it into a GIF.

    uv run python demo/render.py        # writes docs/img/pipeline.gif

Uses the same pinned HyperFrames and hash-checked GSAP as title cards, and needs Node.js. The
animation shows real cuts and numbers from the 3.5 minute test recording (synthetic voice).
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from vidcut import cards, render  # noqa: E402

OUT = ROOT / "docs" / "img" / "pipeline.gif"
WIDTH, FPS = 720, 12


def main() -> None:
    reason = cards.missing()
    if reason:
        sys.exit(f"demo: {reason}")
    npx = cards._npx()
    with tempfile.TemporaryDirectory(prefix="vidcut-demo-") as tmp:
        project = Path(tmp) / "demo"
        project.mkdir()
        shutil.copyfile(ROOT / "demo" / "pipeline.html", project / "index.html")
        shutil.copyfile(cards.gsap(), project / "gsap.min.js")
        raw = Path(tmp) / "raw.mp4"
        subprocess.run(
            [*npx, "--yes", cards.HYPERFRAMES, "render", str(project), "-o", str(raw),
             "--fps", "30", "-q", "standard", "-w", "2",
             "--refuse-outside-files", "--no-best-effort", "--quiet"],
            env=cards.hyperframes_env(), check=True, timeout=900,
        )  # fmt: skip
        # one palette for the whole clip keeps the GIF small and the colours steady
        graph = (
            f"fps={FPS},scale={WIDTH}:-2:flags=lanczos,split[a][b];"
            "[a]palettegen=max_colors=64:stats_mode=diff[p];[b][p]paletteuse=dither=none"
        )
        OUT.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [render.ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(raw), "-filter_complex", graph, "-loop", "0", str(OUT)],
            check=True, timeout=300,
        )  # fmt: skip
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
