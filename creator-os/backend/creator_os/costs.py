"""Cost ledger and budget guard.

Every provider call records a CostEntry. Paid calls are refused unless
`allow_paid_calls` is true AND the daily/monthly budget has room. When a budget
is exhausted the guard raises BudgetExceeded, which the orchestrator turns into
an automatic pause of the run."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from .config import get_settings
from .db import CostEntry, session


class BudgetExceeded(RuntimeError):
    pass


class PaidCallsDisabled(RuntimeError):
    pass


def _spent_since(since: datetime) -> float:
    with session() as s:
        total = s.execute(select(func.coalesce(func.sum(CostEntry.usd), 0.0)).where(CostEntry.created_at >= since)).scalar()
    return float(total or 0.0)


def spent_today() -> float:
    now = datetime.now(timezone.utc)
    return _spent_since(now.replace(hour=0, minute=0, second=0, microsecond=0))


def spent_this_month() -> float:
    now = datetime.now(timezone.utc)
    return _spent_since(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0))


def check_paid_call(estimated_usd: float) -> None:
    """Call before any request that may cost money."""
    if estimated_usd <= 0:
        return
    st = get_settings()
    if not st.allow_paid_calls:
        raise PaidCallsDisabled("Paid provider calls are disabled (CREATOR_OS_ALLOW_PAID_CALLS=false).")
    if st.daily_budget_usd <= 0 or spent_today() + estimated_usd > st.daily_budget_usd:
        raise BudgetExceeded(f"Daily budget ${st.daily_budget_usd:.2f} would be exceeded.")
    if st.monthly_budget_usd <= 0 or spent_this_month() + estimated_usd > st.monthly_budget_usd:
        raise BudgetExceeded(f"Monthly budget ${st.monthly_budget_usd:.2f} would be exceeded.")


def record(provider: str, model: str = "", units: dict | None = None, usd: float = 0.0, run_id: str | None = None, video_id: str | None = None) -> None:
    with session() as s:
        s.add(CostEntry(provider=provider, model=model, units=units or {}, usd=round(usd, 6), run_id=run_id, video_id=video_id))


def token_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    price = get_settings().price_table.get(model)
    if not price:
        return 0.0
    return tokens_in / 1e6 * price[0] + tokens_out / 1e6 * price[1]


def run_cost(run_id: str) -> float:
    with session() as s:
        return float(s.execute(select(func.coalesce(func.sum(CostEntry.usd), 0.0)).where(CostEntry.run_id == run_id)).scalar() or 0.0)


def summary(days: int = 30) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    with session() as s:
        rows = s.execute(
            select(CostEntry.provider, func.count(), func.coalesce(func.sum(CostEntry.usd), 0.0))
            .where(CostEntry.created_at >= since)
            .group_by(CostEntry.provider)
        ).all()
    st = get_settings()
    return {
        "by_provider": [{"provider": p, "calls": c, "usd": round(float(u), 4)} for p, c, u in rows],
        "today_usd": round(spent_today(), 4),
        "month_usd": round(spent_this_month(), 4),
        "daily_budget_usd": st.daily_budget_usd,
        "monthly_budget_usd": st.monthly_budget_usd,
        "paid_calls_enabled": st.allow_paid_calls,
    }


def estimate_video_cost(script_words: int, n_shorts: int = 2) -> dict:
    """Pre-production estimate. Free providers are $0; LLM cost depends on the
    configured chain. Token counts are rough (1 word ~ 1.4 tokens) and labelled
    as an estimate."""
    st = get_settings()
    first_llm = st.llm_chain.split(",")[0].strip()
    model = st.gemini_model_smart if first_llm == "gemini" else ""
    tokens_out = int(script_words * 1.4 * (1 + 0.3 * n_shorts)) + 4000  # script + shorts + metadata
    tokens_in = tokens_out * 3  # prompts carry research context
    subscription = first_llm in ("claude_code", "codex", "assistant") and st.subscription_only  # counts against your plan, not billed
    llm = 0.0 if (first_llm == "gemini" and st.gemini_free_tier) or first_llm == "offline" or subscription else token_cost(model, tokens_in, tokens_out)
    return {
        "llm_usd": round(llm, 4),
        "tts_usd": 0.0,  # Kokoro / espeak run locally
        "images_usd": 0.0,  # motion-graphics renderer runs locally
        "music_usd": 0.0,  # procedural score generated locally
        "total_usd": round(llm, 4),
        "assumptions": [
            "Token counts are estimated from script length, not measured.",
            "Gemini free tier is assumed only if CREATOR_OS_GEMINI_FREE_TIER=true; free tiers can change or end.",
            "Compute (CPU rendering) and storage costs of your host are not included.",
        ],
    }


# --------------------------------------------------------------------------- GPU (AI video)
def gpu_spent_this_month() -> float:
    now = datetime.now(timezone.utc)
    since = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    with session() as s:
        total = s.execute(select(func.coalesce(func.sum(CostEntry.usd), 0.0))
                          .where(CostEntry.created_at >= since, CostEntry.provider.like("gpu:%"))).scalar()
    return float(total or 0.0)


def estimate_ai_video_cost(n_clips: int, profile: str | None = None) -> dict:
    """Rough GPU estimate for an AI-video run: clips x the profile's GPU seconds per clip
    x CREATOR_OS_VIDEO_GEN_USD_PER_HOUR. Labelled as an estimate; the real figure comes
    from the provider's reported GPU time and is recorded per clip."""
    from .providers.video_gen import get_profile, profile_usd_per_hour, provider_name

    st = get_settings()
    name, prof = get_profile(profile)
    rate = profile_usd_per_hour(prof)
    gpu_s = n_clips * float(prof["est_gpu_s_per_clip"])
    pname = provider_name(name)
    free = pname == "mock" or (pname == "none" and st.video_gen_provider == "")
    rented = prof.get("machine") == "pod"
    boot_s = 0.0 if free or not rented else float(prof.get("boot_estimate_s") or 900)  # a rented machine bills while it boots
    usd = 0.0 if free else (gpu_s + boot_s) * rate / 3600.0
    workers = 1 if rented else max(1, st.video_gen_max_parallel_jobs)  # one rented machine makes one clip at a time
    return {
        "profile": name, "clips": n_clips, "gpu_hours": round((gpu_s + boot_s) / 3600, 2), "gpu_usd": round(usd, 2),
        "capped_at_usd": st.video_gen_max_usd_per_video, "wall_clock_minutes": round((gpu_s / workers + boot_s) / 60),
        "assumptions": [
            (f"{prof['est_gpu_s_per_clip']} GPU seconds per clip was measured by gpu-setup's test clip." if prof.get("measured")
             else f"{prof['est_gpu_s_per_clip']} GPU seconds per clip is a planning figure from model cards, not a measurement."),
            f"GPU price ${rate}/hour for this profile; check your provider's current price.",
            (f"About {round(boot_s / 60)} minutes for the rented machine to start and download the model, billed; it is deleted "
             "when the clips are done." if boot_s else
             "Cold starts, model downloads and idle time aren't in this estimate; the spending caps count them as they happen."),
            f"Spending stops at ${st.video_gen_max_usd_per_video:.2f} per video; scenes after that use motion graphics.",
        ],
    }
