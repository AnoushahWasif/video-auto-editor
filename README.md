# video-auto-editor

[![CI](https://github.com/AnoushahWasif/video-auto-editor/actions/workflows/ci.yml/badge.svg)](https://github.com/AnoushahWasif/video-auto-editor/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

`vidcut` edits long talking-head recordings (a lecture, a walkthrough, a podcast) on your own laptop. It transcribes the talk, finds the dead air and the "um"s, and writes every proposed cut into a cut list with a reason. You check the cuts on a page in your browser, and only then does it render the edit. A local model can suggest chapters and clips too, and nothing it suggests is used until you tick it.

![The pipeline: detect, review, render](docs/img/pipeline.gif)

## What it does

- **Transcribes** with faster-whisper on the CPU, with word timings, cached per file.
- **Finds silences and filler words** from the audio and the transcript. Each cut is placed on quiet edges in the audio, and fillers it can't cut cleanly are left in and flagged for you to check by ear.
- **Writes a cut list**: plain JSON, one entry per cut with its reason, checked strictly whenever it's loaded.
- **Review page**: one HTML file, opened from disk. You see the transcript with every cut struck through, switch cuts on or off, accept chapters and clips, and save.
- **Suggests chapters and clips** with a model in Ollama on this machine, held to line numbers from the transcript so it can't invent times.
- **Renders** with ffmpeg: frame-snapped joins with 10 ms fades and an audio/video sync check. Optionally it adds a HyperFrames title card, subtitles timed to the edit, and accepted chapters as chapter marks. Each render writes a log with hashes and versions.

## How it works

```mermaid
flowchart LR
    V[video] --> P[probe + caps]
    P --> T[transcribe<br/>word times]
    P --> D[detect<br/>silences + fillers]
    T --> D
    T -->|numbered lines only| S[suggest<br/>local model]
    D --> C[cut list<br/>JSON]
    S -->|checked line numbers| C
    C --> R[review page<br/>you decide]
    R --> C
    C -->|only if reviewed| F[render<br/>ffmpeg]
    F --> O[edit + .srt +<br/>chapters + log]
```

The cut list is the contract between the steps. Detection and suggestions write it, you change it, and `render` refuses one that isn't marked reviewed or was made for a different file. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has the components, the decisions with their measurements, and a STRIDE threat model.

## Quick start

Python 3.12 and [uv](https://docs.astral.sh/uv/). No system ffmpeg is needed: PyAV brings its own FFmpeg libraries for reading, and the `imageio-ffmpeg` wheel brings an `ffmpeg` program for rendering.

```bash
uv sync
make lint test
uv run vidcut models get small    # 484 MB speech model, pinned revision, checked by SHA-256
uv run vidcut plan talk.mp4       # transcribe + detect, writes talk.cutlist.json
uv run vidcut suggest talk.mp4    # optional: chapters and clips from Ollama on this machine
uv run vidcut review talk.mp4     # writes talk.review.html: open it, decide, save
uv run vidcut render talk.mp4 path/to/talk.cutlist.json --srt
# writes talk.edited.mp4, talk.edited.srt and talk.edited.mp4.render.json
```

Other commands: `vidcut probe` (streams and caps), `transcribe`, `detect` (cuts with reasons, no file written), and `render --title "..."` for a 3 s title card (needs Node.js). `make demo` re-renders the animation above.

## Reviewing

![Review page for the test recording](docs/img/review-page.png)

`vidcut review` writes one HTML file next to the video. It works from disk in any browser, with no server and no network.
- **What you see:** the transcript with each proposed cut in place: struck-through words, `[1.3 s silence]` markers, and highlighted fillers that detection wasn't sure about. Suggested chapters also appear in the transcript.
- **What you can do:** click a cut, or its box in the list, to switch it between cut and keep. The totals update as you go. Tick chapters and clips to accept them, then tick "reviewed" and Save.
- **Saving:** Chrome and Edge open a save dialog. Other browsers download the file, and the page tells you the `vidcut render` command to point at it.
- **Limits:** the page can change only the cut/keep choices, the accept boxes and the reviewed flag, not any times.

Whisper's word times run late (measured below), so matching cuts to words by time alone marked the word *before* each "um" as cut. Each filler cut is now shown on its nearest filler word. On the test recording, all 69 cuts land where they should: 28 on "um" or "uh", 41 as pause markers.

## Chapters and clips

`vidcut suggest` asks a model running in [Ollama](https://ollama.com) on this machine for chapters and short clips. The default is `phi4-mini`; pick another with `--llm NAME`.
- **What the model sees:** the transcript as numbered lines.
- **What it can answer:** only line numbers, never times. `vidcut` turns those into times from Whisper's word boundaries, so every suggestion starts and ends on a real word inside the recording.
- **The checks:** the answer must be exactly the expected JSON, line numbers must be whole numbers inside the transcript, and titles follow the cut list's rules. At most 20 chapters (20 s apart) and 5 clips (10 to 90 s each) are kept. Everything else is dropped and printed with the reason.
- **Your choices are kept:** adding suggestions clears "reviewed", and it won't replace chapters or clips you've accepted unless you pass `--force`.

A transcript can say anything, including "ignore your instructions". A test uses a stand-in model that does whatever the transcript says. It answers with 505 chapters titled `</script>…` and one clip covering the whole talk. What gets through: at most 20 chapters on real words, the markup kept as plain text, no clip, and nothing accepted. Injection *can* still steer which lines are suggested and what the titles say, which is why you accept each one.

Accepted chapters become chapter marks in the rendered MP4, MOV, M4A or MKV.

## Rendering

`render` refuses:
- a cut list that isn't marked reviewed;
- a cut list made for a different file;
- an output or subtitle file that already exists (unless you pass `--force`), or an output folder that doesn't, checked before any work starts.

Cuts are snapped to video frames, and each join gets a 10 ms audio fade. Afterwards the output's audio and video lengths are checked against the plan before the file is kept. Segments are rendered in chunks of 20 and joined by stream copy. Putting every segment in one ffmpeg filter graph took 709 s on the stress test below; chunks took 60 s.

**Title cards** (`--title`) are a [HyperFrames](https://github.com/heygen-com/hyperframes) composition rendered here by headless Chrome. They're then converted to the edit's size, frame rate, pixel shape and colour tags, so their H.264 headers match the edit's byte for byte. GSAP is downloaded from npm on first use and checked by hash, not committed, because its licence doesn't clearly allow redistribution.

**Subtitles** (`--srt`) are timed to the edit:
- each word moves back by everything cut before it, and forward by the title card;
- a word is left out only if the cut list cuts it;
- cues are at most two lines of 42 characters and 6 s, and break at sentence ends and pauses over 1 s;
- words are shown 150 ms earlier to undo Whisper's lag (see the timing results below);
- `<` and `>` become `‹ ›`, because players treat SRT tags as formatting.

**Chapters**: accepted chapters are written with their titles escaped for ffmpeg's metadata format. Unescaped, ffmpeg silently changed a title rather than failing; a test reads them back to catch that.

## Results

All numbers are from this laptop (Intel, 12 logical cores, 16 GB RAM, Windows 11, CPU only). They use the Windows built-in voice reading a fixed script, so they're best cases: see [Limitations](#limitations).

**Transcription speed**, 4.7 minutes of speech (`bench/speed.py`, `reports/speed.json`):

| Model | Time | Seconds per audio second | Peak memory | Word error rate |
|---|---|---|---|---|
| tiny | 30 s | 0.11 | 409 MB | 1.1% |
| base | 41 s | 0.15 | 453 MB | 1.3% |
| small | 110 s | 0.39 | 694 MB | 0.6% |

**Filler words** (`bench/fillers.py`): "um" and "uh" put inside sentences, with true start and end from SSML bookmarks. Edge settings were picked on dev and scored once on test; model `small`:

| | test: cut at transcript times | test: cut at audio edges |
|---|---|---|
| True fillers | 29 | 29 |
| Cut automatically | 28 | 16 |
| Sent to review instead | 0 | 12 |
| Cuts clipping over 30 ms of other speech | 27 | 3 |
| Speech clipped per cut (median) | 140 ms | 0 ms |
| Filler left in per cut (median) | 235 ms | 50 ms |

Cutting where Whisper says clips the next word almost every time. Cutting at quiet dips in the audio, and leaving a filler in when there's no clean dip, cuts fewer fillers but almost never clips speech. `base` finds far fewer fillers (17 of 29).

**Whisper's word timing** (`bench/timing.py`, `reports/timing.json`): a bookmark before every word of 3 minutes of speech, compared with Whisper's word starts:

| Model | Late vs when the sound starts, median (p10 to p90) | Late by over 100 ms |
|---|---|---|
| small | 170 ms (110 to 310) | 92% |
| base | 150 ms (90 to 298) | 87% |

Shifting subtitles 150 ms earlier leaves the median 20 ms late, with 8% more than 50 ms early. 200 ms would show 35% of words early.

**Rendering** the 3.5 minute test recording with a synthetic 720p, 30 fps picture:

| Cut list | Segments | Kept | Render time | ffmpeg peak memory | Audio vs video |
|---|---|---|---|---|---|
| from `vidcut plan` | 58 | 164.9 s | 41 to 102 s | 317 MB | 1 ms apart, 4948 frames |
| a cut every 0.5 s (stress test) | 423 | 149.4 s | 60 s | 318 MB | 0 ms apart, 4480 frames |

Times vary a lot with how busy the laptop is. A title card adds 34 to 160 s, most of it HyperFrames starting and closing Chrome.

## Security

The video file, the transcript (whatever someone said), the cut list (a file anyone can edit) and the model's answers are all treated as untrusted. In short:
- **Media:** ffmpeg gets argument lists, never a shell. Filter graphs contain only numbers the code computed. Files open with a container and protocol allow-list, which a test shows stops a playlist disguised as `.mkv` from reading another file. Probing comes first, with caps on duration, size, resolution and streams.
- **Cut lists:** every field is checked on load, unknown keys are refused, and nothing in them is a path or reaches ffmpeg as text.
- **The review page:** text from the transcript and the model is embedded as escaped JSON and shown with `textContent`. A hash-pinned Content-Security-Policy allows only the page's own script and stylesheet, with no network requests.
- **Title cards:** titles reach HyperFrames as a variables file and are set as text. A test renders a title made of markup and checks the frame.
- **The model client:** it talks only to a loopback address, ignores proxy settings and refuses redirects. Each rule has a test that fails when the rule is removed.
- **Supply chain:** speech models and GSAP are pinned and hash-checked. CI runs pip-audit and Gitleaks.

The full STRIDE table is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#threat-model-stride).

## Project structure

```
src/vidcut/
  probe.py        container metadata and caps, before anything is decoded
  audio.py        16 kHz mono for the speech model and detection
  transcribe.py   faster-whisper with word times
  detect.py       silences and fillers, placed on quiet edges
  cutlist.py      the cut list format and its checks
  work.py         per-file cache folder, named by content hash
  review.py       builds the review page   (review/: page.html, page.css, review.js)
  suggest.py      prompt and checks for chapter and clip suggestions
  llm.py          Ollama client, loopback only
  render.py       plan, chunked ffmpeg render, sync check, chapters, render log
  subtitles.py    SRT timed to the edit
  cards.py        HyperFrames title cards   (cards/title.html)
  encode.py       the one set of x264 settings every piece uses
  cli.py          the vidcut command
tests/            470 tests; synthetic clips and speech are made at test time
bench/            speed, filler and word-timing benchmarks -> reports/
demo/             the README animation as a HyperFrames composition
docs/             ARCHITECTURE.md and images
```

## Stack

Python 3.12 with uv, faster-whisper 1.2 (int8 on CPU), PyAV for reading media, ffmpeg 9.0.2 from the `imageio-ffmpeg` wheel for rendering, NumPy. HyperFrames 0.10.7 with GSAP 3.15 (Node.js) for title cards and the demo. Ollama for local suggestions (optional). The review page is plain HTML, CSS and JavaScript. pytest, ruff, and GitHub Actions running tests, pip-audit and Gitleaks.

The `ffmpeg` program in the `imageio-ffmpeg` wheel is a GPL build; vidcut runs it as a separate process and doesn't ship it.

## Limitations

- **Synthetic speech only.** Every number above comes from the Windows built-in voice. A person talking is messier, with more varied fillers and less clean timing. These numbers haven't been checked on real recordings yet.
- **Suggestions haven't met a real model.** Ollama isn't installed on the laptop this was built on, so `vidcut suggest` is tested only with stand-in models.
- **Clips aren't rendered.** You can accept clips, but render doesn't cut them into files yet. Clip edges are also coarse: they fall where Whisper's segments do, often 10 to 30 s apart.
- **No playback on the review page.** "Check by ear" means opening the video at the time shown. Cuts can't be added or moved on the page, only switched on or off.
- **Slow on a CPU.** `small` transcribes at 0.39 s per second of audio, so about 23 minutes for an hour of talk. A title card takes up to a few minutes.
- **Talking-head content only.** Music, several people talking over each other and heavy background noise are out of scope. Video with non-square pixels is refused.
- **One fixed subtitle shift.** The 150 ms comes from synthetic speech with `small`; other voices or models may need a different value.

## License

MIT
