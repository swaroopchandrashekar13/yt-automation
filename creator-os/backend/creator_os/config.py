"""Central configuration. Every value can be set through environment variables
(prefix CREATOR_OS_) or a .env file. Secrets are never hard-coded and never sent
to the frontend."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CREATOR_OS_", env_file=".env", extra="ignore")

    # --- storage -----------------------------------------------------------
    data_dir: Path = Path("./data")
    # The studio (yt-automation) checkout that renders and uploads exported stories.
    # Default: the root of the production checkout.
    studio_dir: Path = Path(__file__).resolve().parents[3]
    database_url: str = ""  # default: sqlite file inside data_dir
    storage_backend: str = "local"  # local | s3
    s3_bucket: str = ""
    s3_prefix: str = "creator-os/"

    # --- security ----------------------------------------------------------
    owner_token: SecretStr = SecretStr("")  # bearer token for the dashboard/API
    encryption_key: SecretStr = SecretStr("")  # Fernet key for tokens/secrets at rest

    # --- LLM providers (ordered fallback chain) ----------------------------
    # claude_code / codex run the official CLIs signed in with YOUR Claude or ChatGPT plan;
    # assistant hands the call to a chat (Claude Desktop, Claude Code, Codex) connected over MCP.
    # Providers that aren't installed or connected are skipped, so the order is safe to keep.
    llm_chain: str = "claude_code,codex,assistant,gemini,openrouter,bedrock,offline"
    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_voice_id: str = ""
    elevenlabs_model: str = "eleven_multilingual_v2"
    elevenlabs_usd_per_1000_chars: float = 0.0
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model_fast: str = "gemini-2.5-flash"
    gemini_model_smart: str = "gemini-2.5-pro"
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct:free"
    bedrock_region: str = ""
    bedrock_model: str = ""

    # --- subscription LLMs: official CLIs signed in with your own account ------
    claude_code_command: str = "claude"  # Claude Code CLI; sign in once with `claude` -> /login (Pro/Max plan)
    claude_code_model_fast: str = ""  # e.g. "sonnet"; blank = your Claude Code default
    claude_code_model_smart: str = ""  # e.g. "opus"; blank = your Claude Code default
    claude_code_extra_args: str = ""  # extra CLI flags, space-separated
    codex_command: str = "codex"  # OpenAI Codex CLI; sign in once with `codex login` -> Sign in with ChatGPT
    codex_model_fast: str = ""
    codex_model_smart: str = ""
    codex_extra_args: str = ""
    cli_timeout_s: int = 600  # per call; keep below the agents' 900 s timeout
    # Remove ANTHROPIC_API_KEY / OPENAI_API_KEY / CODEX_API_KEY from the CLI's environment, so it uses
    # your subscription sign-in instead of silently billing an API key.
    subscription_only: bool = True

    # --- chat assistant over MCP (Claude Desktop / Claude Code / Codex) ---------
    assistant_timeout_s: int = 600  # how long a pipeline step waits for the chat to answer before falling back
    assistant_presence_s: int = 300  # the assistant counts as connected if its MCP server called in this recently

    # --- research ------------------------------------------------------------
    verify_source_urls: bool = True  # check that sources cited by CLI/assistant research actually resolve

    # --- packaging (SEO; see docs/GROWTH_STRATEGY.md) ---------------------------
    seo_competitor_check: bool = True  # look up what already ranks for the topic (1 YouTube search, 100 quota units, cached 14 days)
    series_playlists: bool = True  # put each public full video in its series playlist (youtube/playlists.py)
    seo_brand_suffix: bool = False  # " | <channel name>" at the end of titles; off: it pushed the subject past where search (60) and phones (40) cut titles

    # --- episode format (this app's own channel, Fatal Flaws; see creator_os/episode.py) ----
    # engineers_cut: 12-20 minute episodes in six parts, each with a three-part cliffhanger Shorts series (strategy v2).
    # classic: the earlier 4-6 minute video with 2 standalone Shorts. Studio runs (yt-automation) keep their own format.
    episode_format: str = "engineers_cut"
    episode_days: str = "tue,fri"  # the fixed publishing days the release plan uses
    episode_time: str = "20:30"  # 24-hour time on those days
    episode_timezone: str = "Asia/Kolkata"

    # --- media providers ---------------------------------------------------
    tts_chain: str = "kokoro,espeak"
    kokoro_model_path: Path = Path("./models/kokoro.onnx")
    kokoro_voices_path: Path = Path("./models/voices.bin")
    kokoro_voice: str = "am_michael"
    image_chain: str = "motion_graphics"
    research_chain: str = "gemini_grounded,seed_pack"

    # --- cost controls -----------------------------------------------------
    allow_paid_calls: bool = False  # paid model calls disabled until explicitly enabled
    daily_budget_usd: float = 0.0
    monthly_budget_usd: float = 0.0
    # price table, USD per 1M tokens (input, output). Edit to match your contract.
    price_table: dict[str, tuple[float, float]] = Field(
        default_factory=lambda: {
            "gemini-2.5-flash": (0.30, 2.50),
            "gemini-2.5-pro": (1.25, 10.0),
        }
    )
    gemini_free_tier: bool = True  # when true, Gemini calls are recorded at $0 (free tier)
    # Gemini via Google sign-in (OAuth) instead of an API key. Uses the same OAuth client
    # file as YouTube. An API key, if set, takes precedence.
    gemini_redirect_uri: str = ""  # default: youtube_redirect_uri with /api/gemini/oauth/callback
    gemini_oauth_scopes: str = "https://www.googleapis.com/auth/generative-language.retriever"
    gemini_quota_project: str = ""  # default: project_id from the OAuth client file

    # --- YouTube -----------------------------------------------------------
    youtube_client_secrets_file: Path = Path("./secrets/client_secret.json")
    youtube_redirect_uri: str = "http://localhost:8000/api/youtube/oauth/callback"
    youtube_api_key: SecretStr = SecretStr("")  # optional, read-only research calls
    calibration_uploads: int = 3  # first N videos are forced to private/unlisted
    calibration_privacy: str = "private"
    public_publishing_enabled: bool = False
    # True: every upload is Private with nothing scheduled, whatever an approval or a setting asks for. Off by default,
    # and the studio's setup leaves it off: Fatal Flaws uploads from here as it always has. (Studio uploads are Private.)
    private_only: bool = False
    # Channels this app must never upload to, by @handle, comma separated. Empty: no channel is refused here. (The studio
    # keeps its own list: its channels never upload to Fatal Flaws.)
    blocked_handles: str = ""
    # False: every upload says "not made for kids" and declares synthetic media (how Fatal Flaws has always uploaded).
    # True: both are left for the owner to answer in YouTube Studio, unless a video's metadata answers them.
    owner_answers: bool = False

    # --- MCP server (Claude Desktop) -----------------------------------------
    mcp_api_url: str = "http://127.0.0.1:8000"  # the running AI Creator OS server the MCP tools talk to

    # --- AI video generation (optional, opt-in per run; see docs/AI_VIDEO.md) ----
    # Empty provider = the AI option falls back to motion graphics. mock | runpod_serverless | http_worker
    video_gen_provider: str = ""
    # Visuals for a run that doesn't choose: motion_graphics (the built-in workflow) | ai_video.
    # A run that picks either one in the dashboard, the API or the MCP tool keeps its own choice.
    default_visuals: str = "motion_graphics"
    video_gen_default_profile: str = "budget"  # budget | fast | standard | high | budget_wan, or one of your own
    video_gen_profiles: dict[str, dict] = Field(default_factory=dict)  # overrides/additions to the built-in profiles
    video_gen_start_from: str = "auto"  # auto | keyframe | text
    # --- animated openings (HyperFrames; see agents/opening.py) ------------------------------------------
    opening: str = "hyperframes"  # hyperframes: animate the first narrated scene | off
    hyperframes_version: str = "0.10.46"  # pinned: a new release is tried on purpose, not by surprise
    opening_max_seconds: float = 40.0  # a longer first scene keeps its motion graphics
    opening_attempts: int = 3  # write, check, fix
    video_gen_overlay: str = "auto"  # auto (graphics over footage for data scenes) | always | never
    video_gen_style: str = ("cinematic documentary footage, natural light, realistic period detail, steady camera, "
                            "no text, no captions, no logos, no watermark")
    video_gen_negative: str = "text, letters, subtitles, watermark, logo, distorted faces, extra limbs, flicker, low quality"
    video_gen_ai_shorts: bool = True  # also generate vertical clips for Shorts when a run uses AI video
    # cost and time limits (server-side so the dashboard can't raise them)
    video_gen_usd_per_hour: float = 1.34  # what your GPU costs per hour; used for estimates and the ledger
    video_gen_max_usd_per_video: float = 5.0
    video_gen_monthly_budget_usd: float = 40.0
    video_gen_max_minutes_per_video: int = 180
    video_gen_clip_timeout_s: int = 1200  # per clip, from submission (includes queueing and cold start)
    video_gen_clip_retries: int = 2
    video_gen_max_parallel_jobs: int = 3
    # How many clips of a run get AI footage at most (0 = no limit). The budget profiles set their own
    # (`max_clips`, 15: the key scenes), a run can set its own, and the rest use motion graphics.
    video_gen_max_ai_clips: int = 0
    video_gen_wait_for_gpu_minutes: int = 15  # how long to wait for an unreachable GPU before using motion graphics
    video_gen_poll_seconds: int = 30
    video_gen_idle_stop_minutes: int = 10  # hourly machines are stopped after this long without work
    # A RunPod Pod the app starts gets RunPod's own stop time this far ahead, moved forward while clips are on it,
    # so it stops by itself within this long if the app goes away (crash, shutdown, lost network)
    video_gen_pod_lease_minutes: int = 30
    # RunPod Serverless keeps a worker (and bills it) for this long after each job: set it to your endpoint's idle timeout
    video_gen_serverless_idle_s: int = 5
    video_gen_hourly: bool = False  # set true if your http_worker machine bills by the hour without a pod id
    video_gen_mock_fail: str = ""  # tests only: prompt substrings that make the stand-in GPU fail
    runpod_api_key: SecretStr = SecretStr("")
    runpod_endpoint_id: str = ""
    video_gen_worker_image: str = ""  # gpu-setup's worker image; empty = ghcr.io/<your GitHub user>/ai-creator-os-gpu-worker:latest
    runpod_pod_id: str = ""  # hourly machine the app may start/stop (http_worker)
    video_worker_url: str = ""
    video_worker_token: SecretStr = SecretStr("")

    # --- rendering ---------------------------------------------------------
    font_dir: Path | None = None  # folder holding the Inter .otf files; see media/graphics.py
    render_workers: int = 4
    fps: int = 30
    long_width: int = 1920
    long_height: int = 1080
    short_width: int = 1080
    short_height: int = 1920

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(self.data_dir / 'creator_os.db').resolve()}"

    @property
    def gemini_redirect(self) -> str:
        if self.gemini_redirect_uri:
            return self.gemini_redirect_uri
        base = self.youtube_redirect_uri.split("/api/", 1)[0]
        return f"{base}/api/gemini/oauth/callback"

    @property
    def checkpoint_path(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir / "checkpoints.db"

    @property
    def media_dir(self) -> Path:
        p = self.data_dir / "media"
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache
def get_settings() -> Settings:
    return Settings()


VISUALS = ("motion_graphics", "ai_video")


def default_visuals() -> str:
    """CREATOR_OS_DEFAULT_VISUALS, or motion_graphics when it is unset or not a known mode."""
    v = (get_settings().default_visuals or "").strip().lower()
    return v if v in VISUALS else "motion_graphics"


def apply_default_visuals(params: dict) -> dict:
    """A run that didn't choose its visuals gets the default. Motion graphics leaves the params
    as they were, so default runs look exactly as they did before this setting existed."""
    if not params.get("channel") and params.get("episode_format", get_settings().episode_format) == "quick_explainer":
        return {**params, "visuals": "motion_graphics"}
    if "visuals" not in params and default_visuals() == "ai_video":
        params = {**params, "visuals": "ai_video"}
    return params


def apply_episode_format(params: dict) -> dict:
    """Fix the run's episode format when it is created, so a run resumed after a settings change keeps its format.
    Studio runs (params.channel) get none: they keep their channel's own format."""
    if params.get("channel") or params.get("episode_format"):
        return params
    fmt = get_settings().episode_format
    return {**params, "episode_format": fmt if fmt in ("engineers_cut", "classic", "quick_explainer") else "classic"}


def reset_settings() -> None:
    get_settings.cache_clear()
