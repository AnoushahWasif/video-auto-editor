"""Speech with a known script, from the Windows built-in voice (no download, nothing committed).

    speak(path, [("say", "Hello there."), ("pause", 1.5), ("say", "Goodbye.")])
    speak_marked(path, [("say", "So"), ("filler", "um"), ("say", "today.")])
        -> [(0.31, 0.52)]   true start and end of each filler, from SSML bookmarks

Only on Windows; tests that need it are skipped elsewhere.
"""

import itertools
import os
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

AVAILABLE = sys.platform == "win32" and shutil.which("powershell") is not None

SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 16, 1)
$null = Register-ObjectEvent -InputObject $s -EventName BookmarkReached -SourceIdentifier marks
$s.SetOutputToWaveFile($env:VIDCUT_WAV, $fmt)
$s.SpeakSsml([IO.File]::ReadAllText($env:VIDCUT_SSML))
$s.Dispose()
foreach ($e in Get-Event -SourceIdentifier marks) {
    "{0}`t{1}" -f $e.SourceEventArgs.Bookmark, $e.SourceEventArgs.AudioPosition.TotalSeconds
}
# Without this the still-registered event makes PowerShell exit with code 2.
Unregister-Event -SourceIdentifier marks
exit 0
"""


def speak(
    path: Path, parts: list[tuple[str, object]], voice: str = "Microsoft Zira Desktop"
) -> Path:
    _run(path, parts, voice)
    return path


def speak_marked(
    path: Path, parts: list[tuple[str, object]], voice: str = "Microsoft Zira Desktop"
) -> list[tuple[float, float]]:
    # The voice reports a bookmark that follows a <break> at the break's start, which would
    # stretch the filler's true span by the whole pause.
    for (kind, _), (next_kind, _) in itertools.pairwise(parts):
        if kind == "pause" and next_kind == "filler":
            raise ValueError("a filler can't follow a pause directly; put words between them")
    marks = _run(path, parts, voice)
    count = sum(1 for kind, _ in parts if kind == "filler")
    return [(marks[f"f{i}s"], marks[f"f{i}e"]) for i in range(count)]


def speak_words(
    path: Path, parts: list[tuple[str, object]], voice: str = "Microsoft Zira Desktop"
) -> list[tuple[str, float, bool]]:
    """Speak ("say", text) and ("pause", s) parts with a bookmark before every word.

    Returns (word, bookmark time, after_pause) for each word. A bookmark that follows a <break>
    is reported at the break's start, so after_pause marks the times that can't be trusted.
    """
    marks = _run(path, [("words", v) if k == "say" else (k, v) for k, v in parts], voice)
    out, n, after_pause = [], 0, True
    for kind, value in parts:
        if kind == "pause":
            after_pause = True
            continue
        for word in str(value).split():
            out.append((word, marks[f"w{n}"], after_pause))
            n += 1
            after_pause = False
    return out


def _run(path: Path, parts: list[tuple[str, object]], voice: str) -> dict[str, float]:
    body = []
    fillers = 0
    words = 0
    for kind, value in parts:
        if kind == "say":
            body.append(escape(str(value)))
        elif kind == "words":
            for word in str(value).split():
                body.append(f'<mark name="w{words}"/>{escape(word)}')
                words += 1
        elif kind == "filler":
            body.append(f'<mark name="f{fillers}s"/>{escape(str(value))}<mark name="f{fillers}e"/>')
            fillers += 1
        elif kind == "pause":
            body.append(f'<break time="{int(float(value) * 1000)}ms"/>')
        else:
            raise ValueError(kind)
    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
        f'<voice name="{escape(voice)}">{" ".join(body)}</voice></speak>'
    )
    ssml_path = path.with_suffix(".ssml")
    ssml_path.write_text(ssml, encoding="utf-8")
    # Paths go through the environment, so no quoting inside the PowerShell command.
    env = {**os.environ, "VIDCUT_SSML": str(ssml_path), "VIDCUT_WAV": str(path)}
    done = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    ssml_path.unlink()
    marks = {}
    for line in done.stdout.splitlines():
        name, _, seconds = line.partition("\t")
        if seconds:
            marks[name] = float(seconds)
    return marks
