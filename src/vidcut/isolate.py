"""Run a media function in a child process with a time limit.

ffmpeg parses untrusted files. If a crafted file makes it spin or crash, only the child dies
and the caller gets a MediaError.
"""

import multiprocessing as mp
import queue
import time
from collections.abc import Callable
from typing import Any

from vidcut.probe import MediaError


def _child(q: mp.Queue, fn: Callable, args: tuple) -> None:
    try:
        q.put(("ok", fn(*args)))
    except MediaError as e:
        q.put(("media", str(e)))
    except Exception as e:  # anything else is reported, not lost with the process
        q.put(("error", f"{type(e).__name__}: {e}"))


def run(fn: Callable, *args: Any, timeout: float) -> Any:
    """fn and args must be picklable (a module-level function)."""
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    p = ctx.Process(target=_child, args=(q, fn, args), daemon=True)
    p.start()
    deadline = time.monotonic() + timeout
    while True:
        try:
            kind, value = q.get(timeout=0.2)
            break
        except queue.Empty:
            pass
        if not p.is_alive():
            # The result may have landed just as the child exited.
            try:
                kind, value = q.get(timeout=0.5)
                break
            except queue.Empty:
                raise MediaError(f"decoder process died (exit code {p.exitcode})") from None
        if time.monotonic() > deadline:
            p.kill()
            p.join()
            raise MediaError(f"gave up after {timeout:g} s")
    p.join()
    if kind == "ok":
        return value
    if kind == "media":
        raise MediaError(value)
    raise MediaError(f"decoder failed: {value}")
