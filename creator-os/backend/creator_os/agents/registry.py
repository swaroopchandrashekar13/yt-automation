"""Registry of all 22 agents in the spec, with honest implementation status.

status:
  active   - implemented, used by the milestone pipeline, covered by tests
  partial  - implemented against official APIs but not yet exercised live
  planned  - interface reserved; implementation is a later phase"""
from __future__ import annotations

from .opening import OpeningAgent
from .content import ContentQualityAgent, FactCheckingAgent, ResearchAgent, ScriptwritingAgent, StoryboardAgent, TopicDiscoveryAgent
from .distribution import AnalyticsAgent, ComplianceAgent, GrowthOptimizationAgent, SEOAgent, VideoQAAgent, YouTubePublishingAgent
from .production import (ImageGenerationAgent, ShortsGenerationAgent, ThumbnailGenerationAgent, VideoEditingAgent,
                         VideoGenerationAgent, VoiceGenerationAgent)

ACTIVE = [TopicDiscoveryAgent, ResearchAgent, FactCheckingAgent, ScriptwritingAgent, StoryboardAgent, ContentQualityAgent,
          ImageGenerationAgent, OpeningAgent, VideoGenerationAgent, VoiceGenerationAgent, VideoEditingAgent, ShortsGenerationAgent,
          ThumbnailGenerationAgent, SEOAgent, VideoQAAgent, ComplianceAgent]
PARTIAL = [YouTubePublishingAgent, AnalyticsAgent, GrowthOptimizationAgent]
PLANNED = [
    ("ceo_orchestrator", "Coordinate the full workflow (implemented as the LangGraph state machine in orchestrator/graph.py)", "active"),
    ("niche_discovery", "Score 30+ niches on demand, competition, monetisation and cost with evidence", "planned"),
    ("market_research", "Gather search-interest and audience-demand evidence for niches", "planned"),
    ("competitor_intelligence", "Collect public channel/video statistics via the YouTube Data API", "planned"),
    ("content_strategy", "Turn niche + competitor evidence into positioning, pillars and a publishing plan", "planned"),
]

HELPERS = {"video_qa": "content_quality", "opening": "video_generation"}  # technical QA of rendered files is part of the spec's Content Quality agent

AGENTS = (
    [{**a.describe(), "status": "active", **({"part_of": HELPERS[a.name]} if a.name in HELPERS else {})} for a in ACTIVE]
    + [{**a.describe(), "status": "partial"} for a in PARTIAL]
    + [{"name": n, "responsibility": r, "status": st} for n, r, st in PLANNED]
)
