"""One heavy job at a time.

Making a video (voice, scenes, the edit, Shorts, QA) uses every core. When the studio (yt-automation) runs in the
same process as Creator OS, both take this lock before such work, so a Fatal Flaws render and a studio render never
run at the same time. In a process of its own, nothing else takes it and nothing waits."""
from __future__ import annotations

import threading
from contextlib import contextmanager

LOCK = threading.RLock()
_holder = threading.local()
current: dict = {}   # who is working now, for the dashboards: {"by": ..., "what": ...}


@contextmanager
def heavy(by: str, what: str = ""):
    with LOCK:
        depth = getattr(_holder, "depth", 0)
        _holder.depth = depth + 1
        if not depth:
            current.update(by=by, what=what)
        try:
            yield
        finally:
            _holder.depth = depth
            if not depth:
                current.clear()
