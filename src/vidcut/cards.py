"""Title cards: short animated cards rendered locally by HyperFrames (HTML, GSAP, headless Chrome).

    render_card("Why the tests failed", Path("card.mkv"), Format(1280, 720, 30.0, 48000, 2))

Titles come from a transcript or a language model, so they're treated as hostile. A title goes to
HyperFrames in a JSON variables file and the template sets it with textContent: it is only ever
text, never HTML. Nothing in a card render touches the network. GSAP is fetched once and checked
by hash, and the template declares its own font face so HyperFrames doesn't download fonts.
"""

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import imageio_ffmpeg

from vidcut import encode

HYPERFRAMES = "hyperframes@0.10.7"
TEMPLATE = Path(__file__).parent / "cards" / "title.html"
TOOLS_DIR = Path(__file__).resolve().parents[2] / ".tools"
CHROME_DIR = Path.home() / ".cache" / "hyperframes" / "chrome" / "chrome-headless-shell"
SECONDS = 3.0  # the template's data-duration
MAX_TITLE = 120
MAX_SUBTITLE = 160
MAX_DOWNLOAD = 10 * 1024 * 1024
# ffmpeg's default layout for each channel count, for the silent track
# swscale's name for each of ffmpeg's colour matrix numbers
MATRICES = {1: "bt709", 4: "fcc", 5: "bt601", 6: "smpte170m", 7: "smpte240m", 9: "bt2020"}
LAYOUTS = {1: "mono", 2: "stereo", 3: "2.1", 4: "quad", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}

# GSAP isn't committed: its Standard licence allows use but says nothing about redistribution, so
# it's fetched from npm once, like the speech models, and checked twice.
GSAP_VERSION = "3.15.0"
GSAP_URL = f"https://registry.npmjs.org/gsap/-/gsap-{GSAP_VERSION}.tgz"
GSAP_SHA512 = (
    "dMW4CWBTUK1AEEDeZc1g4xpPGIrSf9fJF960qbTZmN/QwZIWY5wgliS6JWl9/25fpTGJrMRtSjGtOmPnfjZB+A=="
)
GSAP_MEMBER = "package/dist/gsap.min.js"
GSAP_SHA256 = "92bb9a96476f983d212a2bc4f54c889039c1696dd4461d40a736860938570fbb"


class CardError(RuntimeError):
    pass


@dataclass(frozen=True)
class Format:
    """What the card has to match to be joined to the edit."""

    width: int
    height: int
    fps: float
    rate: int
    channels: int
    color: tuple[int, int, int, int] = (0, 2, 2, 2)  # the source's, as probe reports it


def clean(text: str, limit: int, where: str, required: bool = True) -> str:
    text = text.strip()
    if required and not text:
        raise CardError(f"{where}: empty")
    if len(text) > limit:
        raise CardError(f"{where}: longer than {limit} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise CardError(f"{where}: contains control characters")
    return text


def _download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(MAX_DOWNLOAD + 1)
    except (urllib.error.URLError, TimeoutError) as e:
        raise CardError(f"cannot download {url}: {e}") from e
    if len(data) > MAX_DOWNLOAD:
        raise CardError(f"{url}: larger than {MAX_DOWNLOAD} bytes")
    return data


def gsap(root: Path = TOOLS_DIR) -> Path:
    """The pinned gsap.min.js, downloaded on first use and checked by hash every time."""
    path = root / f"gsap-{GSAP_VERSION}.min.js"
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == GSAP_SHA256:
        return path
    data = _download(GSAP_URL)
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != GSAP_SHA512:
        raise CardError("GSAP package doesn't match its pinned SHA-512")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            member = tar.getmember(GSAP_MEMBER)
            if not member.isfile():
                raise CardError(f"GSAP package: {GSAP_MEMBER} is not a plain file")
            body = tar.extractfile(member).read()
    except (tarfile.TarError, KeyError) as e:
        raise CardError(f"GSAP package: cannot read {GSAP_MEMBER} ({e})") from e
    if hashlib.sha256(body).hexdigest() != GSAP_SHA256:
        raise CardError("gsap.min.js doesn't match its pinned SHA-256")
    root.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(body)
    os.replace(part, path)
    return path


def _npx() -> list[str] | None:
    """How to run npx without a shell.

    On Windows npx is a .cmd file, and Python runs those through cmd.exe, which re-parses the
    arguments. Running npm's own npx-cli.js with node.exe avoids cmd.exe entirely.
    """
    node = shutil.which("node")
    if os.name == "nt":
        cli = Path(node).parent / "node_modules" / "npm" / "bin" / "npx-cli.js" if node else None
        return [node, str(cli)] if cli and cli.is_file() else None
    npx = shutil.which("npx")
    return [npx] if npx else None


def ffmpeg_dir(root: Path = TOOLS_DIR) -> Path | None:
    """A folder holding ffmpeg and ffprobe for HyperFrames, or None if they're on PATH already."""
    if shutil.which("ffprobe") and shutil.which("ffmpeg"):
        return None
    exe = ".exe" if os.name == "nt" else ""
    for d in sorted(root.glob("ffmpeg-*/bin")):
        if (d / f"ffprobe{exe}").is_file() and (d / f"ffmpeg{exe}").is_file():
            return d
    raise CardError(f"HyperFrames needs ffmpeg and ffprobe on PATH or in {root}/ffmpeg-*/bin")


def missing() -> str | None:
    """Why cards can't be rendered here, or None if they can."""
    if _npx() is None:
        return "Node.js (npx) not found; title cards need it for HyperFrames"
    try:
        ffmpeg_dir()
    except CardError as e:
        return str(e)
    return None


def chrome_version() -> str:
    versions = sorted(p.name.split("-", 1)[-1] for p in CHROME_DIR.glob("*-*") if p.is_dir())
    return versions[-1] if versions else "unknown"


def hyperframes_command(project: Path, out: Path, variables: Path) -> list[str]:
    npx = _npx()
    if npx is None:
        raise CardError("Node.js (npx) not found; title cards need it for HyperFrames")
    return [
        *npx, "--yes", HYPERFRAMES, "render", str(project),
        "-o", str(out),
        "--variables", str(variables), "--strict-variables",
        "--fps", "30", "-q", "standard", "-w", "2",
        "--refuse-outside-files", "--no-best-effort", "--quiet",
    ]  # fmt: skip


def _layout(channels: int) -> str:
    if channels not in LAYOUTS:
        raise CardError(f"no audio layout for {channels} channels")
    return LAYOUTS[channels]


def convert_command(raw: Path, out: Path, fmt: Format) -> list[str]:
    """The card at the edit's size and frame rate, with a silent track in its audio format."""
    w, h = int(fmt.width), int(fmt.height)
    rng, space = int(fmt.color[0]), int(fmt.color[1])
    # Pixels in the matrix a player will use for the source (an untagged one is read as BT.709
    # from 720 lines up, BT.601 below), then the source's own tags, so the card's H.264 headers
    # match the edit's and it can be joined by stream copy.
    matrix = MATRICES.get(space, "bt709" if h >= 720 else "bt601")
    full = rng == 2
    # as an exact fraction: 29.970030 frames a second drifts against a 30000/1001 source
    fps = Fraction(float(fmt.fps)).limit_denominator(1001)
    video = (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease:"
        f"out_color_matrix={matrix}:out_range={'pc' if full else 'tv'},"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x11151a,"
        f"fps={fps.numerator}/{fps.denominator},format=yuv420p,setsar=1,{encode.color(fmt.color)}"
    )
    silence = f"anullsrc=r={int(fmt.rate)}:cl={_layout(fmt.channels)}"
    pcm = out.suffix.lower() in {".mkv", ".wav"}
    return [
        imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-protocol_whitelist", "file", "-i", str(raw),
        "-f", "lavfi", "-i", silence,
        "-map", "0:v", "-map", "1:a", "-t", f"{SECONDS:.3f}", "-vf", video,
        *encode.VIDEO,
        *(["-c:a", "pcm_s16le"] if pcm else ["-c:a", "aac", "-b:a", "192k"]),
        str(out.resolve()),
    ]  # fmt: skip


def _run(args: list[str], what: str, timeout: float, env: dict | None = None) -> None:
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as e:
        raise CardError(f"{what} gave up after {timeout:.0f} s") from e
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines() or ["no message"]
        raise CardError(f"{what} failed (exit {done.returncode}): {lines[-1][:300]}")


def hyperframes_env(root: Path = TOOLS_DIR) -> dict[str, str]:
    """Environment for a HyperFrames render: telemetry off, and the portable ffmpeg and ffprobe
    handed over by path (PATH alone wasn't enough on Windows)."""
    env = {**os.environ, "HYPERFRAMES_NO_TELEMETRY": "1"}
    tools = ffmpeg_dir(root)
    if tools:
        exe = ".exe" if os.name == "nt" else ""
        env["HYPERFRAMES_FFMPEG_PATH"] = str(tools / f"ffmpeg{exe}")
        env["HYPERFRAMES_FFPROBE_PATH"] = str(tools / f"ffprobe{exe}")
        env["PATH"] = f"{tools}{os.pathsep}{env.get('PATH', '')}"
    return env


def render_card(
    title: str,
    out: Path,
    fmt: Format,
    subtitle: str = "",
    timeout: float = 600,
    root: Path = TOOLS_DIR,
) -> dict:
    """Render a title card to out and return what made it (versions, time taken)."""
    started = time.monotonic()
    values = {
        "title": clean(title, MAX_TITLE, "title"),
        "subtitle": clean(subtitle, MAX_SUBTITLE, "subtitle", required=False),
    }
    reason = missing()
    if reason:
        raise CardError(reason)
    script = gsap(root)
    env = hyperframes_env(root)

    with tempfile.TemporaryDirectory(prefix="vidcut-card-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        project = folder / "card"
        project.mkdir()
        shutil.copyfile(TEMPLATE, project / "index.html")
        shutil.copyfile(script, project / "gsap.min.js")
        variables = folder / "variables.json"
        variables.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
        raw = folder / "raw.mp4"
        _run(hyperframes_command(project, raw, variables), "HyperFrames", timeout, env)
        if not raw.is_file():
            raise CardError("HyperFrames finished without writing the card")

        part = out.with_name(f"{out.stem}.part{out.suffix}")
        try:
            _run(convert_command(raw, part, fmt), "ffmpeg", timeout)
            os.replace(part, out)
        finally:
            part.unlink(missing_ok=True)
    return {
        "hyperframes": HYPERFRAMES,
        "chrome": chrome_version(),
        "gsap": GSAP_VERSION,
        "seconds": round(time.monotonic() - started, 1),
    }
