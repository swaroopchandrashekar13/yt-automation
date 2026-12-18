"""Creator OS and the studio in one process: one window, one Python, one start.

Creator OS keeps its own address (http://127.0.0.1:8000), so Fatal Flaws' pages, its YouTube sign-in and anything
that talks to it work as before. The studio's dashboard is http://127.0.0.1:8800. Stopping either stops both.

It stays on, and keeps the computer awake while a video is being made. With on_demand, the process ends itself once
nothing is running or due soon and the dashboard has been closed for a while, after asking Windows to start it again
when the next job is due (studio/ondemand.py)."""
from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path

servers: list = []


def stop() -> None:
    for s in servers:
        s.should_exit = True


async def _serve_all(configs) -> None:
    import uvicorn

    servers[:] = [uvicorn.Server(c) for c in configs]
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    stop()   # one stopped (Ctrl+C, an error, or on-demand): stop the other too
    await asyncio.gather(*tasks, return_exceptions=True)


def run(creator_home: Path, host: str = "127.0.0.1", port: int = 8800, creator_port: int = 8000, on_demand: bool = False,
        apps=None) -> None:
    import uvicorn

    if apps is None:
        # Creator OS reads its .env and ./data from its backend folder; the studio only uses absolute paths.
        os.chdir(Path(creator_home) / "backend")
        from creator_os.api.main import app as creator_app

        from .web.app import app as studio_app
        apps = (creator_app, studio_app)
    creator_app, studio_app = apps
    configs = [uvicorn.Config(creator_app, host="127.0.0.1", port=creator_port, log_level="warning"),
               uvicorn.Config(studio_app, host=host, port=port, log_level="warning")]
    from . import ondemand
    threading.Thread(target=ondemand.stay_awake, daemon=True, name="stay-awake").start()
    if on_demand:
        threading.Thread(target=ondemand.watch, args=(stop,), daemon=True, name="on-demand").start()
    asyncio.run(_serve_all(configs))
