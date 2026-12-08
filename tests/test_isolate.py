import math
import os
import time

import pytest

from vidcut import isolate
from vidcut.probe import MediaError, probe


def test_returns_the_result():
    assert isolate.run(math.hypot, 3, 4, timeout=30) == 5


def test_media_error_keeps_its_message(tmp_path):
    with pytest.raises(MediaError, match="no such file"):
        isolate.run(probe, tmp_path / "nope.mp4", timeout=30)


def test_other_errors_become_media_errors():
    with pytest.raises(MediaError, match="decoder failed: ValueError"):
        isolate.run(int, "not a number", timeout=30)


def test_hang_is_killed():
    started = time.monotonic()
    with pytest.raises(MediaError, match="gave up after 3 s"):
        isolate.run(time.sleep, 60, timeout=3)
    assert time.monotonic() - started < 15


def test_crash_is_reported_without_waiting_for_the_timeout():
    started = time.monotonic()
    with pytest.raises(MediaError, match="exit code 3"):
        isolate.run(os._exit, 3, timeout=60)
    assert time.monotonic() - started < 15
