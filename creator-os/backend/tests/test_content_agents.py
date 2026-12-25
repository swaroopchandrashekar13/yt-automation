"""Content agents, each run on its own with the offline providers."""
import json

import pytest

from creator_os.agents import content
from creator_os.agents.common import load_json
from creator_os.db import Topic, session


def _topic(slug="tacoma-narrows-flutter"):
    return content.TopicDiscoveryAgent().run({"preferred_slug": slug}, "t-run")


def test_topic_discovery_scores_and_skips_produced():
    first = content.TopicDiscoveryAgent().run({}, "t-run")
    assert first.score > 0 and first.slug
    with session() as s:
        s.query(Topic).filter_by(slug=first.slug).one().status = "produced"
    second = content.TopicDiscoveryAgent().run({}, "t-run")
    assert second.slug != first.slug


def test_research_fact_check_script_storyboard_quality():
    t = _topic()
    r = content.ResearchAgent().run({"topic_id": t.topic_id, "slug": t.slug, "title": t.title, "angle": t.angle}, "t-run")
    assert r.provider == "seed_pack" and r.n_sources >= 3
    fc = content.FactCheckingAgent().run({"dossier_path": r.dossier_path}, "t-run")
    assert fc.method == "citation_audit" and fc.verified >= 6
    assert all(f["verification"]["sources"] for f in load_json(fc.verified_path)["facts"])
    sc = content.ScriptwritingAgent().run({"topic_id": t.topic_id, "verified_path": fc.verified_path}, "t-run")
    assert sc.word_count >= 250 and sc.provider == "offline_composer"
    sb = content.StoryboardAgent().run({"script_path": sc.script_path, "verified_path": fc.verified_path}, "t-run")
    assert sb.scenes > 5
    q = content.ContentQualityAgent().run({"script_path": sc.script_path, "storyboard_path": sb.storyboard_path}, "t-run")
    assert q.passed, q.issues


def test_fact_check_rejects_weakly_sourced_numbers(tmp_path):
    dossier = {
        "sources": [{"id": "s1", "url": "https://example.org/a", "reliability": "reference"},
                    {"id": "s2", "url": "https://example.gov/b", "reliability": "official"},
                    {"id": "s3", "url": "https://blog.example/c", "reliability": "unreliable"}],
        "facts": [{"id": "ok1", "claim": "The bridge opened in 1940.", "sources": ["s2"]},
                  {"id": "weak", "claim": "It cost 6 million dollars.", "sources": ["s1"]},
                  {"id": "blog", "claim": "Engineers were surprised.", "sources": ["s3"]},
                  {"id": "none", "claim": "Nobody saw it coming.", "sources": []}]
                 + [{"id": f"f{i}", "claim": f"Plain fact {chr(65+i)}.", "sources": ["s1"]} for i in range(6)],
        "_provider": "seed_pack",
    }
    p = tmp_path / "dossier.json"
    p.write_text(json.dumps(dossier))
    out = content.FactCheckingAgent().run({"dossier_path": str(p)}, "t-run")
    assert {r["id"] for r in out.rejected} == {"weak", "blog", "none"}
    assert out.verified == 7


def test_fact_check_refuses_thin_dossier(tmp_path):
    p = tmp_path / "dossier.json"
    p.write_text(json.dumps({"sources": [], "facts": [{"id": "a", "claim": "x", "sources": []}], "_provider": "seed_pack"}))
    with pytest.raises(Exception, match="survived fact-checking"):
        content.FactCheckingAgent().run({"dossier_path": str(p)}, "t-run")


def test_similarity_ignores_drafts_that_never_reached_viewers():
    from creator_os.db import Publication, Run, Script, Video

    t = _topic()
    r = content.ResearchAgent().run({"topic_id": t.topic_id, "slug": t.slug, "title": t.title, "angle": t.angle}, "t-run")
    fc = content.FactCheckingAgent().run({"dossier_path": r.dossier_path}, "t-run")
    sc = content.ScriptwritingAgent().run({"topic_id": t.topic_id, "verified_path": fc.verified_path}, "t-run")
    sb = content.StoryboardAgent().run({"script_path": sc.script_path, "verified_path": fc.verified_path}, "t-run")
    script = load_json(sc.script_path)

    def earlier_copy(status: str, step: str = "", uploaded: bool = False) -> None:
        with session() as s:
            run = Run(params={}, status=status, current_step=step)
            s.add(run)
            s.flush()
            s.add(Script(topic_id=t.topic_id, run_id=run.id, kind="long", content=script, content_hash=f"h-{run.id}"))
            if uploaded:
                v = Video(run_id=run.id, topic_id=t.topic_id, kind="long", path="long.mp4")
                s.add(v)
                s.flush()
                s.add(Publication(video_id=v.id, idempotency_key=f"k-{run.id}", status="uploaded", youtube_video_id="yt1"))

    def similar() -> bool:
        q = content.ContentQualityAgent().run({"script_path": sc.script_path, "storyboard_path": sb.storyboard_path}, "t-run")
        return any("too similar" in i for i in q.issues)

    earlier_copy("failed", "quality_failed")  # a rejected draft of an earlier attempt
    earlier_copy("cancelled", "write_script")
    assert not similar()  # never reached viewers: doesn't count
    earlier_copy("failed", "publish", uploaded=True)  # stopped at the upload limit after the long video went up
    assert similar()


def test_similarity_counts_finished_runs():
    from creator_os.db import Run, Script

    t = _topic()
    r = content.ResearchAgent().run({"topic_id": t.topic_id, "slug": t.slug, "title": t.title, "angle": t.angle}, "t-run")
    fc = content.FactCheckingAgent().run({"dossier_path": r.dossier_path}, "t-run")
    sc = content.ScriptwritingAgent().run({"topic_id": t.topic_id, "verified_path": fc.verified_path}, "t-run")
    sb = content.StoryboardAgent().run({"script_path": sc.script_path, "verified_path": fc.verified_path}, "t-run")
    with session() as s:
        run = Run(params={}, status="completed", current_step="done")
        s.add(run)
        s.flush()
        s.add(Script(topic_id=t.topic_id, run_id=run.id, kind="long", content=load_json(sc.script_path), content_hash="h-done"))
    q = content.ContentQualityAgent().run({"script_path": sc.script_path, "storyboard_path": sb.storyboard_path}, "t-run")
    assert any("too similar" in i for i in q.issues)


def test_quality_gate_flags_copied_script(tmp_path):
    t = _topic()
    r = content.ResearchAgent().run({"topic_id": t.topic_id, "slug": t.slug, "title": t.title, "angle": t.angle}, "t-run")
    fc = content.FactCheckingAgent().run({"dossier_path": r.dossier_path}, "t-run")
    sc = content.ScriptwritingAgent().run({"topic_id": t.topic_id, "verified_path": fc.verified_path}, "t-run")
    sb = content.StoryboardAgent().run({"script_path": sc.script_path, "verified_path": fc.verified_path}, "t-run")
    script = load_json(sc.script_path)
    for sec in script["sections"]:  # every beat says the same thing: repetitive padding
        for b in sec["beats"]:
            b["text"] = "This is the same sentence said again and again for no reason."
    bad = tmp_path / "script.json"
    bad.write_text(json.dumps(script))
    q = content.ContentQualityAgent().run({"script_path": str(bad), "storyboard_path": sb.storyboard_path}, "t-run")
    assert not q.passed and q.issues
