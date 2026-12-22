"""The production queue, with a fake Creator OS, a fake renderer and a fake YouTube. Nothing here goes online."""
import json
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("googleapiclient")
from test_upload import FATAL, FakeYouTube, http_error  # noqa: E402

NOW = datetime(2027, 1, 12, 9, 0, tzinfo=timezone.utc)
SLUGS = ("fortune-and-folly", "hard-light", "the-unseen-years")
IDENTITY = {"fortune-and-folly": {"id": "UC_ff", "title": "Fortune and Folly", "customUrl": "@fortuneandfollydocs"},
            "hard-light": {"id": "UC_hl", "title": "Hard Light", "customUrl": "@hardlightstories"},
            "the-unseen-years": {"id": "UC_uy", "title": "The Unseen Years", "customUrl": "@unseenyearsstories"}}


class FakeCreatorOS:
    def __init__(self):
        self.runs, self.refs, self.started, self.resumed, self.down = {}, {}, [], [], False

    def _up(self):
        from studio import creator_api
        if self.down:
            raise creator_api.Unavailable("Creator OS isn't answering")

    def start(self, ref, title, angle, channel):
        self._up()
        if ref not in self.refs or self.runs[self.refs[ref]]["status"] == "cancelled":
            self.refs[ref] = f"run_{len(self.runs)}"
            self.runs[self.refs[ref]] = {"status": "running", "current_step": "research", "error": None}
        self.started.append((title, channel))
        return self.refs[ref]

    def run(self, rid):
        self._up()
        return dict(self.runs[rid])

    def resume(self, rid):
        self._up()
        self.resumed.append(rid)
        self.runs[rid].update(status="running", error=None)

    def cancel(self, rid):
        self._up()
        self.runs[rid]["status"] = "cancelled"

    def all(self, **fields):
        for r in self.runs.values():
            r.update(fields)


class Studio:
    """Everything the queue talks to, in one place the tests can steer."""

    def __init__(self, tmp_path, monkeypatch):
        from studio import config, creator_api, db, pipeline, production
        from studio.stages import voice
        from studio.youtube import auth, quota

        self.p, self.db, self.config, self.now = production, db, config, NOW
        self.creator, self.render_error, self.yt, self.tokens = FakeCreatorOS(), {}, {}, set(SLUGS)
        self.renders = []
        monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
        monkeypatch.setattr(config, "DB_PATH", tmp_path / "output" / "t.db")
        monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects")
        monkeypatch.setattr(config, "SECRETS_DIR", tmp_path / "secrets")
        for name in ("start", "run", "resume", "cancel"):
            monkeypatch.setattr(creator_api, name, getattr(self.creator, name))
        monkeypatch.setattr(voice, "pick_engine", lambda wanted: wanted)
        monkeypatch.setattr(pipeline, "check", lambda pid: [])
        monkeypatch.setattr(pipeline, "start_background", self.render)
        monkeypatch.setattr(production, "_import", self.imported)
        monkeypatch.setattr(production, "_upload_thread", None)
        monkeypatch.setattr(db, "now", lambda: production.stamp(self.now))
        monkeypatch.setattr(auth, "client", lambda slug, build=None: self.youtube(slug))
        monkeypatch.setattr(auth, "token_file", lambda slug: tmp_path / ("yes" if slug in self.tokens else "no"))
        real_day = quota.pacific_day                          # the quota ledger runs on the test's clock too
        monkeypatch.setattr(quota, "pacific_day", lambda now=None: real_day(now or self.now))
        (tmp_path / "yes").write_text("token")
        production.set_production(True)
        db.set_setting("upload_by_hand", False)   # these tests are about the queue's own uploads; by hand is tested apart

    def youtube(self, slug):
        return self.yt.setdefault(slug, FakeYouTube(IDENTITY[slug], vid=f"vid-{slug}"))

    def imported(self, it, ch):
        pid = f"story-{it['id']}"
        self.db.upsert_project(pid, it["channel"], it["title"] + " (final title)", "story.yaml")
        return pid

    def render(self, pid):
        self.renders.append(pid)
        job = self.db.execute("INSERT INTO jobs (project_id, status, stage, started_at) VALUES (?,'running','voice',?)", pid, self.db.now())
        return job

    def finish_renders(self, error=None, stage="motion"):
        for j in self.db.rows("SELECT * FROM jobs WHERE status='running'"):
            if error:
                self.db.execute("UPDATE jobs SET status='failed', stage=?, error=? WHERE id=?", stage, error, j["id"])
                continue
            out = self.config.OUTPUT_DIR / j["project_id"]
            out.mkdir(parents=True, exist_ok=True)
            for fmt, tail in (("metadata.json", ""), ("metadata-short.json", "-short")):
                (out / f"{j['project_id']}{tail}.mp4").write_bytes(f"{j['project_id']}{tail}".encode() * 50)
                (out / fmt).write_text(json.dumps({"title": f"T {j['project_id']}{tail}", "description": "d", "tags": [],
                                                   "video_file": f"{j['project_id']}{tail}.mp4"}), encoding="utf-8")
            self.db.execute("UPDATE jobs SET status='done' WHERE id=?", j["id"])
            self.db.set_project(j["project_id"], status="ready_for_review")

    def tick(self, times=1, later=timedelta(0)):
        for _ in range(times):
            self.now += later
            self.p.tick(self.now)

    def row(self, channel, status=None):
        rows = [r for r in self.p.items("channel=? AND status NOT IN ('waiting','removed')", channel) if status in (None, r["status"])]
        return rows[-1] if rows else None

    def to_upload_stage(self):
        """Every channel's first video, rendered and about to upload (the next tick uploads one)."""
        self.tick(2)
        self.creator.all(status="completed", current_step="done")
        self.tick(2)
        self.finish_renders()

    def bodies(self, slug):
        return [i["body"] for i in self.youtube(slug).inserts]


@pytest.fixture()
def s(tmp_path, monkeypatch):
    return Studio(tmp_path, monkeypatch)


# --- moving through the stages -------------------------------------------------------

def test_a_story_goes_through_every_stage_to_a_private_upload(s):
    s.tick()
    it = s.row("hard-light")
    assert it["status"] == "running" and it["stage"] == "research"
    seen = []
    for step, stage in (("fact_check", "fact_check"), ("write_script", "script"), ("quality_gate", "script")):
        s.creator.all(current_step=step)
        s.tick()
        seen.append(s.row("hard-light")["stage"] == stage)
    s.creator.all(status="completed", current_step="done")
    s.tick(2)
    assert s.row("hard-light")["stage"] == "voice"
    for step, stage in (("motion", "visuals"), ("assemble", "render"), ("thumbnail", "thumbnail"), ("package", "package")):
        s.db.execute("UPDATE jobs SET stage=? WHERE status='running'", step)
        s.tick()
        seen.append(s.row("hard-light")["stage"] == stage)
    s.finish_renders()
    s.tick(4)
    assert all(seen)
    done = s.row("hard-light")
    assert done["status"] == "uploaded" and done["uploaded_at"]
    assert {r["status"] for r in s.p.items("status != 'waiting'")} == {"uploaded"}


def test_nothing_moves_until_production_is_started(s):
    s.p.set_production(False)
    s.tick(3)
    assert not s.creator.started and not s.p.items("status != 'waiting'")


def test_each_channel_is_briefed_from_its_own_profile(s):
    s.tick()
    briefs = {ch["slug"]: ch for _, ch in s.creator.started}
    assert set(briefs) == set(SLUGS)
    assert len({b["opening"] for b in briefs.values()}) == len({b["structure"] for b in briefs.values()}) == 3
    # every channel makes 12-20 minute episodes now (growth strategy v2), each with its own wedge and series
    assert {b["words"]["min"] for b in briefs.values()} == {1800} and {b["words"]["max"] for b in briefs.values()} == {3000}
    assert len({b["episode"]["wedge"] for b in briefs.values()}) == 3
    assert len({b["episode"]["series"][0]["hashtag"] for b in briefs.values()}) == 3


# --- cadence --------------------------------------------------------------------------

def test_one_video_at_a_time_and_the_next_one_on_the_channels_cadence(s, monkeypatch):
    chans = s.config.load_channels()
    for slug, n in (("fortune-and-folly", 1), ("hard-light", 2), ("the-unseen-years", 2)):
        chans[slug].cadence["per_week"] = n
    monkeypatch.setattr(s.config, "load_channels", lambda: chans)
    s.to_upload_stage()
    s.tick(4)
    count = lambda slug: len(s.p.items("channel=? AND status != 'waiting'", slug))  # noqa: E731
    assert [count(x) for x in SLUGS] == [1, 1, 1]
    s.tick(later=timedelta(days=3))
    assert [count(x) for x in SLUGS] == [1, 1, 1]
    s.tick(later=timedelta(hours=13))         # 3.5 days: the twice-a-week channels are due, the weekly one isn't
    assert [count(x) for x in SLUGS] == [1, 2, 2]
    s.tick(later=timedelta(days=4))
    assert count("fortune-and-folly") == 2


def test_stops_starting_videos_while_too_many_wait_for_review(s):
    ch = s.config.load_channel("hard-light")
    for n in range(ch.max_waiting_review):
        i = s.p.add_topic("hard-light", f"Done {n}")
        s.p.update(i, status="uploaded")
    s.tick()
    assert not s.row("hard-light", "running") and "waiting for your review" in s.p.channel_state(ch, s.now)["reason"]
    s.p.reviewed(s.row("hard-light", "uploaded")["id"])
    s.tick()
    assert s.row("hard-light", "running")


def test_a_video_waiting_to_be_uploaded_doesnt_stop_the_next_one(s):
    s.tick()
    held = s.row("hard-light", "running")
    s.p.update(held["id"], stage="upload", status="holding", note="Hard Light isn't connected to YouTube yet.")  # uploaded by hand later
    ch = s.config.load_channel("hard-light")
    assert s.p.channel_state(ch, s.now)["reason"] in (None, "On schedule")
    s.p.make_next("hard-light")
    assert s.row("hard-light", "running")["id"] != held["id"] and s.p.item(held["id"])["stage"] == "upload"


def test_make_next_ignores_the_schedule_but_not_a_video_in_progress(s):
    s.to_upload_stage()
    s.tick(4)
    s.p.make_next("hard-light")
    assert s.row("hard-light", "running")
    with pytest.raises(ValueError, match="One video at a time"):
        s.p.make_next("hard-light")


def test_topics_follow_the_profile_and_yours_go_first(s, monkeypatch):
    s.p.sync_topics()
    assert len(s.p.items("channel='hard-light'")) == len(s.config.load_channel("hard-light").topics)
    s.p.add_topic("hard-light", "My own idea")
    with pytest.raises(ValueError, match="already"):
        s.p.add_topic("hard-light", "my own IDEA!")
    chans = s.config.load_channels()
    dropped = chans["hard-light"].topics.pop()["title"]
    monkeypatch.setattr(s.config, "load_channels", lambda: chans)
    s.tick()
    assert s.row("hard-light")["title"] == "My own idea"
    assert dropped not in [r["title"] for r in s.p.items("channel='hard-light'")]


def test_an_existing_story_starts_at_the_voice_stage(s):
    s.db.upsert_project("pilot", "the-unseen-years", "Pilot", "x")
    s.p.add_story("pilot")
    s.tick()
    assert s.row("the-unseen-years")["project_id"] == "pilot" and s.renders == ["pilot"]


def test_paused_channel_starts_nothing(s):
    s.p.pause_channel("hard-light", True)
    s.tick()
    assert s.row("hard-light") is None and s.row("the-unseen-years")
    s.p.pause_channel("hard-light", False)
    s.tick()
    assert s.row("hard-light")


# --- retries and holds ------------------------------------------------------------------

def test_a_failed_script_is_retried_where_it_stopped_then_given_up(s):
    s.tick()
    s.creator.all(status="failed", current_step="write_script", error="RuntimeError: bad JSON")
    s.tick()
    it = s.row("hard-light")
    assert (it["status"], it["stage"], it["attempts"]) == ("retrying", "script", 1)
    s.tick()                                              # not before its time
    assert not s.creator.resumed
    s.tick(later=timedelta(minutes=3))
    assert it["run_id"] in s.creator.resumed and s.row("hard-light")["status"] == "running"
    for minutes in (0, 16):                                 # the next try fails too, and so does the last
        s.creator.all(status="failed", error="RuntimeError: bad JSON")
        s.tick(later=timedelta(minutes=minutes))
        if minutes == 0:
            assert s.row("hard-light")["attempts"] == 2
        else:
            s.creator.all(status="failed", error="RuntimeError: bad JSON")
            s.tick()
    it = s.row("hard-light")
    assert it["status"] == "failed" and it["attempts"] == s.p.MAX_ATTEMPTS and "bad JSON" in it["error"]
    s.p.retry(it["id"])
    s.tick()
    assert s.row("hard-light")["status"] == "running" and s.row("hard-light")["attempts"] == 0


def test_a_render_that_always_fails_is_not_retried_forever(s):
    s.tick(2)
    s.creator.all(status="completed", current_step="done")
    s.tick(2)
    for _ in range(3):
        s.finish_renders(error="FFmpeg failed:\nbroken")
        s.tick()
        s.tick(later=timedelta(hours=2))
        s.tick()
    it = s.row("hard-light")
    assert it["status"] == "failed" and s.renders.count(it["project_id"]) == 3


def test_a_problem_in_the_story_needs_you_not_a_retry(s, monkeypatch):
    from studio import pipeline
    monkeypatch.setattr(pipeline, "check", lambda pid: [{"level": "error", "scene": 2, "message": "States a fact but lists no source."}])
    s.tick(2)
    s.creator.all(status="completed", current_step="done")
    s.tick(2)
    it = s.row("hard-light")
    assert it["status"] == "failed" and "scene 2" in it["note"] and not s.renders


def test_waits_for_creator_os_without_using_up_attempts(s):
    s.creator.down = True
    s.tick(5, later=timedelta(minutes=5))
    it = s.row("hard-light")
    assert (it["status"], it["attempts"]) == ("holding", 0) and "isn't answering" in it["note"]
    logged = [a for a in s.p.activity() if "On hold" in a["text"]]
    assert len(logged) == 3                                # once per channel, not on every look
    s.creator.down = False
    s.tick(later=timedelta(minutes=5))
    assert s.row("hard-light")["run_id"]


def test_a_usage_limit_or_budget_pause_is_a_hold(s):
    s.tick()
    s.creator.all(status="paused", current_step="write_script", error="Usage limit reached; it resumes by itself after 14:05 UTC.")
    s.tick(3, later=timedelta(minutes=6))
    it = s.row("hard-light")
    assert (it["status"], it["stage"], it["attempts"]) == ("holding", "script", 0) and "Usage limit" in it["note"]
    s.creator.all(status="running", error=None)
    s.tick(later=timedelta(minutes=6))
    assert s.row("hard-light")["status"] == "running"


def test_thin_research_is_done_once_more_then_given_up(s):
    s.tick()
    first = s.row("hard-light")["run_id"]
    thin = ("RuntimeError: Script rejected by Content Quality: script too short for long-form (376 words); this channel needs at least 450")
    s.creator.all(status="failed", current_step="fact_check", error=thin)
    s.tick()
    it = s.row("hard-light")
    assert (it["status"], it["stage"], it["run_id"]) == ("retrying", "research", None) and s.creator.runs[first]["status"] == "cancelled"
    s.tick(later=timedelta(minutes=3))
    second = s.row("hard-light")["run_id"]
    assert second and second != first
    s.creator.runs[second].update(status="failed", current_step="fact_check", error=thin)
    s.tick()
    assert s.row("hard-light")["status"] == "failed" and "Two rounds" in s.row("hard-light")["note"]
    s.p.retry(it["id"])                                       # you can still ask for another round
    s.tick(2)
    s.creator.runs[second].update(status="failed", error=thin)
    s.tick()
    assert s.row("hard-light")["run_id"] is None


def test_being_signed_out_of_claude_does_not_use_up_topics(s):
    s.tick()
    s.creator.all(status="failed", error="NonRetryable: No research provider could research 'X': No LLM provider that can search the web is set up")
    s.tick()
    it = s.row("hard-light")
    assert (it["status"], it["attempts"]) == ("holding", 0) and "/login" in it["note"]
    s.tick(later=timedelta(minutes=31))
    assert it["run_id"] in s.creator.resumed and s.row("hard-light")["status"] == "running"


def test_no_robotic_voice_in_production(s, monkeypatch):
    from studio.stages import voice
    monkeypatch.setattr(voice, "pick_engine", lambda wanted: "espeak")
    s.tick(2)
    s.creator.all(status="completed", current_step="done")
    s.tick(2)
    assert s.row("hard-light")["status"] == "holding" and "Kokoro" in s.row("hard-light")["note"] and not s.renders


# --- restarts ----------------------------------------------------------------------------

def test_survives_a_restart_at_every_stage(s, monkeypatch):
    s.tick()
    run = s.row("hard-light")["run_id"]
    s.p.update(s.row("hard-light")["id"], run_id=None)      # stopped between asking Creator OS and writing it down
    s.tick()
    assert s.row("hard-light")["run_id"] == run               # the same run, not a second one
    s.creator.all(status="completed", current_step="done")
    s.tick(2)
    # the app closes mid-render: the dashboard marks the job on its next start (see web/app.py lifespan)
    s.db.execute("UPDATE jobs SET status='failed', error='Stopped when the app closed' WHERE status='running'")
    s.tick()
    it = s.row("hard-light")
    assert (it["status"], it["attempts"]) == ("running", 0) and s.renders.count(it["project_id"]) == 2
    s.finish_renders()
    s.tick()
    assert s.row("hard-light")["stage"] == "upload" or s.row("hard-light")["status"] == "uploaded"


def test_an_upload_cut_off_by_a_restart_is_not_sent_twice(s):
    from studio.youtube import upload
    s.p.pause_channel("the-unseen-years", True)
    s.p.pause_channel("fortune-and-folly", True)
    s.to_upload_stage()
    pid = s.row("hard-light")["project_id"]
    for fmt, tail in (("main", ""), ("short", "-short")):    # both had reached YouTube, but the app never heard back
        s.db.execute("INSERT INTO uploads (project_id, channel, format, file_sha256, title, status, attempts, started_at) "
                     "VALUES (?,?,?,?,?,'uploading',1,?)", pid, "hard-light", fmt,
                     upload.sha256(s.config.OUTPUT_DIR / pid / f"{pid}{tail}.mp4"), f"T {pid}{tail}", s.db.now())
    s.yt["hard-light"] = FakeYouTube(IDENTITY["hard-light"], uploads_playlist=[(f"T {pid}", "yt-a"), (f"T {pid}-short", "yt-b")])
    s.tick(2)
    assert s.row("hard-light")["status"] == "uploaded" and s.bodies("hard-light") == []
    assert {u["youtube_video_id"] for u in upload.uploads()} == {"yt-a", "yt-b"}


def test_a_lost_connection_after_the_last_byte_is_not_uploaded_again(s):
    s.p.pause_channel("the-unseen-years", True)
    s.p.pause_channel("fortune-and-folly", True)
    s.to_upload_stage()
    pid = s.row("hard-light")["project_id"]
    yt = s.yt["hard-light"] = FakeYouTube(IDENTITY["hard-light"], script=[http_error(400, "badRequest")])
    s.tick(2)
    assert s.row("hard-light")["status"] == "retrying"
    yt.uploads_playlist = [(f"T {pid}", "yt-a")]
    s.tick(later=timedelta(minutes=3))
    assert s.row("hard-light")["status"] == "uploaded"
    assert [b["snippet"]["title"] for b in s.bodies("hard-light")] == [f"T {pid}", f"T {pid}-short"]  # the first try, then only the Short


# --- uploads: private, the right channel, fair shares of the quota ----------------------------

def test_every_upload_is_private_unscheduled_and_on_its_own_channel(s):
    s.to_upload_stage()
    s.tick(4)
    for slug in SLUGS:
        bodies = s.bodies(slug)
        assert len(bodies) == 2, slug
        for body in bodies:
            assert body["status"]["privacyStatus"] == "private" and "publishAt" not in body["status"]
        pid = s.row(slug)["project_id"]
        assert all(pid in b["snippet"]["title"] for b in bodies)
    assert {u["privacy"] for u in s.db.rows("SELECT privacy FROM uploads")} == {"private"}


def test_no_setting_can_make_the_queue_publish(s):
    for k, v in (("publish_enabled", True), ("auto_upload_private", True), ("privacy", "public"), ("publish_at", "2027-01-01T00:00:00Z")):
        s.db.set_setting(k, v)
    s.to_upload_stage()
    s.tick(4)
    assert all(b["status"]["privacyStatus"] == "private" and "publishAt" not in b["status"] for slug in SLUGS for b in s.bodies(slug))


def test_a_token_for_another_channel_stops_that_story_for_good(s):
    s.yt["hard-light"] = FakeYouTube(IDENTITY["the-unseen-years"])
    s.to_upload_stage()
    s.tick(4)
    it = s.row("hard-light")
    assert it["status"] == "failed" and it["attempts"] == 1 and s.bodies("hard-light") == []
    assert s.row("the-unseen-years")["status"] == "uploaded"


def test_never_uploads_to_fatal_flaws(s, monkeypatch):
    s.yt["hard-light"] = FakeYouTube(FATAL)
    s.to_upload_stage()
    s.tick(4)
    assert s.row("hard-light")["status"] == "failed" and s.yt["hard-light"].inserts == []
    # a profile for it gets no queue at all
    chans = s.config.load_channels()
    chans["hard-light"].handle = "@FatalFlawsDocs"
    monkeypatch.setattr(s.config, "load_channels", lambda: chans)
    with pytest.raises(ValueError, match="never touch"):
        s.p.add_topic("hard-light", "Anything")
    assert "hard-light" not in [c["slug"] for c in s.p.summary(s.now)["channels"]]


def test_when_the_quota_runs_out_the_rest_wait_for_the_reset(s):
    s.to_upload_stage()
    s.db.set_setting("quota_uploads_per_day", 4)            # room for two stories (a video and a Short each)
    s.tick(4)
    states = sorted(s.row(x)["status"] for x in SLUGS)
    assert states == ["holding", "uploaded", "uploaded"]
    held = next(s.row(x) for x in SLUGS if s.row(x)["status"] == "holding")
    assert held["attempts"] == 0 and held["next_try_at"] == "2027-01-13T08:05:00+00:00"   # just after midnight Pacific
    s.tick(3, later=timedelta(hours=1))
    assert s.p.item(held["id"])["status"] == "holding"
    s.now = datetime(2027, 1, 13, 8, 10, tzinfo=timezone.utc)
    s.tick()
    assert s.p.item(held["id"])["status"] == "uploaded"


def test_youtube_saying_the_quota_is_gone_is_a_hold_too(s):
    s.yt["hard-light"] = FakeYouTube(IDENTITY["hard-light"], script=[http_error(403, "quotaExceeded")])
    s.to_upload_stage()
    s.tick(4)
    assert (s.row("hard-light")["status"], s.row("hard-light")["attempts"]) == ("holding", 0)


def test_channels_take_turns_uploading(s):
    for slug in SLUGS:
        s.p.pause_channel(slug, False)
    for n, slug in enumerate(("hard-light", "hard-light", "the-unseen-years")):
        i = s.p.add_topic(slug, f"Topic {n}")
        s.p.update(i, stage="upload", status="running", project_id=f"p{n}")
    assert s.p.next_upload(s.now)["project_id"] == "p0"
    s.db.execute("INSERT INTO uploads (project_id, channel, format, file_sha256, status, started_at) VALUES ('p0','hard-light','main','x','uploaded',?)",
                 s.db.now())
    s.p.update(s.p.items("project_id='p0'")[0]["id"], status="uploaded")
    assert s.p.next_upload(s.now)["project_id"] == "p2"       # The Unseen Years, though Hard Light's second was there first


def test_waits_for_a_channel_to_be_connected(s):
    s.tokens.discard("hard-light")
    s.to_upload_stage()
    s.tick(4)
    it = s.row("hard-light")
    assert (it["status"], it["attempts"]) == ("holding", 0) and "studio connect hard-light" in it["note"]
    s.tokens.add("hard-light")
    s.tick(later=timedelta(minutes=1))
    assert s.row("hard-light")["status"] == "uploaded"


def test_a_video_you_rejected_is_not_uploaded(s):
    s.to_upload_stage()
    s.db.set_project(s.row("hard-light")["project_id"], status="rejected")
    s.tick(4)
    assert s.row("hard-light")["status"] == "failed" and s.bodies("hard-light") == []


# --- the numbers, and removing ------------------------------------------------------------------

def test_summary_counts_per_channel_and_in_total(s):
    s.to_upload_stage()
    s.tick(2)
    s.p.update(s.row("hard-light")["id"], status="failed")
    v = s.p.summary(s.now)
    assert v["total"]["failed"] == 1
    for k in ("in_progress", "waiting", "review", "failed"):
        assert v["total"][k] == sum(c[k] for c in v["channels"])
    assert v["videos"][0]["status"] == "failed" and len(v["videos"]) == 3
    assert v["stages"][0] == "Research" and v["stages"][-1] == "Upload" and len(v["stages"]) == 9


def test_removing_a_story_cancels_its_run_and_it_stays_away(s):
    s.tick()
    it = s.row("hard-light")
    s.p.remove(it["id"])
    assert s.creator.runs[it["run_id"]]["status"] == "cancelled"
    s.tick(2)
    assert s.p.item(it["id"])["status"] == "removed"


def test_every_channels_own_closing_line_and_chapters_are_used(tmp_path):
    import yaml

    from studio import config, production
    for slug, ch in config.load_channels().items():
        path = tmp_path / f"{slug}.yaml"
        path.write_text(yaml.safe_dump({"scenes": [{"kind": "chapter", "label": "Part 1", "title": "A"}, {"kind": "end", "narration": "Generic."},
                                                   {"kind": "end", "short_only": True, "narration": "See the full story."}]}), encoding="utf-8")
        production.channel_wording(path, ch)
        chapter, end, short = yaml.safe_load(path.read_text(encoding="utf-8"))["scenes"]
        assert end["narration"] == ch.wording["sign_off"] and "1" in chapter["label"] and short["narration"] == "See the full story."


def test_a_story_that_could_not_be_worded_is_not_left_half_done(tmp_path, monkeypatch):
    from studio import config, creator_os, pipeline, production
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(pipeline, "sync_projects", lambda: None)

    def export(run, channel, sid):
        path = tmp_path / sid / "story.yaml"
        path.parent.mkdir(exist_ok=True)
        path.write_text("not: a story", encoding="utf-8")
        return path
    monkeypatch.setattr(creator_os, "import_story", export)
    with pytest.raises(KeyError):
        production._import({"id": 1, "title": "T", "run_id": "r", "channel": "hard-light"}, config.load_channel("hard-light"))
    assert not (tmp_path / "t-1" / "story.yaml").exists()


def test_imported_stories_get_the_channels_wording(tmp_path):
    import yaml

    from studio import config, production
    path = tmp_path / "story.yaml"
    path.write_text("# Exported\n" + yaml.safe_dump({"scenes": [{"kind": "chapter", "label": "Part 1", "title": "A"}, {"kind": "text"},
                    {"kind": "chapter", "label": "Part 2", "title": "B"}, {"kind": "end", "narration": "Generic."}]}), encoding="utf-8")
    production.channel_wording(path, config.load_channel("fortune-and-folly"))
    text = path.read_text(encoding="utf-8")
    scenes = yaml.safe_load(text)["scenes"]
    assert text.startswith("# Exported") and [scenes[0]["label"], scenes[2]["label"]] == ["Entry 1", "Entry 2"]
    assert "account is closed" in scenes[-1]["narration"]


# --- uploading by hand ---------------------------------------------------------------------------

@pytest.fixture()
def by_hand(s):
    s.db.set_setting("upload_by_hand", True)
    return s


def test_by_hand_a_finished_video_waits_for_you_and_nothing_is_uploaded(by_hand):
    s = by_hand
    s.tokens.discard("hard-light")          # not connected: it would have been on hold before
    s.to_upload_stage()
    s.tick(4)
    assert {r["status"] for r in s.p.items("status != 'waiting'")} == {"ready"}
    assert all(s.bodies(x) == [] for x in SLUGS)
    assert s.row("hard-light")["note"] is None
    assert s.p.summary(s.now)["channels"][0]["to_upload"] == 1


def test_by_hand_a_video_waiting_for_you_doesnt_hold_up_the_next_one(by_hand):
    s = by_hand
    s.to_upload_stage()
    s.tick(4)
    ch = s.config.load_channel("hard-light")
    assert s.p.channel_state(ch, s.now)["reason"] == "On schedule"       # not "One video at a time"
    s.tick(later=timedelta(days=7 / ch.per_week))
    assert [r["status"] for r in s.p.items("channel='hard-light' AND status != 'waiting'")] == ["ready", "running"]


def test_ticking_a_video_as_uploaded_keeps_its_link_and_can_be_taken_back(by_hand):
    from studio import manual

    s = by_hand
    s.to_upload_stage()
    s.tick(4)
    it = s.row("hard-light")
    work = s.config.OUTPUT_DIR / it["project_id"] / "work"
    work.mkdir(parents=True)
    (work / "clip.mp4").write_bytes(b"x")
    manual.mark(f"q{it['id']}", "", "", "https://youtu.be/abcDEF12345?si=x", "youtube.com/shorts/ABCdef_-123", "unlisted")
    done = s.p.item(it["id"])
    assert done["status"] == "reviewed" and done["uploaded_at"] and not work.exists()
    tick = s.db.row("SELECT * FROM hand_uploads")
    assert (tick["key"], tick["channel"], tick["video_id"], tick["short_id"], tick["privacy"]) == \
        (f"q{it['id']}", "hard-light", "abcDEF12345", "ABCdef_-123", "unlisted")
    manual.mark(f"q{it['id']}", "", "", "", "", "public")      # ticking again keeps the links
    assert s.db.row("SELECT video_id FROM hand_uploads")["video_id"] == "abcDEF12345"
    manual.unmark(f"q{it['id']}")
    assert s.p.item(it["id"])["status"] == "ready" and not s.db.rows("SELECT * FROM hand_uploads")


def test_only_a_finished_video_can_be_ticked(by_hand):
    from studio import manual

    s = by_hand
    s.tick()
    it = s.row("hard-light")
    with pytest.raises(ValueError):
        manual.mark(f"q{it['id']}", "", "", "", "", "public")
    assert s.p.item(it["id"])["status"] == "running" and not s.db.rows("SELECT * FROM hand_uploads")


def test_turning_uploading_by_hand_off_hands_waiting_videos_back_to_the_queue(by_hand):
    s = by_hand
    s.to_upload_stage()
    s.tick(4)
    s.db.set_setting("upload_by_hand", False)
    s.tick(6)
    assert {r["status"] for r in s.p.items("status != 'waiting'")} == {"uploaded"}


def test_by_hand_videos_on_the_to_upload_list_count_towards_the_channels_limit(by_hand):
    s = by_hand
    ch = s.config.load_channel("hard-light")
    for n in range(ch.max_waiting_review):
        i = s.p.add_topic("hard-light", f"Finished {n}")
        s.p.update(i, stage="upload", status="ready")
    s.tick()
    assert not s.row("hard-light", "running") and "to be uploaded" in s.p.channel_state(ch, s.now)["reason"]
    from studio import manual
    manual.mark(f"q{s.row('hard-light', 'ready')['id']}", "", "", "https://youtu.be/abcDEF12345", "", "public")
    s.tick()
    assert s.row("hard-light", "running")
