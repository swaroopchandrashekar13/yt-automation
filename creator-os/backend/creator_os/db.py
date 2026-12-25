"""Persistent storage for structured data (SQLAlchemy). SQLite by default,
PostgreSQL by setting CREATOR_OS_DATABASE_URL."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class Base(DeclarativeBase):
    pass


class Channel(Base):
    __tablename__ = "channels"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("ch"))
    name: Mapped[str] = mapped_column(String)
    niche: Mapped[str] = mapped_column(String, default="")
    youtube_channel_id: Mapped[str | None] = mapped_column(String, nullable=True)
    brand: Mapped[dict] = mapped_column(JSON, default=dict)  # colours, voice, tagline
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Niche(Base):
    __tablename__ = "niches"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("ni"))
    name: Mapped[str] = mapped_column(String, unique=True)
    category: Mapped[str] = mapped_column(String)
    scores: Mapped[dict] = mapped_column(JSON, default=dict)
    total_score: Mapped[float] = mapped_column(Float, default=0.0)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    assumptions: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Competitor(Base):
    __tablename__ = "competitors"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("co"))
    niche: Mapped[str] = mapped_column(String)
    channel_name: Mapped[str] = mapped_column(String)
    channel_url: Mapped[str] = mapped_column(String)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    recent_uploads: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Run(Base):
    """One execution of the production workflow (a LangGraph thread)."""

    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("run"))
    kind: Mapped[str] = mapped_column(String, default="milestone_pipeline")
    status: Mapped[str] = mapped_column(String, default="queued")
    # queued | running | paused | awaiting_approval | completed | failed | cancelled
    current_step: Mapped[str] = mapped_column(String, default="")
    control: Mapped[str] = mapped_column(String, default="")  # "" | pause | cancel
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Topic(Base):
    __tablename__ = "topics"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("tp"))
    slug: Mapped[str] = mapped_column(String, unique=True)  # duplicate prevention
    title: Mapped[str] = mapped_column(String)
    angle: Mapped[str] = mapped_column(Text, default="")
    format: Mapped[str] = mapped_column(String, default="explainer")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    score_breakdown: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String, default="candidate")  # candidate|selected|produced
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ResearchSource(Base):
    __tablename__ = "research_sources"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("src"))
    topic_id: Mapped[str] = mapped_column(ForeignKey("topics.id"))
    title: Mapped[str] = mapped_column(String)
    url: Mapped[str] = mapped_column(String)
    publisher: Mapped[str] = mapped_column(String, default="")
    reliability: Mapped[str] = mapped_column(String, default="unknown")


class Script(Base):
    __tablename__ = "scripts"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("sc"))
    topic_id: Mapped[str] = mapped_column(ForeignKey("topics.id"))
    run_id: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String, default="long")  # long | short
    content: Mapped[dict] = mapped_column(JSON)  # structured script
    content_hash: Mapped[str] = mapped_column(String)  # duplicate-script prevention
    fact_check: Mapped[dict] = mapped_column(JSON, default=dict)
    quality: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("content_hash", name="uq_script_hash"),)


class Asset(Base):
    """Any generated or licensed media asset, with its licence record."""

    __tablename__ = "assets"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("as"))
    run_id: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # image|audio|music|video|thumbnail|subtitle
    path: Mapped[str] = mapped_column(String)
    provider: Mapped[str] = mapped_column(String)
    license: Mapped[dict] = mapped_column(JSON, default=dict)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Video(Base):
    __tablename__ = "videos"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("vid"))
    run_id: Mapped[str] = mapped_column(String)
    topic_id: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String, default="long")  # long | short
    parent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    path: Mapped[str] = mapped_column(String)
    thumbnail_path: Mapped[str | None] = mapped_column(String, nullable=True)
    captions_path: Mapped[str | None] = mapped_column(String, nullable=True)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    metadata_: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    qa: Mapped[dict] = mapped_column(JSON, default=dict)
    compliance: Mapped[dict] = mapped_column(JSON, default=dict)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String, default="produced")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Publication(Base):
    """Upload record. idempotency_key guarantees one upload per video."""

    __tablename__ = "publications"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("pub"))
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id"))
    idempotency_key: Mapped[str] = mapped_column(String, unique=True)
    youtube_video_id: Mapped[str | None] = mapped_column(String, nullable=True)
    privacy: Mapped[str] = mapped_column(String, default="private")
    publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String, default="pending")
    # pending | uploading | uploaded | failed
    resumable_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentRun(Base):
    """Execution log for every agent invocation (tracing + monitoring)."""

    __tablename__ = "agent_runs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("ar"))
    run_id: Mapped[str] = mapped_column(String, index=True)
    agent: Mapped[str] = mapped_column(String, index=True)
    status: Mapped[str] = mapped_column(String)  # running|succeeded|failed
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    input: Mapped[dict] = mapped_column(JSON, default=dict)
    output: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_calls: Mapped[list] = mapped_column(JSON, default=list)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)


class CostEntry(Base):
    __tablename__ = "cost_entries"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("cost"))
    run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    video_id: Mapped[str | None] = mapped_column(String, nullable=True)
    provider: Mapped[str] = mapped_column(String)
    model: Mapped[str] = mapped_column(String, default="")
    units: Mapped[dict] = mapped_column(JSON, default=dict)
    usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ComplianceReport(Base):
    __tablename__ = "compliance_reports"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("cr"))
    run_id: Mapped[str] = mapped_column(String)
    video_id: Mapped[str] = mapped_column(String)
    passed: Mapped[bool] = mapped_column(Boolean)
    checks: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AnalyticsSnapshot(Base):
    __tablename__ = "analytics"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("an"))
    youtube_video_id: Mapped[str] = mapped_column(String, index=True)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SecretRecord(Base):
    """Encrypted secrets entered through the dashboard (API keys, OAuth tokens)."""

    __tablename__ = "secrets"
    name: Mapped[str] = mapped_column(String, primary_key=True)
    ciphertext: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LlmTask(Base):
    """A language-model request handed to a chat assistant (Claude Desktop, Claude Code,
    Codex) through the MCP server, so it runs on the owner's own Claude/ChatGPT plan."""

    __tablename__ = "llm_tasks"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: new_id("llm"))
    run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    agent: Mapped[str] = mapped_column(String, default="")
    prompt: Mapped[str] = mapped_column(Text)
    system: Mapped[str] = mapped_column(Text, default="")
    json_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    grounded: Mapped[bool] = mapped_column(Boolean, default=False)
    complexity: Mapped[str] = mapped_column(String, default="fast")
    status: Mapped[str] = mapped_column(String, default="pending", index=True)  # pending|answered|declined|expired|cancelled
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_by: Mapped[str] = mapped_column(String, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)


_engine = None
_Session = None


def init_db(url: str | None = None):
    global _engine, _Session
    url = url or get_settings().db_url
    _engine = create_engine(url, future=True, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    Base.metadata.create_all(_engine)
    _Session = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


@contextmanager
def session() -> Iterator:
    if _Session is None:
        init_db()
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
