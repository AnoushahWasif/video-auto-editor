# video-auto-editor

Turns a long talking-head recording into an edited cut: a Whisper transcript, silences and filler words removed, chapters and short clips suggested by a model, and a review step before anything is rendered.

**Status:** day 5 of about 10. The [architecture](docs/ARCHITECTURE.md) is agreed; so far a file can be checked, its audio decoded, transcribed with word timings, silences and filler words found, and written to a cut list you can edit. Nothing edits video yet.

## Quick start

```bash
uv sync
make lint test
uv run vidcut probe talk.mp4      # streams, duration, and whether it's within the caps
uv run vidcut models get small    # 484 MB, pinned revision, checked by SHA-256
uv run vidcut transcribe talk.mp4 # timed transcript, cached under work/
uv run vidcut detect talk.mp4     # silences and fillers it would cut, with reasons
uv run vidcut plan talk.mp4       # writes talk.cutlist.json to review and edit
```

No system ffmpeg is needed: PyAV brings its own FFmpeg libraries.

## Filler words

Synthetic speech with "um" and "uh" put inside sentences; SSML bookmarks give each filler's true start and end (`uv run python bench/fillers.py --split dev|test`). The edge settings were picked on the dev recording; the test recording (different seed) was scored once afterwards. Model `small`:

| | dev: at transcript times | dev: at audio edges | test: at transcript times | test: at audio edges |
|---|---|---|---|---|
| True fillers | 28 | 28 | 29 | 29 |
| Cut automatically | 27 | 15 | 28 | 16 |
| Sent to review instead | 0 | 12 | 0 | 12 |
| Cuts clipping over 30 ms of other speech | 27 | 1 | 27 | 3 |
| Speech clipped per cut (median) | 160 ms | 0 ms | 140 ms | 0 ms |
| Filler left in per cut (median) | 220 ms | 90 ms | 235 ms | 50 ms |

Whisper hears nearly every filler, but its word times run about 0.2 s late, so cutting where the transcript says clips the next word almost every time. `vidcut` instead looks for a quiet dip in the audio just before each of Whisper's edges. When both edges have one, the filler is cut there; when the filler runs straight into a word, it's left in and marked for review, since a filler left in is better than a clipped word. `base` finds far fewer fillers (17 of 29 on test).

A synthetic voice says "um" cleanly and on cue, so these are best-case numbers; real recordings come on day 9.

## Transcription speed

4.7 minutes of speech, faster-whisper int8 on CPU (12 logical cores, 16 GB RAM, Windows 11), from `uv run python bench/speed.py`:

| Model | Time | Seconds per audio second | Peak memory | Word error rate |
|---|---|---|---|---|
| tiny | 30 s | 0.11 | 409 MB | 1.1% |
| base | 41 s | 0.15 | 453 MB | 1.3% |
| small | 110 s | 0.39 | 694 MB | 0.6% |

The speech is the Windows built-in voice reading a fixed script, which is far clearer than a person talking, so these error rates are a floor, not what to expect on a real recording. Real recordings come on day 9. Speed should carry over; accuracy won't.

## License

MIT
