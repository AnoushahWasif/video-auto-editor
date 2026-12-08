import numpy as np
import pytest
from clips import signal, write_clip

from vidcut import audio
from vidcut.probe import Caps, MediaError

PARTS = [("tone", 1.0), ("silence", 0.5), ("tone", 0.5, 440)]


def rms(samples, start, end):
    window = np.asarray(samples[int(start * audio.RATE) : int(end * audio.RATE)])
    return float(np.sqrt(np.mean(window**2)))


def test_wav_keeps_tone_and_silence_in_place(tmp_path):
    src = write_clip(tmp_path / "talk.wav", signal(PARTS))
    samples = audio.extract(src, tmp_path / "talk.f32")
    assert samples.dtype == np.float32
    assert len(samples) == 2 * audio.RATE
    assert rms(samples, 0.05, 0.95) > 0.3
    assert rms(samples, 1.05, 1.45) < 0.001
    assert rms(samples, 1.55, 1.95) > 0.3


def test_48k_stereo_aac_is_resampled_to_16k_mono(tmp_path):
    src = write_clip(tmp_path / "talk.mkv", signal(PARTS, rate=48000), 48000, channels=2)
    samples = audio.extract(src, tmp_path / "talk.f32")
    # aac adds up to one frame of padding at each end
    assert len(samples) == pytest.approx(2 * audio.RATE, abs=0.1 * audio.RATE)
    assert rms(samples, 1.15, 1.4) < 0.01
    assert rms(samples, 0.1, 0.9) > 0.3


def test_video_file_gives_its_audio(tmp_path):
    src = write_clip(tmp_path / "talk.mp4", signal(PARTS), video=(64, 48, 10))
    samples = audio.extract(src, tmp_path / "talk.f32")
    assert rms(samples, 1.15, 1.4) < 0.01
    assert rms(samples, 1.6, 1.9) > 0.3


def test_load_reads_back_the_same_samples(tmp_path):
    src = write_clip(tmp_path / "talk.wav", signal(PARTS))
    samples = audio.extract(src, tmp_path / "talk.f32")
    assert np.array_equal(audio.load(tmp_path / "talk.f32"), samples)


def test_no_partial_file_left_behind(tmp_path):
    src = write_clip(tmp_path / "talk.wav", signal(PARTS))
    audio.extract(src, tmp_path / "talk.f32")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["talk.f32", "talk.wav"]


def test_probe_refusal_comes_through(tmp_path):
    (tmp_path / "x.mp4").write_text("not media")
    with pytest.raises(MediaError, match="not a media file"):
        audio.extract(tmp_path / "x.mp4", tmp_path / "x.f32")
    assert not (tmp_path / "x.f32").exists()


def test_caps_are_applied(tmp_path):
    src = write_clip(tmp_path / "talk.wav", signal(PARTS))
    with pytest.raises(MediaError, match="cap"):
        audio.extract(src, tmp_path / "talk.f32", Caps(max_seconds=1))


def test_stream_longer_than_the_cap_is_stopped(tmp_path):
    # Calls the decoder directly: probe would already refuse a header that admits 2 s.
    src = write_clip(tmp_path / "talk.wav", signal(PARTS))
    dst = tmp_path / "talk.f32"
    with pytest.raises(MediaError, match="decodes to more than"):
        audio._decode(str(src), str(dst), 1.0)
    assert not dst.exists()
    assert not (tmp_path / "talk.f32.part").exists()


def test_corrupt_audio_data(tmp_path):
    src = write_clip(tmp_path / "talk.mkv", signal([("tone", 3.0)]))
    data = bytearray(src.read_bytes())
    middle = len(data) // 2
    data[middle : middle + 2000] = bytes(2000)
    src.write_bytes(bytes(data))
    with pytest.raises(MediaError, match="could not be decoded"):
        audio.extract(src, tmp_path / "talk.f32")
    assert not (tmp_path / "talk.f32").exists()
