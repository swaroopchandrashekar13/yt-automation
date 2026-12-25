"""Run a full offline HD job against a fresh local database without starting a publisher."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile


def main():
    home = Path(__file__).resolve().parents[1]
    output = home.parent / "output"
    output.mkdir(exist_ok=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, help="Check an existing isolated quick-hd-* job without rerendering")
    args = parser.parse_args()
    root = args.check.resolve() if args.check else Path(tempfile.mkdtemp(prefix="quick-hd-", dir=output))
    if root.parent != output or not root.name.startswith("quick-hd-") or (root/".env").exists():
        parser.error("Expected an isolated verification folder under output/")
    models = home / "models"
    model, voices = models / "kokoro.onnx", models / "voices.bin"
    if not model.exists() or not voices.exists():
        models = home.parent / "models"
        model, voices = models / "kokoro-v1.0.onnx", models / "voices-v1.0.bin"
    if not args.check and not (model.is_file() and voices.is_file()):
        parser.error("Install the local Kokoro model with the Studio setup script first.")
    os.chdir(root)
    for k in list(os.environ):
        if k.startswith("CREATOR_OS_"):
            del os.environ[k]
    os.environ.update(
        CREATOR_OS_DATA_DIR=str(root), CREATOR_OS_LLM_CHAIN="offline",
        CREATOR_OS_RESEARCH_CHAIN="seed_pack", CREATOR_OS_TTS_CHAIN="kokoro",
        CREATOR_OS_KOKORO_VOICE="af_heart", CREATOR_OS_OPENING="off",
        CREATOR_OS_KOKORO_MODEL_PATH=str(model),
        CREATOR_OS_KOKORO_VOICES_PATH=str(voices),
        CREATOR_OS_OWNER_TOKEN=secrets.token_hex(24),
        CREATOR_OS_PRIVATE_ONLY="true", CREATOR_OS_ALLOW_PAID_CALLS="false",
        CREATOR_OS_SEO_COMPETITOR_CHECK="false", CREATOR_OS_RENDER_WORKERS="2",
    )
    from fastapi.testclient import TestClient
    from creator_os.api.main import app
    from creator_os.agents.distribution import QAIn, VideoQAAgent
    from creator_os.quick import check_cut
    from creator_os.db import init_db, session, Video
    from creator_os.orchestrator import graph
    init_db()
    client = TestClient(app, headers={"Authorization": "Bearer "+os.environ["CREATOR_OS_OWNER_TOKEN"]})
    if args.check:
        rid, = [p.name for p in (root / "media").glob("run_*")]
    else:
        response = client.post("/api/runs", json={"episode_format":"quick_explainer", "topic_slug":"mars-climate-orbiter-units"})
        response.raise_for_status()
        rid = response.json()["run_id"]
        print(root, rid, flush=True)
        result = graph.execute(rid, fresh=True)
        assert result["status"] == "awaiting_approval", result
    assert client.get("/api/runs/"+rid).json()["status"] == "awaiting_approval"
    listing = client.get("/api/videos")
    listing.raise_for_status()
    items = listing.json()
    assert len(items) == 3
    for item in items:
        assert not item["approved"] and item["run_id"] == rid
        stream = client.get(item["file_url"], headers={"Range": "bytes=0-63"})
        assert stream.status_code == 206 and b"ftyp" in stream.content
        assert client.get(item["captions_vtt_url"]).text.startswith("WEBVTT")
        assert "-->" in client.get(item["captions_url"]).text
        if item["kind"] == "long":
            assert client.get(item["thumbnail_url"]).status_code == 200
    with session() as db:
        rows = db.query(Video).filter_by(run_id=rid).all()
        assert sorted(v.kind for v in rows) == ["long", "short", "short"]
        for v in rows:
            assert v.qa["passed"] and v.compliance["passed"]
            if args.check:
                # Reread the actual bytes after a local edit instead of relying on saved results.
                payload = QAIn(video_path=v.path, captions_path=v.captions_path, kind=v.kind, min_duration_s=60)
                qa = VideoQAAgent().execute(payload, rid).model_dump()
                check_cut(qa, v.path, v.kind)
                assert qa["passed"], qa
                v.qa = qa
            assert Path(v.captions_path).is_file()
            if v.kind == "long":
                assert Path(v.thumbnail_path).is_file()
            info = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-of","json",v.path]))
            video = next(s for s in info["streams"] if s["codec_type"]=="video")
            assert any(s["codec_type"]=="audio" for s in info["streams"])
            assert (video["width"],video["height"]) == ((1920,1080) if v.kind=="long" else (1080,1920))
            print(v.kind, v.duration_s, v.path)
    print("Verified through owner approval. No upload requested.")


if __name__ == "__main__":
    main()
