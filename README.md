# video-auto-editor

Turns a long talking-head recording into an edited cut: a Whisper transcript, silences and filler words removed, chapters and short clips suggested by a model, and a review step before anything is rendered.

**Status:** day 9 of about 10. The [architecture](docs/ARCHITECTURE.md) is agreed. A file can be checked, transcribed with word timings, and its silences and filler words written to a cut list. A local model can add suggested chapters and clips. You review all of it on a page in your browser, and the reviewed cut list is rendered to a new file, optionally with a title card and subtitles. All measurements so far use a synthetic voice; none are from real recordings yet. Accepted chapters and clips aren't used by render yet, and suggestions haven't been run against a real model yet (see [Chapters and clips](#chapters-and-clips)).

## Quick start

```bash
uv sync
make lint test
uv run vidcut probe talk.mp4      # streams, duration, and whether it's within the caps
uv run vidcut models get small    # 484 MB, pinned revision, checked by SHA-256
uv run vidcut transcribe talk.mp4 # timed transcript, cached under work/
uv run vidcut detect talk.mp4     # silences and fillers it would cut, with reasons
uv run vidcut plan talk.mp4       # writes talk.cutlist.json to review and edit
uv run vidcut suggest talk.mp4    # optional: chapters and clips from a local model (Ollama)
uv run vidcut review talk.mp4     # writes talk.review.html: open it, check the cuts, save
uv run vidcut render talk.mp4 path/to/talk.cutlist.json   # the saved cut list
# render writes talk.edited.mp4 and a render log next to it
uv run vidcut render talk.mp4 --title "Why the tests failed"   # with a 3 s title card first
uv run vidcut render talk.mp4 --srt   # also writes talk.edited.srt, timed to the edit
```

No system ffmpeg is needed: PyAV brings its own FFmpeg libraries for reading, and the `imageio-ffmpeg` wheel brings an `ffmpeg` program for rendering. That program is a GPL build; vidcut runs it as a separate process and doesn't ship it.

## Reviewing

`vidcut review` writes one HTML file next to the video. It runs from disk in any browser, with no server and no network. The transcript shows every proposed cut in place: struck-through words, `[1.3 s silence]` markers, and highlighted fillers that detection wasn't sure about. Clicking a cut, or its box in the list beside the transcript, switches it between cut and keep, and the totals update as you go. Tick "reviewed" and Save. Chrome and Edge open a save dialog; other browsers download the file, and you pass its path to `render`. The page can only change each cut's cut/keep choice and the reviewed flag, not the cut times. It can't play the recording yet either, so "check by ear" still means opening the video at the time shown, and adding or moving a cut means editing the JSON by hand.

Whisper's word times run about 0.2 s late (see [Filler words](#filler-words)), so matching cuts to words by time alone marked the word *before* each "um" as cut. Each filler cut is now shown on its nearest filler word. On the 3.5 minute test recording, all 69 cuts land where they should: 28 on "um" or "uh", 41 as pause markers.

The transcript is whatever someone said, so it's treated as hostile. It goes into the page as escaped JSON and is shown with `textContent`, and a Content-Security-Policy allows only the page's own script and stylesheet (pinned by hash) and no network requests. A test puts `</script><script>…` in a word and a cut reason and checks that it stays data. In headless Chrome the same page shows the markup as plain text. The page's JavaScript is tested under Node: on 37 random cut lists its totals match the ones `render` uses exactly, and the file it saves loads back with only the choices you made changed.

## Chapters and clips

`vidcut suggest` asks a model running in [Ollama](https://ollama.com) on this machine (default `phi4-mini`, or `--llm NAME`) for chapters and short clips, and writes them into the cut list as suggestions. Nothing is used until you tick it on the review page. Adding suggestions clears the cut list's "reviewed" mark, and it won't replace chapters or clips you've already accepted unless you pass `--force`.

The model sees the transcript as numbered lines and answers with line numbers, never with times. `vidcut` turns those into times from Whisper's word boundaries, so a chapter or clip always starts and ends on a real word inside the recording. Each answer is checked before anything is kept. It must be the expected JSON and nothing else. Line numbers must be whole numbers inside the transcript. Titles go through the same rules as the cut list. There are at most 20 chapters, at least 20 s apart, and at most 5 clips, each 10 to 90 s long. Anything that fails is dropped and printed with the reason.

A transcript can say anything, including "ignore your instructions". A test plays a model that does whatever the transcript says: it answers with 505 chapters titled `</script>…` and one clip covering the whole talk. What gets through is at most 20 chapters on real words, with the markup kept as plain text, and no clip, and none of them accepted. What injection *can* still do is steer which lines are suggested and what the titles say, which is why a person accepts each one.

The request to Ollama stays on this machine: only a loopback address is accepted (even from `OLLAMA_HOST`), proxy settings are ignored, and redirects aren't followed. Tests prove each of these against a stand-in server.

Not done yet: Ollama isn't installed on this laptop at the moment, so suggestions have only been tested with stand-in models, not a real one. Clips can only start and end where Whisper's segments do, which can be 10 to 30 s apart.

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

### Subtitles

`--srt` writes an SRT file timed to the edited video. Each word moves back by everything cut before it, using the same frame-snapped pieces the render plays, and forward by the title card's measured length. A word is left out only if the cut list cuts it, so a filler you kept on the review page stays in the text. Cues are at most two lines of 42 characters and 6 s, and a new cue starts after a sentence or a pause over 1 s, so words don't appear before they're said. `<` and `>` in the transcript are swapped for `‹ ›`, because players treat SRT tags as formatting.

Whisper's word times run late. `bench/timing.py` has the Windows voice read 3 minutes of text with a bookmark before every word, then compares Whisper's word starts with the true ones (`reports/timing.json`):

| Model | Late vs when the sound starts, median (p10 to p90) | Late by over 100 ms |
|---|---|---|
| small | 170 ms (110 to 310) | 92% |
| base | 150 ms (90 to 298) | 87% |

So subtitles show each word 150 ms earlier. On those words, that leaves the median 20 ms late, 8% more than 50 ms early and 19% more than 100 ms late. A shift of 200 ms would show 35% of words early. The cut points don't use this shift: detection already snaps them to quiet dips in the audio.

Every cut list records the transcript it was planned from (`"transcript": "small@…"`). Review, suggest and subtitles use that one unless you pass `--model`, and the render log copies it.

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
