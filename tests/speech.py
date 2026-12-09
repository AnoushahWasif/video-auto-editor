"""Speech with a known script, from the Windows built-in voice (no download, nothing committed).

    speak(path, [("say", "Hello there."), ("pause", 1.5), ("say", "Goodbye.")])

Only on Windows; tests that need it are skipped elsewhere.
"""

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
$s.SetOutputToWaveFile($env:VIDCUT_WAV, $fmt)
$s.SpeakSsml([IO.File]::ReadAllText($env:VIDCUT_SSML))
$s.Dispose()
"""


def speak(
    path: Path, parts: list[tuple[str, object]], voice: str = "Microsoft Zira Desktop"
) -> Path:
    body = []
    for kind, value in parts:
        if kind == "say":
            body.append(escape(str(value)))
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
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
        env=env,
        check=True,
        capture_output=True,
        timeout=120,
    )
    ssml_path.unlink()
    return path
