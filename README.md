# video-auto-editor

Turns a long talking-head recording into an edited cut: a Whisper transcript, silences and filler words removed, chapters and short clips suggested by a model, and a review step before anything is rendered.

**Status:** day 6 of about 10. The [architecture](docs/ARCHITECTURE.md) is agreed; a file can be checked, transcribed with word timings, its silences and filler words written to a cut list you edit, and the reviewed cut list rendered to a new file, optionally with a title card. No review page, chapters or clips yet.

## Quick start

```bash
uv sync
make lint test
uv run vidcut probe talk.mp4      # streams, duration, and whether it's within the caps
uv run vidcut models get small    # 484 MB, pinned revision, checked by SHA-256
uv run vidcut transcribe talk.mp4 # timed transcript, cached under work/
uv run vidcut detect talk.mp4     # silences and fillers it would cut, with reasons
uv run vidcut plan talk.mp4       # writes talk.cutlist.json to review and edit
# check the cuts, set "reviewed": true, then:
uv run vidcut render talk.mp4     # writes talk.edited.mp4 and a render log next to it
uv run vidcut render talk.mp4 --title "Why the tests failed"   # with a 3 s title card first
```

No system ffmpeg is needed: PyAV brings its own FFmpeg libraries for reading, and the `imageio-ffmpeg` wheel brings an `ffmpeg` program for rendering. That program is a GPL build; vidcut runs it as a separate process and doesn't ship it.

## Rendering

`render` refuses a cut list that isn't marked reviewed, or that was made for a different file. Cuts are snapped to video frames, each join gets a 10 ms audio fade, and afterwards the audio and video lengths of the output are checked against the plan before the file is kept. Video with non-square pixels (some old DV and broadcast formats) is refused for now.

The 3.5 minute test recording with a synthetic 720p, 30 fps picture added, on the same laptop as below:

| Cut list | Segments | Kept | Render time | ffmpeg peak memory | Audio vs video |
|---|---|---|---|---|---|
| from `vidcut plan` | 58 | 164.9 s | 75 to 102 s | 317 MB | 1 ms apart, 4948 frames |
| a cut every 0.5 s (stress test) | 423 | 149.4 s | 60 s | 318 MB | 0 ms apart, 4480 frames |

The laptop was busy during these runs, so times varied by about 30% between repeats.

### Title cards

`--title` puts a 3-second animated card in front of the edit. It's a [HyperFrames](https://github.com/heygen-com/hyperframes) composition (HTML and GSAP) rendered on this machine by headless Chrome, then converted to the video's size, frame rate and audio format so it joins like any other segment. It needs Node.js; ffmpeg and ffprobe for HyperFrames can sit in `.tools/ffmpeg-*/bin`. GSAP is downloaded from npm on first use and checked by hash rather than committed, because its licence doesn't clearly allow redistribution.

Titles will come from transcripts and a language model, so they're treated as hostile: the template sets them as text, never as HTML. `make test-cards` renders a title made of `<style>` and `<img onerror>` markup that would turn the page red, and checks the frame shows the markup as plain text on the normal dark background.

A card is slow to make: 70 to 160 s on this laptop, most of it HyperFrames starting and closing Chrome. With the 58-segment edit above, a titled render took 195 s and came out 1 ms apart in audio and video. The first version put every segment in one ffmpeg filter graph and took 709 s on the stress test; rendering in chunks of 20 segments fixed that (see [decision 9](docs/ARCHITECTURE.md#decisions)).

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
