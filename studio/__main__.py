"""Command line: python -m studio [serve|setup|list|channels|check|storyboard|render|render-all] ..."""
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
    sub.add_parser("channels", help="check every channel profile")
    for name in ("check", "storyboard", "render"):
        c = sub.add_parser(name)
        c.add_argument("project")
    ra = sub.add_parser("render-all", help="render every story that has no video waiting for review")
    ra.add_argument("--channel", default="")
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
    elif args.cmd == "channels":
        from . import config
        bad = 0
        for slug, ch in config.load_channels().items():
            problems = config.validate_channel(ch)
            bad += bool(problems)
            print(f"{'OK ' if not problems else 'FIX'} {ch.name:<18} {ch.handle:<22} voice {ch.voice.get('voice')}, "
                  f"music {ch.music.get('generate', 'off')}, {ch.transition} transitions")
            for pr in problems:
                print("    - " + pr)
        raise SystemExit(1 if bad else 0)
    elif args.cmd == "render-all":
        ids = []
        for r in db.rows("SELECT id, channel, status FROM projects ORDER BY id"):
            if (not args.channel or r["channel"] == args.channel) and r["status"] in ("idea", "failed", "changes_requested"):
                if any(i["level"] == "error" for i in pipeline.check(r["id"])):
                    print(f"Skipping {r['id']}: it has problems to fix (run: python -m studio check {r['id']})")
                    continue
                ids.append(pipeline.start_background(r["id"]))
                print(f"Queued {r['id']}")
        pipeline.wait_for_queue()
        for j in ids:
            row = db.row("SELECT project_id, status, error FROM jobs WHERE id=?", j)
            print(f"{row['status']:<7} {row['project_id']}" + (f": {row['error'].splitlines()[0]}" if row["error"] else ""))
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
