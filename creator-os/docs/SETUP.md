# Setup

You run AI Creator OS on a machine you control (laptop, home server or a cloud VM).
Every key and token stays on that machine: in `backend/.env` or encrypted in its
database. Nothing needs to be shared with anyone, including Claude.

## 1. Install and start

See the README quick start, or with Docker:

```bash
cp .env.example backend/.env      # fill in OWNER_TOKEN and ENCRYPTION_KEY
mkdir -p secrets data
docker compose up --build         # dashboard at http://localhost:8000
```

Without any keys the pipeline already works end to end using the offline
providers (template script composer from the curated seed packs, Kokoro voice,
motion graphics). Uploading needs step 2.

## 2. Connect a YouTube channel (official API, OAuth)

Do this signed in to the Google account that owns or manages the channel.

1. Open the Google Cloud console (console.cloud.google.com) and create a project, e.g. "creator-os".
2. **APIs & Services → Library**: enable **YouTube Data API v3** and **YouTube Analytics API**.
3. **OAuth consent screen** (Google Auth Platform): user type *External*, fill in the app
   name and your email. While the app is in *Testing*, add your own Google account
   under *Test users*.
4. **Credentials → Create credentials → OAuth client ID → Web application**.
   Add the authorised redirect URI
   `http://localhost:8000/api/youtube/oauth/callback`
   (or `https://your-domain/api/youtube/oauth/callback` if you host it; then set
   `CREATOR_OS_YOUTUBE_REDIRECT_URI` to match).
5. Download the client JSON and save it as `secrets/client_secret.json`
   (Docker) or the path in `CREATOR_OS_YOUTUBE_CLIENT_SECRETS_FILE`.
   Treat it like a password: don't commit it or send it to anyone.
6. In the dashboard: **Settings → Connect YouTube**. You sign in on Google's own
   page and grant upload, read, caption and analytics access. The refresh token is
   stored encrypted with your `ENCRYPTION_KEY`.

Things Google enforces that affect the first uploads:

- **Unverified API projects upload as private.** Google restricts videos uploaded
  through API projects that haven't passed its YouTube API compliance audit to
  private viewing. Until your project is audited, uploads (including the
  "unlisted" calibration uploads) may be locked to private; you can still watch
  them in YouTube Studio. The audit is requested through Google's *YouTube API
  Services Audit and Quota Extension* form.
- **Testing-mode tokens expire.** While the consent screen is in *Testing*, Google
  expires refresh tokens after about 7 days; reconnect in Settings, or move the
  app to *In production*.
- **Quota.** New projects get a daily quota (10,000 units by default). Uploads are
  by far the most expensive call; check Google's current quota table. The client
  stops and reports a quota error rather than retrying it.
- **Custom thumbnails** need a phone-verified channel. If not verified, the upload
  still succeeds and the thumbnail step is reported as failed.

## 3. Optional: Gemini (better scripts and live fact-checking)

Use **either** an API key **or** your Google account. If both are set, the API key is used.

**Option A: a free API key**

1. Create a key in Google AI Studio (aistudio.google.com → Get API key).
2. Enter it either in `backend/.env` as `CREATOR_OS_GEMINI_API_KEY`, or in the
   dashboard under **Settings → AI provider keys** (stored encrypted, never shown again).

**Option B: sign in with your Google account (no key)**

This reuses the Google Cloud project and OAuth client from step 2.

1. In that project, **APIs & Services → Library**: enable the **Generative Language API**.
2. **Credentials → your OAuth client ID**: add a second authorised redirect URI,
   `http://localhost:8000/api/gemini/oauth/callback`
   (or `https://your-domain/api/gemini/oauth/callback` if you host it; it is derived
   from `CREATOR_OS_YOUTUBE_REDIRECT_URI`, or set `CREATOR_OS_GEMINI_REDIRECT_URI`).
3. **Google Auth Platform → Data access**: add the scope
   `https://www.googleapis.com/auth/generative-language.retriever` (optional while the
   app is in *Testing*; required before publishing it for other users).
4. In the dashboard: **Settings → Connect Gemini with Google**, sign in on Google's page,
   then press **Test Gemini**. The refresh token is stored encrypted with your `ENCRYPTION_KEY`.

Requests send your access token and your project ID (`x-goog-user-project`, read from
the client file or `CREATOR_OS_GEMINI_QUOTA_PROJECT`), so usage counts against that
project's Gemini quota. While the consent screen is in *Testing* the sign-in expires
after about 7 days; reconnect in Settings. If **Test Gemini** reports a scope or
permission error, set `CREATOR_OS_GEMINI_OAUTH_SCOPES` to
`https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/generative-language.retriever`
(broader access), restart, and connect again.

This is Google's official OAuth for the Gemini API. A Gemini app subscription can't be
used for this. For Claude and ChatGPT plans, see 3b: they work through their official
CLIs and MCP, not through an OAuth sign-in in this app.

With Gemini, Research uses Gemini with Google Search grounding for any topic,
Fact Checking re-verifies every claim live, and the Scriptwriter writes original
scripts instead of composing from the seed packs. Keep
`CREATOR_OS_GEMINI_FREE_TIER=true` only while the key is on the free tier. Free-tier
terms differ from paid terms (for example on how Google may use prompts); read them
before you rely on it.

## 3b. Recommended: use your Claude or ChatGPT plan (no API key)

The pipeline's language-model steps (live research with web search, fact-checking,
the script, titles and tags) can run on the Claude or ChatGPT account you are
already signed in to. Full instructions, with config snippets: **[SUBSCRIPTION_LLM.md](SUBSCRIPTION_LLM.md)**.

In short:

1. **CLI providers** (hands-off runs): install Claude Code and sign in with `/login`
   (Claude Pro/Max), and/or the Codex CLI and `codex login` with ChatGPT. The default
   `CREATOR_OS_LLM_CHAIN` already tries `claude_code` and `codex` first. Check with
   `python -m creator_os.cli llm-check --web`.
2. **MCP tools** (from a chat): register `python -m creator_os.mcp_server` in Claude
   Desktop, Claude Code (`claude mcp add ...`) or Codex (`~/.codex/config.toml`). The
   chat writes the script and answers the pipeline's other LLM requests on your plan.
   Approval and upload stay in the dashboard: the MCP tools cannot upload.

A ready-to-paste prompt that has Claude Code in VS Code set this up for you is in
[CLAUDE_CODE_SETUP_PROMPT.md](CLAUDE_CODE_SETUP_PROMPT.md).

Nothing here uses browser cookies, scrapes claude.ai or chatgpt.com, or copies login
tokens; each app keeps its own sign-in. Usage counts against your plan's limits, and
scheduled (unattended) runs can use the CLI providers but not a chat.

## 3c. Optional: AI video clips on a rented GPU

Off by default; every run uses motion graphics unless you pick AI video for it (or set
`CREATOR_OS_DEFAULT_VISUALS=ai_video`). You create a RunPod account, add credit and put its API key in
`backend/.env`; then `python -m creator_os.cli gpu-setup --profile budget` rents one cheap 24 GB GPU,
makes a test clip, deletes the GPU again and writes the settings (the recommended first setup, about
₹16 a video). `--profile standard` sets up a serverless endpoint instead. Steps, prices and limits: [AI_VIDEO.md](AI_VIDEO.md).
To try the flow for free first, set `CREATOR_OS_VIDEO_GEN_PROVIDER=mock`.

## 4. Optional: PostgreSQL and S3

- PostgreSQL: `pip install "psycopg[binary]"`, set `CREATOR_OS_DATABASE_URL=postgresql+psycopg://…`.
- S3: `pip install boto3`, set `CREATOR_OS_STORAGE_BACKEND=s3` and `CREATOR_OS_S3_BUCKET`;
  credentials come from the standard AWS environment or instance role, never from this app's config.

## 5. Exposing the dashboard beyond your machine

The compose file binds to 127.0.0.1 only. To reach it remotely, put it behind a
reverse proxy with HTTPS (Caddy, nginx, Cloudflare Tunnel) and keep a long
`CREATOR_OS_OWNER_TOKEN`. Without an owner token the API refuses non-local requests.
