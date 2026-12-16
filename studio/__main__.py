"""Command line: python -m studio [serve|list|check|storyboard|render] ..."""
from __future__ import annotations

import argparse
import json

from . import db, pipeline


def main() -> None:
    p = argparse.ArgumentParser(prog="studio")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="open the dashboard")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8800)
    sub.add_parser("setup", help="download the free Kokoro voice and check tools")
    sub.add_parser("list", help="list projects")
    for name in ("check", "storyboard", "render"):
        c = sub.add_parser(name)
        c.add_argument("project")
    args = p.parse_args()

    if args.cmd == "setup":
        from .setup import run_setup
        run_setup()
        return
    pipeline.sync_projects()
    if args.cmd == "serve":
        import uvicorn
        print(f"Studio dashboard: http://{args.host}:{args.port}")
        uvicorn.run("studio.web.app:app", host=args.host, port=args.port, log_level="warning")
    elif args.cmd == "list":
        for r in db.rows("SELECT id, channel, status, title FROM projects ORDER BY channel, id"):
            print(f"{r['status']:<18} {r['channel']:<20} {r['id']:<24} {r['title']}")
    elif args.cmd == "check":
        print(json.dumps(pipeline.check(args.project), indent=2))
    elif args.cmd == "storyboard":
        for path in pipeline.storyboard(args.project):
            print(path)
    elif args.cmd == "render":
        job = pipeline.Job(args.project)
        try:
            print(pipeline.generate(args.project, job))
        finally:
            print("\n".join(job.lines))


if __name__ == "__main__":
    main()
