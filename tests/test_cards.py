import base64
import hashlib
import io
import json
import os
import re
import tarfile

import av
import numpy as np
import pytest

from vidcut import cards
from vidcut.cards import CardError, Format

HTML = cards.TEMPLATE.read_text("utf-8")
# a title that turns the page red if it is ever parsed as HTML
HOSTILE = (
    "<style>body,#root{background:#ff0000 !important}</style>"
    "<img src=x onerror=\"document.body.style.background='#ff0000'\">"
)


def test_template_sets_titles_as_text_only():
    assert 'getElementById("title").textContent = title' in HTML
    assert 'getElementById("subtitle").textContent = subtitle' in HTML
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in HTML


def test_template_loads_nothing_from_the_network():
    assert not re.search(r"https?:|//[a-z]", HTML.replace("// ", ""))
    assert re.findall(r"<script src=\"([^\"]+)\"", HTML) == ["gsap.min.js"]
    # every font is declared in the template, so HyperFrames has none to fetch
    assert re.findall(r"font-family: ([^;]+);", HTML) == ['"VidcutCard"', '"VidcutCard"']
    assert "src: local(" in HTML and "url(" not in HTML


def test_template_declares_the_variables_we_send():
    declared = re.search(r"data-composition-variables='([^']+)'", HTML).group(1)
    assert {v["id"]: v["type"] for v in json.loads(declared)} == {
        "title": "string",
        "subtitle": "string",
    }


@pytest.mark.parametrize(
    ("text", "message"),
    [("", "empty"), ("   ", "empty"), ("x" * 121, "longer"), ("a\nb", "control"),
     ("a\x7fb", "control"), ("a\x1b[31m", "control")],
)  # fmt: skip
def test_bad_titles_are_refused(text, message):
    with pytest.raises(CardError, match=message):
        cards.clean(text, cards.MAX_TITLE, "title")


def test_titles_keep_any_language_and_markup_as_text():
    assert cards.clean("  ٹیسٹ کیوں ناکام ہوئے  ", 120, "title") == "ٹیسٹ کیوں ناکام ہوئے"
    assert cards.clean(HOSTILE, 200, "title") == HOSTILE
    assert cards.clean("", 10, "subtitle", required=False) == ""


def package(members: dict[str, bytes], symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, body in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
        if symlink:
            info = tarfile.TarInfo(symlink)
            info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tar.addfile(info)
    return buf.getvalue()


@pytest.fixture
def fake_registry(monkeypatch):
    """Serve a made-up GSAP package and pin its hashes, counting downloads."""
    body = b"/* GSAP stand-in */"
    calls = []

    def serve(data):
        digest = base64.b64encode(hashlib.sha512(data).digest()).decode()
        monkeypatch.setattr(cards, "GSAP_SHA512", digest)
        monkeypatch.setattr(cards, "_download", lambda url: calls.append(url) or data)

    monkeypatch.setattr(cards, "GSAP_SHA256", hashlib.sha256(body).hexdigest())
    serve(package({cards.GSAP_MEMBER: body}))
    return body, calls, serve


def test_gsap_is_downloaded_once_and_checked(tmp_path, fake_registry):
    body, calls, _ = fake_registry
    path = cards.gsap(tmp_path)
    assert path.read_bytes() == body
    assert cards.gsap(tmp_path) == path
    assert len(calls) == 1
    path.write_bytes(b"tampered")  # a changed copy is replaced, not used
    assert cards.gsap(tmp_path).read_bytes() == body
    assert len(calls) == 2


def test_gsap_package_with_the_wrong_sha512_is_refused(tmp_path, fake_registry, monkeypatch):
    monkeypatch.setattr(cards, "GSAP_SHA512", "x")
    with pytest.raises(CardError, match="SHA-512"):
        cards.gsap(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("members", "symlink", "message"),
    [
        ({cards.GSAP_MEMBER: b"something else"}, None, "SHA-256"),
        ({"package/other.js": b"x"}, None, "cannot read"),
        ({}, cards.GSAP_MEMBER, "not a plain file"),
    ],
)
def test_gsap_package_contents_are_checked(tmp_path, fake_registry, members, symlink, message):
    _, _, serve = fake_registry
    serve(package(members, symlink))
    with pytest.raises(CardError, match=message):
        cards.gsap(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_download_size_is_capped(monkeypatch):
    class Big(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(cards, "MAX_DOWNLOAD", 10)
    monkeypatch.setattr(cards.urllib.request, "urlopen", lambda url, timeout: Big(b"x" * 11))
    with pytest.raises(CardError, match="larger than 10 bytes"):
        cards._download("https://example.invalid/x.tgz")


def test_hyperframes_gets_paths_only(tmp_path, monkeypatch):
    monkeypatch.setattr(cards, "_npx", lambda: ["node", "npx-cli.js"])
    args = cards.hyperframes_command(tmp_path / "p", tmp_path / "o.mp4", tmp_path / "v.json")
    assert args[:4] == ["node", "npx-cli.js", "--yes", "hyperframes@0.10.7"]
    for flag in ("--strict-variables", "--refuse-outside-files", "--no-best-effort"):
        assert flag in args


def test_no_node_means_no_cards(tmp_path, monkeypatch):
    monkeypatch.setattr(cards, "_npx", lambda: None)
    assert "Node.js" in cards.missing()
    with pytest.raises(CardError, match="Node.js"):
        cards.render_card("Title", tmp_path / "card.mkv", Format(64, 48, 10, 16000, 1))
    assert list(tmp_path.iterdir()) == []


def test_convert_command_is_numbers_only(tmp_path):
    args = cards.convert_command(
        tmp_path / "raw.mp4", tmp_path / "c.mkv", Format(1280, 720, 30000 / 1001, 48000, 2)
    )
    graph = args[args.index("-vf") + 1]
    assert graph == (
        "scale=1280:720:force_original_aspect_ratio=decrease:out_color_matrix=bt709:out_range=tv,"
        "pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=0x11151a,fps=30000/1001,format=yuv420p,setsar=1,"
        "setparams=range=0:color_primaries=2:color_trc=2:colorspace=2"
    )
    assert "anullsrc=r=48000:cl=stereo" in args
    assert args[args.index("-c:a") + 1] == "pcm_s16le"


@pytest.mark.parametrize(
    ("height", "color", "matrix", "out_range"),
    [
        (480, (0, 2, 2, 2), "bt601", "tv"),  # untagged SD is read as BT.601
        (720, (0, 2, 2, 2), "bt709", "tv"),  # untagged HD as BT.709
        (480, (1, 1, 1, 1), "bt709", "tv"),  # tagged: use the tag
        (1080, (2, 5, 5, 6), "bt601", "pc"),  # full range
    ],
)
def test_card_pixels_follow_the_source_colours(tmp_path, height, color, matrix, out_range):
    fmt = Format(640, height, 30.0, 48000, 2, color)
    graph = cards.convert_command(tmp_path / "raw.mp4", tmp_path / "c.mkv", fmt)
    assert f"out_color_matrix={matrix}:out_range={out_range}," in " ".join(graph)


# The full render needs Node, HyperFrames' own Chrome and about a minute per card.
needs_hyperframes = pytest.mark.skipif(
    os.environ.get("VIDCUT_CARD_TESTS") != "1" or cards.missing() is not None,
    reason="set VIDCUT_CARD_TESTS=1 (make test-cards) with Node and ffprobe available",
)


def frame_at(path, seconds):
    with av.open(str(path)) as f:
        for frame in f.decode(video=0):
            if frame.time >= seconds:
                return frame.to_ndarray(format="rgb24")
    raise AssertionError("no frame")


@needs_hyperframes
def test_hostile_title_renders_as_literal_text(tmp_path):
    out = tmp_path / "card.mkv"
    made = cards.render_card(HOSTILE, out, Format(640, 360, 10.0, 16000, 1), subtitle="chapter 1")
    assert made["hyperframes"] == "hyperframes@0.10.7" and made["chrome"] != "unknown"

    rgb = frame_at(out, 1.5)
    assert rgb.shape == (360, 640, 3)
    corner = rgb[5, 5].astype(int)
    assert corner.max() < 60  # the dark ground: the markup in the title did nothing
    assert rgb[100:260, 40:600].max() > 200  # and the title is drawn as text

    with av.open(str(out)) as f:
        assert f.duration / 1e6 == pytest.approx(3.0, abs=0.05)
        a = f.streams.audio[0]
        assert (a.rate, a.channels, a.codec_context.name) == (16000, 1, "pcm_s16le")
        sound = np.concatenate([fr.to_ndarray().ravel() for fr in f.decode(audio=0)])
    assert np.abs(sound).max() == 0
    assert list(tmp_path.iterdir()) == [out]
