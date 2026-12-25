"""Technical QA and compliance agents catch bad output."""
import json
import subprocess

from creator_os.agents.distribution import ComplianceAgent, VideoQAAgent
from creator_os.db import Asset, session


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def test_qa_rejects_wrong_size_and_silent_video(tmp_path):
    out = tmp_path / "bad.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=black:s=320x240:r=24:d=150", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-t", "150", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(out))
    res = VideoQAAgent().run({"video_path": str(out), "captions_path": None, "kind": "long"}, "qa-run")
    failed = {c["check"] for c in res.checks if not c["passed"]}
    assert not res.passed
    assert "resolution" in failed and ("loudness" in failed or "dead_air" in failed)


def _verified(tmp_path, sourced=True):
    p = tmp_path / "verified.json"
    facts = [{"id": "f1", "claim": "c", "narration": "n", **({"verification": {"sources": ["https://x.gov"]}} if sourced else {})}]
    p.write_text(json.dumps({"facts": facts}))
    return str(p)


GOOD_META = {"title": "How a unit mix-up lost a Mars probe", "contains_synthetic_media": True,
             "description": "Narrated with an AI voice.\n\nSources\n- https://x.gov"}


def _asset(run_id, license_):
    with session() as s:
        s.add(Asset(run_id=run_id, kind="music", path="/tmp/m.wav", provider="procedural", license=license_, meta={}))


def test_compliance_passes_clean_video(tmp_path):
    _asset("c1", {"license": "original work", "commercial_use": True})
    res = ComplianceAgent().run({"video_id": "v1", "verified_path": _verified(tmp_path), "metadata": GOOD_META}, "c1")
    assert res.passed, res.checks


def test_compliance_rejects_uncertain_licence_and_missing_disclosure(tmp_path):
    _asset("c2", {"license": "unknown"})
    meta = {**GOOD_META, "contains_synthetic_media": False, "title": "SHOCKING truth they don't want you to know!!!"}
    res = ComplianceAgent().run({"video_id": "v2", "verified_path": _verified(tmp_path, sourced=False), "metadata": meta}, "c2")
    failed = {c["check"] for c in res.checks if not c["passed"]}
    assert not res.passed
    assert {"asset_licences", "claims_sourced", "synthetic_disclosure", "misleading_title"} <= failed
