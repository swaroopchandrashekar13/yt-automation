"""Command line: creator-os <command>.

  prepare-cut BOOK          prepare an investigation for editorial review
  render-cut RUN_ID         render an approved book with imported takes or local Kokoro
  init                      create the database and a default channel
  run [--topic SLUG]        run the production pipeline until it needs approval
  resume RUN_ID             continue a paused or failed run from its last checkpoint
  approve RUN_ID [--privacy private|unlisted] (default private) [--publish-at ISO]
                            approve the run's videos and upload them
  reject RUN_ID             finish the run without uploading
  status [RUN_ID]           show runs / one run
  agents                    list agents with their schemas and permissions
  youtube-auth-url          print the OAuth consent URL (web flow)
  analytics                 collect analytics for uploaded videos
  growth                    compare the latest engagement snapshots by video type
  upload-sample FOLDER [--privacy private|unlisted] [--yes]
                            upload a finished sample folder (long form + Shorts)
  llm-check [--provider NAME] [--web]
                            show the LLM chain and send one tiny test prompt through
                            each provider that is set up (Claude Code, Codex, Gemini, ...)
  topic-check QUERY [QUERY ...] [--refresh]
                            demand and competition on YouTube for candidate topics
                            (100 quota units per topic, cached 14 days)
  peer-research [--handle @NAME ...]
                            how peer channels package their videos; the SEO step
                            uses their best titles as format examples
  gpu-setup [--profile budget|budget_wan|fast|standard|high] [--make-default] ...
                            AI video: budget (default) rents an hourly 24 GB GPU per
                            run and deletes it when the clips are done; the others
                            create a RunPod Serverless endpoint. Makes one test clip
                            and writes the setup into .env (asks before it spends)
  export-story SOURCE --channel SLUG [--id ID] [--out PATH]
                            write a run (id or folder) or research pack as a studio
                            story.yaml for one of the studio's channels; render and
                            upload it with: python -m studio make ID (yt-automation)
  gpu-status                the AI video endpoints and GPU machines on your RunPod account
  gpu-teardown [--profile NAME] [--yes]
                            remove a profile's RunPod endpoint or GPU machine
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .db import Channel, Run, init_db, session
from .logging_setup import setup_logging


def main(argv=None):
    ap = argparse.ArgumentParser(prog="creator-os")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("prepare-cut").add_argument("book", type=Path)
    director = sub.add_parser("direct-cut")
    director.add_argument("book", type=Path)
    director.add_argument("--out", type=Path, required=True)
    sub.add_parser("estimate-elevenlabs").add_argument("book", type=Path)
    cut = sub.add_parser("render-cut")
    cut.add_argument("run_id")
    cut.add_argument("--approve-digest", required=True)
    cut.add_argument("--voice", choices=["recorded", "elevenlabs", "elevenlabs-api", "kokoro"], required=True)
    cut.add_argument("--confirm-audio-rights", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("--topic")
    r.add_argument("--niche", default="")
    r.add_argument("--visuals", choices=["motion_graphics", "ai_video"], help="default: CREATOR_OS_DEFAULT_VISUALS")
    r.add_argument("--video-profile", help="AI video profile: budget, budget_wan, fast, standard, high")
    r.add_argument("--max-ai-clips", type=int, help="how many clips get AI footage at most (0 = no limit); the rest motion graphics")
    sub.add_parser("resume").add_argument("run_id")
    a = sub.add_parser("approve")
    a.add_argument("run_id")
    a.add_argument("--privacy", default="private", choices=["unlisted", "private", "public"])
    a.add_argument("--publish-at")
    a.add_argument("--schedule", type=Path, help="JSON mapping of video IDs to ISO timestamps with offsets")
    sub.add_parser("reject").add_argument("run_id")
    sub.add_parser("status").add_argument("run_id", nargs="?")
    sub.add_parser("agents")
    sub.add_parser("youtube-auth-url")
    sub.add_parser("analytics")
    sub.add_parser("growth")
    us = sub.add_parser("upload-sample")
    us.add_argument("folder")
    us.add_argument("--privacy", default="private", choices=["unlisted", "private"])
    us.add_argument("--yes", action="store_true", help="skip the confirmation question")
    lc = sub.add_parser("llm-check")
    lc.add_argument("--provider", default="", help="test only this provider (claude_code, codex, gemini, ...)")
    lc.add_argument("--web", action="store_true", help="also test web search (research/fact-check mode)")
    tc = sub.add_parser("topic-check")
    tc.add_argument("queries", nargs="+", help="topics as people would search for them, e.g. 'Quebec Bridge collapse'")
    tc.add_argument("--refresh", action="store_true", help="search again even if a result from the last 14 days is cached")
    pr = sub.add_parser("peer-research")
    pr.add_argument("--handle", action="append", default=[], help="a peer channel's @handle (repeatable); default: the built-in list")
    g = sub.add_parser("gpu-setup", help="set up the AI video model on RunPod and wire it in")
    g.add_argument("--profile", help="budget (default: hourly 24 GB GPU per run), budget_wan, fast, standard or high")
    g.add_argument("--max-ai-clips", type=int, help="budget profiles: how many clips a video gets AI footage for (default 15)")
    g.add_argument("--image", help="worker image; default ghcr.io/<you>/ai-creator-os-gpu-worker:latest")
    g.add_argument("--yes", action="store_true", help="don't ask before creating the endpoint and the test clip")
    g.add_argument("--skip-test", action="store_true", help="create the endpoint without making a test clip")
    g.add_argument("--make-default", action="store_true", help="new runs use AI video clips unless they choose otherwise")
    g.add_argument("--allow-paid-calls", action="store_true", help="set CREATOR_OS_ALLOW_PAID_CALLS=true (needed for any paid call)")
    g.add_argument("--daily-budget", type=float, help="CREATOR_OS_DAILY_BUDGET_USD (all paid calls)")
    g.add_argument("--monthly-budget", type=float, help="CREATOR_OS_MONTHLY_BUDGET_USD (all paid calls)")
    g.add_argument("--max-usd-per-video", type=float, help="GPU spending cap per video")
    g.add_argument("--gpu-monthly-budget", type=float, help="GPU spending cap per month")
    g.add_argument("--env-file", default=".env")
    ex = sub.add_parser("export-story", help="write a run or research pack as a studio story.yaml")
    ex.add_argument("source", help="run id, run folder (data/media/<run>) or research pack .json")
    ex.add_argument("--channel", required=True, help="studio channel slug, e.g. the-unseen-years")
    ex.add_argument("--id", default="", help="story id (default: from the topic)")
    ex.add_argument("--out", default="", help="file or folder to write to (default: the studio's projects folder)")
    sub.add_parser("gpu-status")
    gt = sub.add_parser("gpu-teardown")
    gt.add_argument("--profile")
    gt.add_argument("--yes", action="store_true")
    gt.add_argument("--env-file", default=".env")
    args = ap.parse_args(argv)
    setup_logging("WARNING")
    init_db()
    from .orchestrator import graph as orch

    if args.cmd == "prepare-cut":
        from .documentary import prepare
        print(json.dumps(prepare(args.book), indent=2))
    elif args.cmd == "direct-cut":
        from .documentary import direct_shots, prepare
        from .providers.llm import LLMChain
        if args.out.exists():
            ap.error("Choose a new shot plan filename")
        plan = direct_shots(json.loads(args.book.read_text(encoding="utf8")), LLMChain())
        with args.out.open("x", encoding="utf8") as f:
            json.dump(plan, f, indent=2)
        print(json.dumps(prepare(args.out), indent=2))
    elif args.cmd == "estimate-elevenlabs":
        from .documentary import compile_book
        from .providers.elevenlabs import generate
        takes = compile_book(json.loads(args.book.read_text(encoding="utf8")))[3]
        print(json.dumps(generate(args.book.parent, takes, dry_run=True), indent=2))
    elif args.cmd == "render-cut":
        from .documentary import approve_cut
        approve_cut(args.run_id, args.approve_digest, args.voice, args.confirm_audio_rights)
        result = orch.execute(args.run_id, fresh=True)
        print(json.dumps(result, indent=2))
        if result["status"] == "failed":
            raise SystemExit(1)
    elif args.cmd == "init":
        with session() as s:
            if not s.query(Channel).first():
                s.add(Channel(name="My Channel", brand={"name": "Creator OS"}))
        print("initialised")
    elif args.cmd == "run":
        rid = orch.create_run({"topic_slug": args.topic, "niche": args.niche, **({"visuals": args.visuals} if args.visuals else {}),
                               **({"video_profile": args.video_profile} if args.video_profile else {}),
                               **({"max_ai_clips": args.max_ai_clips} if args.max_ai_clips is not None else {})})
        print(json.dumps(orch.execute(rid, fresh=True), indent=2))
    elif args.cmd == "resume":
        print(json.dumps(orch.execute(args.run_id), indent=2))
    elif args.cmd == "approve":
        print(json.dumps(orch.execute(args.run_id, resume={"approved": True, "privacy": args.privacy, "publish_at": args.publish_at, "schedule": json.loads(args.schedule.read_text(encoding="utf-8")) if args.schedule else {}}), indent=2))
    elif args.cmd == "reject":
        print(json.dumps(orch.execute(args.run_id, resume={"approved": False}), indent=2))
    elif args.cmd == "status":
        with session() as s:
            if args.run_id:
                r = s.get(Run, args.run_id)
                print(json.dumps({"id": r.id, "status": r.status, "step": r.current_step, "error": r.error}, indent=2))
            else:
                for r in s.query(Run).order_by(Run.created_at.desc()).limit(20):
                    print(r.id, r.status, r.current_step, (r.error or "")[:120])
    elif args.cmd == "agents":
        from .agents.registry import AGENTS

        for a_ in AGENTS:
            print(f"{a_['name']:<22} {a_['status']:<10} {a_['responsibility']}")
    elif args.cmd == "youtube-auth-url":
        from .youtube.client import authorization_url

        print(authorization_url()[0])
    elif args.cmd == "analytics":
        from .agents.distribution import AnalyticsAgent

        print(AnalyticsAgent().run({}, "analytics").model_dump_json(indent=2))
    elif args.cmd == "growth":
        from .agents.distribution import GrowthOptimizationAgent

        report = GrowthOptimizationAgent().run({}, "growth")
        print(json.dumps(report.model_dump(), indent=2))
    elif args.cmd == "upload-sample":
        from .samples import SampleError, upload_sample

        try:
            upload_sample(args.folder, args.privacy, confirm=(lambda q: "yes") if args.yes else input)
        except SampleError as e:
            raise SystemExit(f"Not uploaded: {e}")
    elif args.cmd == "llm-check":
        llm_check(args.provider, args.web)
    elif args.cmd == "topic-check":
        topic_check(args.queries, args.refresh)
    elif args.cmd == "peer-research":
        peer_research(args.handle)
    elif args.cmd == "export-story":
        export_story(args)
    elif args.cmd in ("gpu-setup", "gpu-status", "gpu-teardown"):
        from . import gpu_setup

        try:
            if args.cmd == "gpu-setup":
                gpu_setup.run_setup(args.profile, args.image, yes=args.yes, skip_test=args.skip_test, env_file=args.env_file,
                                    make_default=args.make_default, allow_paid_calls=args.allow_paid_calls,
                                    daily_budget=args.daily_budget, monthly_budget=args.monthly_budget,
                                    max_usd_per_video=args.max_usd_per_video, gpu_monthly_budget=args.gpu_monthly_budget,
                                    max_clips=args.max_ai_clips)
            elif args.cmd == "gpu-status":
                gpu_setup.status()
            else:
                gpu_setup.teardown(args.profile, yes=args.yes, env_file=args.env_file)
        except (gpu_setup.SetupError, ValueError) as e:
            raise SystemExit(str(e))


def export_story(args) -> None:
    from .config import get_settings
    from .studio_export import ExportError, export, studio_channel

    st = get_settings()
    try:
        name = ""
        if st.studio_dir.exists():
            name = studio_channel(st.studio_dir, args.channel).get("name", "")
        elif not args.out:
            raise ExportError(f"The studio isn't at {st.studio_dir}. Set CREATOR_OS_STUDIO_DIR, or give --out.")
        out = Path(args.out) if args.out else st.studio_dir / "projects"
        path = export(args.source, args.channel, out, args.id or None, name, data_dir=st.data_dir)
    except ExportError as e:
        raise SystemExit(f"Not exported: {e}")
    import yaml

    sid = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("id", path.parent.name)
    print(f"Wrote {path}")
    if path.name != "story.yaml" or path.parent.parent.resolve() != (st.studio_dir / "projects").resolve():
        print(f"Copy it to the studio as projects/{sid}/story.yaml, then:")
    else:
        print("Read it, then render and upload as Private from the studio:")
    print(f"  python -m studio make {sid}")


def topic_check(queries: list[str], refresh: bool = False) -> None:
    from . import competition

    for q in queries:
        d = competition.topic_competition(q, refresh=refresh)
        if not d:
            print(f"{q}: could not check (is YouTube connected?)")
            continue
        print(f"\n{q}\n  {d['verdict']}\n  top {d['top_views']:,} views | median {d['median_views']:,} | "
              f"{d['videos_over_1m']} videos over 1M | {d['big_channels']} channels over 1M subscribers")
        for r in d["rows"][:5]:
            print(f"  {r['views']:>12,}  {r['channel'][:24]:24} {r['subs']:>11,} subs  {r['years']:>4}y  {r['title'][:70]}")


def peer_research(handles: list[str]) -> None:
    from . import competition

    data = competition.scan_peers(handles or None)
    for c in data["channels"].values():
        print(f"\n{c['name']} ({c['subs']:,} subs): {c['long_per_month']} long videos/month, {c['long_minutes_median']} min, "
              f"median {c['long_views_median']:,} views, Shorts {c['shorts_share_pct']}%, titles {c['title_chars_median']} chars, "
              f"hook + name {c['titles_hook_then_name_pct']}%")
        for b in c["best"][:3]:
            print(f"  {b['views']:>12,} ({b['x_median']}x median)  {b['title'][:80]}")
    print(f"\nSaved to {competition.research_dir() / 'peers.json'}; the SEO step uses the best titles as format examples.")


def llm_check(only: str = "", web: bool = False) -> None:
    from .config import get_settings
    from .providers.assistant import presence
    from .providers.llm import LLMChain

    st = get_settings()
    chain = LLMChain()
    print(f"LLM chain: {st.llm_chain}   (subscription only: {st.subscription_only})")
    for p in chain.providers:
        if only and p.name != only:
            continue
        where = f" -> {p.command()}" if hasattr(p, "command") else ""
        if p.name == "offline":
            print("  offline      always available (deterministic composer, no free text)")
            continue
        if p.name == "assistant":
            pr = presence()
            print(f"  assistant    {'connected' if pr['connected'] else 'not connected'} (a chat calls in through the MCP server)")
            continue
        if not p.available():
            print(f"  {p.name:<12} not set up{where}")
            continue
        for grounded in ([False, True] if web and p.supports_grounding else [False]):
            prompt = ("Use web search to find today's date and reply with it as YYYY-MM-DD only." if grounded
                      else "Reply with the single word OK.")
            try:
                res = p.generate(prompt, grounded=grounded)
                print(f"  {p.name:<12} OK{' (web search)' if grounded else ''}{where}  model={res.model}  reply={res.text.strip()[:60]!r}")
            except Exception as e:  # noqa: BLE001
                print(f"  {p.name:<12} FAILED{' (web search)' if grounded else ''}{where}: {str(e)[:300]}")
    print(f"Next call would use: {chain.active() or 'offline composer'}; research/fact-check would use: "
          f"{chain.active(grounded=True) or 'seed packs only (no web search provider)'}")


if __name__ == "__main__":
    main()
