"""Command line: python -m studio <command>

  serve                       open the dashboard (http://127.0.0.1:8800) and run the production queue
  together [--on-demand]      Creator OS (:8000) and the dashboard (:8800) in one process, always on
                              (--on-demand: stop when idle and let Windows start it when the next video is due)
  keep-on [--off]             what Windows runs at sign-in and every 10 minutes: start it if it isn't running
                              (--off: stop starting it automatically)
  queue [start|stop]          the production queue: every video and its stage; start or stop it
  setup                       download the free Kokoro voice and check tools
  doctor                      check Python packages, ffmpeg, espeak-ng, Kokoro, OAuth client and tokens
  list                        list projects
  channels                    check every channel profile
  check|storyboard|render ID  check, preview or render one story
  make ID                     render, then upload the video and Short as Private
  make --from-creator-os PATH --channel SLUG
                              turn a Creator OS run or research pack into a story, then make it
  render-all [--channel SLUG] render every story that has no video waiting for review
  connect SLUG                sign in and store that channel's token (one per channel)
  disconnect SLUG             revoke and delete a channel's token
  youtube                     which channels are connected, and today's quota
  upload ID [--only main|short|part1|part2|part3]
                              upload a rendered story's video and Short as Private
  uploads [--channel SLUG]    the upload log with YouTube video IDs
"""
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
    tg = sub.add_parser("together", help="Creator OS and the dashboard in one process")
    tg.add_argument("--host", default="127.0.0.1")
    tg.add_argument("--port", type=int, default=8800)
    tg.add_argument("--creator-port", type=int, default=8000)
    tg.add_argument("--on-demand", action="store_true", help="stop when idle; Windows starts it when work is due")
    tg.add_argument("--stay-on", action="store_true", help=argparse.SUPPRESS)   # the default now
    ko = sub.add_parser("keep-on", help="start it if it isn't running (Windows runs this every 10 minutes)")
    ko.add_argument("--off", action="store_true", help="stop starting it automatically")
    q = sub.add_parser("queue", help="show the production queue, or start or stop it")
    q.add_argument("action", nargs="?", choices=["start", "stop"], default="")
    sub.add_parser("setup", help="download the free Kokoro voice and check tools")
    sub.add_parser("doctor", help="check everything the studio needs on this computer")
    sub.add_parser("list", help="list projects")
    sub.add_parser("channels", help="check every channel profile")
    for name in ("check", "storyboard", "render"):
        c = sub.add_parser(name)
        c.add_argument("project")
    mk = sub.add_parser("make", help="render a story, then upload the video and Short as Private")
    mk.add_argument("project", nargs="?", default="")
    mk.add_argument("--from-creator-os", default="", help="a Creator OS run id, run folder, or research pack (.json)")
    mk.add_argument("--channel", default="", help="channel for a story made from Creator OS")
    mk.add_argument("--id", default="", help="project id for a story made from Creator OS")
    mk.add_argument("--no-upload", action="store_true", help="render only")
    sub.add_parser("connect").add_argument("channel")
    sub.add_parser("disconnect").add_argument("channel")
    sub.add_parser("youtube", help="connected channels and today's quota")
    up = sub.add_parser("upload", help="upload a rendered story as Private")
    up.add_argument("project")
    up.add_argument("--only", choices=["main", "short", "part1", "part2", "part3"], default="")
    ul = sub.add_parser("uploads", help="the upload log")
    ul.add_argument("--channel", default="")
    ra = sub.add_parser("render-all", help="render every story that has no video waiting for review")
    ra.add_argument("--channel", default="")
    args = p.parse_args()

    if args.cmd == "setup":
        from .setup import run_setup
        run_setup()
        return
    if args.cmd == "doctor":
        from .setup import doctor
        raise SystemExit(0 if doctor() else 1)
    if args.cmd == "keep-on":
        from . import ondemand
        if args.off:
            print(ondemand.book(None).replace("Nothing is due, so it", "It"))
        else:
            ondemand.start_if_stopped()
        return
    pipeline.sync_projects()
    if args.cmd == "serve":
        import uvicorn

        print(f"Studio dashboard: http://{args.host}:{args.port}")
        uvicorn.run("studio.web.app:app", host=args.host, port=args.port, log_level="warning")
    elif args.cmd == "together":
        from . import together
        from .creator_os import creator_os_home
        print(f"Creator OS: http://127.0.0.1:{args.creator_port}   Studio: http://{args.host}:{args.port}", flush=True)
        on_demand = args.on_demand and not args.stay_on
        if not on_demand:
            from . import ondemand
            print(ondemand.keep_running(), flush=True)
        together.run(creator_os_home(), args.host, args.port, args.creator_port, on_demand=on_demand)
    elif args.cmd == "queue":
        from . import production
        if args.action:
            production.set_production(args.action == "start")
        s = production.summary()
        print(f"Production is {'on (it runs while the studio is running)' if s['on'] else 'off'}.")
        for c in s["channels"]:
            print(f"{c['name']:<18} {c['in_progress']} in progress, {c['waiting']} waiting, {c['review']} to review, {c['failed']} failed")
        for v in s["videos"]:
            print(f"  {v['status']:<9} {v['stage_name']:<10} {v['channel']:<18} {v['title']}" + (f"  ({v['note']})" if v["note"] else ""))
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
    elif args.cmd in ("connect", "disconnect", "youtube", "upload", "uploads", "make"):
        _youtube_cmd(args)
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


def _youtube_cmd(args) -> None:
    from .youtube import auth, quota, upload

    try:
        if args.cmd == "connect":
            who = auth.connect(args.channel)
            print(f"Connected {args.channel} to {who['title']} ({who['handle']}, channel id {who['id']}).")
        elif args.cmd == "disconnect":
            print("Disconnected." if auth.disconnect(args.channel) else "That channel wasn't connected.")
        elif args.cmd == "youtube":
            for slug, st in auth.status().items():
                state = (f"connected to {st['identity']['title']} ({st['identity']['handle']})" if st["connected"]
                         else (f"PROBLEM: {st['problem']}" if st["problem"] else f"not connected (python -m studio connect {slug})"))
                print(f"{st['name']:<18} {st['handle']:<22} {state}")
            u = quota.used_today()
            print(f"\nQuota today (Pacific {u['day']}): {u['units']} of {u['units_limit']} units, "
                  f"{u['uploads']} of {u['uploads_limit']} uploads")
            print(f"OAuth client file: {auth.client_secrets_file()} ({'found' if auth.client_secrets_file().exists() else 'missing'})")
        elif args.cmd == "upload":
            formats = (args.only,) if args.only else None
            for r in upload.upload_project(args.project, formats):
                _print_result(r)
        elif args.cmd == "uploads":
            for r in upload.uploads(args.channel):
                print(f"{r['started_at'][:16]}  {r['channel']:<18} {r['project_id']:<24} {r['format']:<5} "
                      f"{r['status']:<9} {r['privacy']:<7} {r['youtube_video_id'] or '-'}"
                      + (f"  {r['error'].splitlines()[0][:80]}" if r["error"] else ""))
        elif args.cmd == "make":
            _make(args)
    except (auth.NotConnected, auth.WrongChannel, quota.QuotaExceeded, upload.UploadError) as exc:
        raise SystemExit(f"Not uploaded: {exc}")


def _print_result(r: dict) -> None:
    if r.get("skipped"):
        print(f"{r['format']}: already uploaded as {r['youtube_video_id']}, skipped")
    else:
        print(f"{r['format']}: Private, video ID {r['youtube_video_id']}  https://studio.youtube.com/video/{r['youtube_video_id']}/edit")


def _make(args) -> None:
    from .youtube import auth, upload

    pid = args.project
    if args.from_creator_os:
        if not args.channel:
            raise SystemExit("Say which channel the story is for, with --channel (e.g. the-unseen-years).")
        from .creator_os import import_story
        path = import_story(args.from_creator_os, args.channel, args.id or None)
        pipeline.sync_projects()
        pid = path.parent.name
        print(f"Story written to {path}. Check it before you publish anything: python -m studio check {pid}")
    if not pid:
        raise SystemExit("Give a project id, or --from-creator-os PATH --channel SLUG.")
    problems = [i for i in pipeline.check(pid) if i["level"] == "error"]
    if problems:
        print(json.dumps(problems, indent=2))
        raise SystemExit(f"{pid} has problems to fix before it can be rendered.")
    job = pipeline.Job(pid)
    try:
        print(pipeline.generate(pid, job))
    finally:
        print("\n".join(job.lines))
    settings = db.get_settings()
    if settings.get("upload_by_hand", True) and not args.no_upload:
        print("\nRendered. You upload by hand: it's on the front page's To upload list.")
        return
    if args.no_upload or settings.get("auto_upload_private"):
        return  # with auto-upload on, generate() has already uploaded
    ch = db.row("SELECT channel FROM projects WHERE id=?", pid)["channel"]
    if not auth.token_file(ch).exists():
        print(f"\nRendered. Not uploaded: {ch} isn't connected (python -m studio connect {ch}).")
        return
    for r in upload.upload_project(pid):
        _print_result(r)


if __name__ == "__main__":
    main()
