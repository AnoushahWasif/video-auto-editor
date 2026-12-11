import re

import pytest

from vidcut import subtitles
from vidcut.cutlist import Cut, CutList, Source
from vidcut.subtitles import Cue, Timeline
from vidcut.transcribe import Word

SOURCE = Source("talk.mp4", "a" * 64, 30.0)


def words(*spec):
    return [Word(s, e, t, 0.9) for s, e, t in spec]


def test_timeline_moves_kept_times_back_by_what_was_cut():
    t = Timeline(((0.0, 10.0), (12.0, 20.0)))
    assert t.edit_time(5.0) == 5.0
    assert t.edit_time(12.0) == 10.0
    assert t.edit_time(15.5) == 13.5
    assert t.edit_time(11.0) == 10.0  # cut: the nearest kept time before it
    assert t.edit_time(25.0) == 18.0  # after the last kept stretch: its end
    assert t.end == 18.0


def test_timeline_adds_a_title_card_in_front():
    t = Timeline(((2.0, 5.0),), offset=3.003)
    assert t.edit_time(1.0) is None
    assert t.edit_time(2.0) == pytest.approx(3.003)
    assert t.edit_time(4.0) == pytest.approx(5.003)


def test_cut_words_are_left_out_and_kept_ones_moved():
    cl = CutList(SOURCE, True, (
        Cut("filler-1", 3.05, 3.35, "filler", "", "cut"),
        Cut("filler-review-1", 6.0, 6.3, "filler-review", "", "keep"),
        Cut("silence-1", 8.0, 10.0, "silence", "", "cut"),
    ))  # fmt: skip
    ws = words((2.6, 3.0, " We"), (3.0, 3.24, " keep"), (3.24, 3.56, " um"), (3.6, 3.9, " every"),
               (6.0, 6.3, " uh"), (10.2, 10.6, " audit."))  # fmt: skip
    t = Timeline(((0.0, 3.05), (3.35, 8.0), (10.0, 30.0)))
    placed = subtitles.place(ws, cl, t, lead=0)
    assert [w for _, _, w in placed] == ["We", "keep", "every", "uh", "audit."]
    keep = placed[1]
    # Whisper put "keep" across the filler cut; it stays, ending where the cut starts
    assert keep[0] == pytest.approx(3.0) and keep[1] == pytest.approx(3.05)
    assert placed[2][0] == pytest.approx(3.6 - 0.3)  # 0.3 s cut before it
    assert placed[4][0] == pytest.approx(10.2 - 0.3 - 2.0)


def test_a_kept_word_wholly_inside_a_cut_by_its_times_still_shows():
    cl = CutList(SOURCE, True, (Cut("silence-1", 5.0, 7.0, "silence", "", "cut"),))
    t = Timeline(((0.0, 5.0), (7.0, 30.0)))
    # "so" belongs to the silence cut by its middle, so it's cut along with it
    assert subtitles.place(words((5.5, 5.8, " so")), cl, t, lead=0) == []
    # a filler-review word left in but timed inside a silence cut by Whisper's lag
    cl2 = CutList(SOURCE, True, (Cut("silence-1", 5.0, 7.0, "silence", "", "keep"),))
    ((s, e, w),) = subtitles.place(words((5.5, 5.8, " so")), cl2, Timeline(((0.0, 30.0),)), lead=0)
    assert (s, e, w) == (5.5, 5.8, "so")


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("<i>hello</i>", "‹i›hello‹/i›"),
        ("a --> b", "a --› b"),
        ("tab\there", "tabhere"),
        ("esc\x1b[31m", "esc[31m"),
        ("rtl‮abc", "rtlabc"),
        ("  ٹیسٹ  ", "ٹیسٹ"),
    ],
)
def test_word_text_is_plain_text_for_players(text, shown):
    assert subtitles.clean(text) == shown


def test_cues_break_at_sentences_length_and_time():
    text = (
        "This is short. And this sentence keeps going on and on well past what two lines of "
        "subtitle text can hold at once"
    )
    placed = [(i * 0.5, i * 0.5 + 0.4, w) for i, w in enumerate(text.split(" "))]
    cs = subtitles.cues(placed)
    assert cs[0].text == "This is short."
    for c in cs:
        lines = c.text.split("\n")
        assert len(lines) <= 2 and all(len(x) <= subtitles.LINE for x in lines)
        assert c.end - c.start <= subtitles.MAX_CUE + 0.5
    assert " ".join(c.text.replace("\n", " ") for c in cs) == " ".join(w for *_, w in placed)
    starts = [c.start for c in cs]
    assert starts == sorted(starts)
    assert all(a.end <= b.start for a, b in zip(cs, cs[1:], strict=False))


def test_a_pause_starts_a_new_cue_so_words_dont_show_early():
    cs = subtitles.cues([(0.0, 0.4, "Hi"), (2.0, 2.4, "there.")])
    assert [c.text for c in cs] == ["Hi", "there."]
    assert cs[0].end <= 2.0
    # quick short sentences share a cue rather than flashing by
    assert [c.text for c in subtitles.cues([(0.0, 0.2, "Yes."), (0.4, 0.7, "No.")])] == ["Yes. No."]


def test_short_cues_are_held_but_not_into_the_next():
    cs = subtitles.cues([(0.0, 0.3, "Yes."), (1.5, 1.7, "No."), (2.0, 2.4, "Fine.")])
    assert [(c.start, c.end) for c in cs][:1] == [(0.0, 0.8)]  # held to the minimum
    assert cs[1].text == "No. Fine." and cs[1].end == 2.4


def test_wrap_balances_two_lines():
    text = "one two three four five six seven eight nine ten eleven"
    a, b = subtitles.wrap(text).split("\n")
    assert abs(len(a) - len(b)) <= 6 and f"{a} {b}" == text


def test_srt_format():
    text = subtitles.srt([Cue(0.0, 1.5, "Hello"), Cue(3725.25, 3726.0, "two\nlines")])
    assert text == (
        "1\n00:00:00,000 --> 00:00:01,500\nHello\n\n"
        "2\n01:02:05,250 --> 01:02:06,000\ntwo\nlines\n\n"
    )
    assert re.fullmatch(r"(\d+\n[\d:,]+ --> [\d:,]+\n([^\n]+\n){1,2}\n)+", text)


def test_write_is_atomic(tmp_path):
    cl = CutList(SOURCE, True, ())
    n = subtitles.write(tmp_path / "a.srt", words((1, 1.4, " Hello.")), cl, ((0.0, 30.0),), 3.0)
    assert n == 1 and [p.name for p in tmp_path.iterdir()] == ["a.srt"]
    assert "00:00:03,850 --> 00:00:04,650" in (tmp_path / "a.srt").read_text("utf-8")


def test_words_are_shown_earlier_to_undo_whispers_lag():
    cl = CutList(SOURCE, True, (Cut("silence-1", 5.0, 7.0, "silence", "", "cut"),))
    t = Timeline(((0.0, 5.0), (7.0, 30.0)))
    ws = words((2.0, 2.4, " early"), (7.1, 7.5, " after"))
    placed = subtitles.place(ws, cl, t)
    assert placed[0][:2] == pytest.approx((2.0 - subtitles.LEAD, 2.4 - subtitles.LEAD))
    # "after" moved back into the cut silence: held at the kept edge, not pulled into it
    assert placed[1][0] == pytest.approx(5.0) and placed[1][1] == pytest.approx(
        5.0 + (7.5 - subtitles.LEAD - 7.0)
    )
