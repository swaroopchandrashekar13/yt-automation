"""SQLite records for projects, render jobs, reviews and costs."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

_LOCK = threading.Lock()
_READY: set[str] = set()   # database files whose tables exist

SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_jobs (
    id TEXT PRIMARY KEY, record TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_claims (
    job_id TEXT NOT NULL, package TEXT NOT NULL, digest TEXT NOT NULL, claimed_at TEXT NOT NULL,
    PRIMARY KEY (job_id, package)
);

CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  channel TEXT NOT NULL,
  title TEXT NOT NULL,
  story_path TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'idea',
  video_path TEXT,
  thumb_path TEXT,
  duration REAL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  status TEXT NOT NULL,           -- queued | running | done | failed
  stage TEXT,
  progress REAL DEFAULT 0,
  log TEXT DEFAULT '',
  error TEXT,
  started_at TEXT,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  decision TEXT NOT NULL,         -- approve | revise | reject
  note TEXT,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS costs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT,
  item TEXT NOT NULL,
  usd REAL NOT NULL,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS uploads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  channel TEXT NOT NULL,
  format TEXT NOT NULL,           -- main | short
  file_sha256 TEXT NOT NULL,
  title TEXT,
  status TEXT NOT NULL,           -- uploading | uploaded | failed
  youtube_video_id TEXT,
  youtube_channel_id TEXT,
  privacy TEXT NOT NULL DEFAULT 'private',
  thumbnail TEXT,                 -- set | failed: ... | skipped
  captions TEXT,                  -- uploaded | failed: ... | skipped
  attempts INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE TABLE IF NOT EXISTS quota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  day TEXT NOT NULL,              -- the Pacific-time day Google counts quota in
  method TEXT NOT NULL,
  units INTEGER NOT NULL,
  project_id TEXT,
  at TEXT NOT NULL
);
-- The production queue (studio/production.py). One row per video, from its topic to its upload.
CREATE TABLE IF NOT EXISTS queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  channel TEXT NOT NULL,
  topic_key TEXT NOT NULL,        -- a topic is made once per channel
  title TEXT NOT NULL,
  angle TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL,           -- pool (from the channel profile) | added (typed in) | story (an existing project)
  position REAL NOT NULL,
  stage TEXT NOT NULL,            -- where it is, or where it carries on from
  status TEXT NOT NULL DEFAULT 'waiting',  -- waiting | running | retrying | holding | failed | ready | uploaded | reviewed | removed
                                  -- ready: finished, waiting for the owner to upload it by hand
  attempts INTEGER NOT NULL DEFAULT 0,
  next_try_at TEXT,
  note TEXT,
  error TEXT,
  run_id TEXT,                    -- Creator OS run
  project_id TEXT,                -- studio project
  job_id INTEGER,                 -- render job
  created_at TEXT NOT NULL,
  started_at TEXT,
  uploaded_at TEXT,
  updated_at TEXT NOT NULL,
  UNIQUE (channel, topic_key)
);
-- Videos the owner uploaded by hand and ticked on the front page (studio/manual.py). key is the front page's key for
-- the video: q<queue id>, p<project id> or ff-<Creator OS run id>. Fatal Flaws ticks live here only.
CREATE TABLE IF NOT EXISTS hand_uploads (
  key TEXT PRIMARY KEY,
  channel TEXT NOT NULL,
  title TEXT NOT NULL,
  queue_id INTEGER,
  project_id TEXT,
  run_id TEXT,
  video_id TEXT,                  -- from the link pasted in, if any
  short_id TEXT,
  privacy TEXT NOT NULL DEFAULT 'public',
  marked_at TEXT NOT NULL
);
-- What is on each channel's YouTube page (studio/published.py): read from the channel's own uploads list when the
-- channel is connected, otherwise from its public feed (public videos only, the latest 15).
CREATE TABLE IF NOT EXISTS youtube_videos (
  video_id TEXT PRIMARY KEY,
  channel TEXT NOT NULL,
  title TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'video',  -- video | short
  privacy TEXT NOT NULL DEFAULT 'public',
  published_at TEXT,
  source TEXT NOT NULL,           -- api | feed
  seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS youtube_sync (
  channel TEXT PRIMARY KEY,
  channel_id TEXT,
  source TEXT,
  fetched_at TEXT,
  count INTEGER NOT NULL DEFAULT 0,
  error TEXT
);
CREATE TABLE IF NOT EXISTS queue_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id INTEGER,
  at TEXT NOT NULL,
  text TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        con = sqlite3.connect(config.DB_PATH)
        con.row_factory = sqlite3.Row
        try:
            if str(config.DB_PATH) not in _READY or not config.DB_PATH.exists():
                con.executescript(SCHEMA)
                _READY.add(str(config.DB_PATH))
            yield con
            con.commit()
        finally:
            con.close()


def rows(sql: str, *args) -> list[dict]:
    with connect() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def row(sql: str, *args) -> dict | None:
    found = rows(sql, *args)
    return found[0] if found else None


def execute(sql: str, *args) -> int:
    with connect() as con:
        return con.execute(sql, args).lastrowid


# --- settings ---------------------------------------------------------------

def get_settings() -> dict:
    values = dict(config.DEFAULT_SETTINGS)
    for r in rows("SELECT key, value FROM settings"):
        values[r["key"]] = json.loads(r["value"])
    return values


def set_setting(key: str, value) -> None:
    execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", key, json.dumps(value))


# --- projects ---------------------------------------------------------------

def upsert_project(pid: str, channel: str, title: str, story_path: str) -> None:
    if row("SELECT id FROM projects WHERE id = ?", pid):
        execute("UPDATE projects SET channel=?, title=?, story_path=?, updated_at=? WHERE id=?",
                channel, title, story_path, now(), pid)
    else:
        execute("INSERT INTO projects (id, channel, title, story_path, updated_at) VALUES (?,?,?,?,?)",
                pid, channel, title, story_path, now())


def set_project(pid: str, **fields) -> None:
    fields["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE projects SET {cols} WHERE id=?", *fields.values(), pid)


def latest_job(pid: str) -> dict | None:
    return row("SELECT * FROM jobs WHERE project_id=? ORDER BY id DESC LIMIT 1", pid)


def add_review(pid: str, decision: str, note: str = "") -> None:
    execute("INSERT INTO reviews (project_id, decision, note, at) VALUES (?,?,?,?)", pid, decision, note, now())


def add_cost(pid: str | None, item: str, usd: float) -> None:
    execute("INSERT INTO costs (project_id, item, usd, at) VALUES (?,?,?,?)", pid, item, usd, now())


def month_spend() -> float:
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    r = row("SELECT COALESCE(SUM(usd),0) AS total FROM costs WHERE substr(at,1,7)=?", month)
    return float(r["total"]) if r else 0.0
