import pytest
from clips import signal, write_clip

from vidcut.probe import Caps, MediaError, probe

TWO_SECONDS = [("tone", 1.0), ("silence", 0.5), ("tone", 0.5, 440)]


@pytest.fixture
def wav(tmp_path):
    return write_clip(tmp_path / "talk.wav", signal(TWO_SECONDS))


@pytest.fixture
def mp4(tmp_path):
    return write_clip(tmp_path / "talk.mp4", signal(TWO_SECONDS), video=(64, 48, 10))


def test_audio_only_wav(wav):
    info = probe(wav)
    assert info.format == "wav"
    assert info.duration == pytest.approx(2.0)
    assert (info.audio.rate, info.audio.channels) == (16000, 1)
    assert info.video is None


def test_video_with_audio(mp4):
    info = probe(mp4)
    assert info.streams == 2
    assert info.duration == pytest.approx(2.0, abs=0.1)
    assert info.audio.codec == "aac"
    assert (info.video.width, info.video.height) == (64, 48)
    assert info.video.fps == pytest.approx(10)


def test_stereo_and_other_rate(tmp_path):
    clip = write_clip(tmp_path / "s.mkv", signal([("tone", 1.0)], rate=48000), 48000, channels=2)
    info = probe(clip)
    assert (info.audio.rate, info.audio.channels) == (48000, 2)


def test_missing_file(tmp_path):
    with pytest.raises(MediaError, match="no such file"):
        probe(tmp_path / "nope.mp4")


def test_directory_is_not_a_file(tmp_path):
    with pytest.raises(MediaError, match="no such file"):
        probe(tmp_path)


def test_empty_file(tmp_path):
    (tmp_path / "e.mp4").write_bytes(b"")
    with pytest.raises(MediaError, match="empty"):
        probe(tmp_path / "e.mp4")


@pytest.mark.parametrize("data", [b"hello, this is text\n", bytes(range(256)) * 64])
def test_not_media(tmp_path, data):
    (tmp_path / "x.mp4").write_bytes(data)
    with pytest.raises(MediaError, match="not a media file"):
        probe(tmp_path / "x.mp4")


def test_truncated_mp4_is_refused(tmp_path, mp4):
    data = mp4.read_bytes()
    cut = tmp_path / "cut.mp4"
    cut.write_bytes(data[: len(data) // 2])
    with pytest.raises(MediaError):
        probe(cut)


def test_concat_playlist_cannot_pull_in_another_file(tmp_path, wav):
    # Without the demuxer allow-list, ffmpeg opens this as a concat playlist and reads talk.wav.
    trap = tmp_path / "trap.mkv"
    trap.write_text(f"ffconcat version 1.0\nfile {wav.name}\n")
    with pytest.raises(MediaError, match="not a media file"):
        probe(trap)


def test_hls_playlist_is_refused(tmp_path, wav):
    trap = tmp_path / "trap.m3u8"
    trap.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2.0,\n{wav.name}\n#EXT-X-ENDLIST\n")
    with pytest.raises(MediaError, match="not a media file"):
        probe(trap)


def test_no_audio_stream(tmp_path):
    clip = write_clip(
        tmp_path / "v.mp4", signal([("silence", 1.0)]), video=(64, 48, 10), audio=False
    )
    with pytest.raises(MediaError, match="no audio"):
        probe(clip)


def test_too_long(wav):
    with pytest.raises(MediaError, match="over the 1 s cap"):
        probe(wav, Caps(max_seconds=1))


def test_too_big(wav):
    with pytest.raises(MediaError, match="byte cap"):
        probe(wav, Caps(max_bytes=1000))


def test_too_many_streams(mp4):
    with pytest.raises(MediaError, match="streams"):
        probe(mp4, Caps(max_streams=1))


@pytest.mark.parametrize("caps", [Caps(max_width=32), Caps(max_height=32)])
def test_resolution_over_cap(mp4, caps):
    with pytest.raises(MediaError, match="64x48"):
        probe(mp4, caps)


def test_caps_at_the_limit_pass(mp4):
    info = probe(mp4, Caps(max_streams=2, max_width=64, max_height=48, max_seconds=2.1))
    assert info.video.width == 64


def test_accepts_str_path(wav):
    assert probe(str(wav)).path == wav
