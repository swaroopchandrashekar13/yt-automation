# Growth tools in VS Code

How vidIQ, TubeAlfred, the YouTube Analytics skills and the Social Media skills fit into making a
video with the studio and Creator OS, and the one-time setup on a Windows laptop.

## Which tool at which stage

| Stage | Where | Skill to run | Tools it uses | Cost |
|---|---|---|---|---|
| 1. Pick a topic | Creator OS | `/growth-topic <channel> <idea> \| <idea>` | `creator-os topic-check` (free), TubeAlfred keyword ideas, vidIQ keyword research for finalists | YouTube quota; ~1 TubeAlfred credit a call; vidIQ ~5 credits a phrase, only after your yes |
| 2. Find the angle | Creator OS | `/growth-angle <channel> <topic>` | TubeAlfred video, transcript, comments, sentiment | up to ~8 TubeAlfred credits |
| 3. Research and fact-check | Creator OS | the normal run | Creator OS research and fact-check | unchanged |
| 4. Hook, structure, Short | Creator OS | `/growth-script <run> <channel>`, then `export-story` | Social Media skills: hook-writer, youtube-long-form, storytelling, youtube-shorts | none |
| 5. Title, thumbnail, tags | studio | `/growth-package <story id>` | Social Media skills: youtube-publishing-and-metadata, thumbnail-design | none; vidIQ title score only after your yes |
| 6. Render and upload (Private) | studio | `python -m studio make <id>` | unchanged | none |
| 7. After publishing | studio | `/growth-review <channel>` | YouTube Analytics skills on Studio CSV exports | none |
| Setup check | either | `/growth-check` | lists what's connected | none |

What other videos and comments say is only a lead. Every fact in a script still comes from Creator OS
research and fact-check with a source, as before.

The automated pipeline doesn't change: Creator OS runs its LLM steps with `claude -p`, no MCP servers
and no tools beyond web search, so no growth tool is ever called by a pipeline run or the production queue.

## Keeping credits low

- vidIQ free plan: about 120 credits a month. Most research calls cost about 5. The skills use vidIQ
  only for 1 to 3 finalist topics and an optional title score, about 20 to 30 credits a video, so
  roughly 4 videos a month. `vidiq_balance` is free.
- TubeAlfred: about 1 credit a call; the skills cap themselves at 5 to 8 calls.
- `.claude/settings.json` in both repos makes **every** vidIQ and TubeAlfred call ask you first, and
  blocks the vidIQ tools that change videos, thumbnails, comments, links or social posts.
- Free checks come first: `python -m creator_os.cli topic-check` and `peer-research` use YouTube Data
  API quota you already have.

## Set up on a new computer (once)

Do these in the VS Code integrated terminal (Terminal > New Terminal) in the `yt-automation` folder.

1. **Update Claude Code.** `claude --version` should print 2.1.349 or later (synced plugins need
   2.1.273, remembered `/add-dir` skills need 2.1.349). If it's older: `claude update`. Update the
   Claude Code extension in VS Code's Extensions view too.
2. **Sign in with your Claude account, not an API key.** Your claude.ai plugins and connectors only
   reach Claude Code with a claude.ai login. Run `claude`, then `/status`: it should show your Claude
   account. If `echo $env:ANTHROPIC_API_KEY` prints anything, remove that variable, then `/login`.
3. **Finish the TubeAlfred sign-in.** On claude.ai, open Settings > Connectors, find TubeAlfred and
   finish connecting it (it is added but not signed in yet). In Claude Code, `/mcp` should then show
   the TubeAlfred server; if it says it needs sign-in, pick it and choose Authenticate.
4. **Check the plugins.** `claude plugin list` should show `social-media-skills`,
   `youtube-analytics-skills` and `tubealfred-youtube` as synced from claude.ai. If they're missing,
   run `/reload-plugins` inside Claude Code and check step 2.
5. **Check vidIQ.** `/mcp` should list vidIQ from claude.ai. Only if it doesn't, add it yourself:
   `claude mcp add --transport http vidiq https://mcp.vidiq.com/mcp`, then `/mcp`, pick vidiq and sign in.
   Don't do both: a server you add with the same address hides the claude.ai one.
6. **Trust both folders.** Run `claude` once in `..\ai-creator-os` and accept the trust question,
   then once in `yt-automation` and accept it. Project settings (the ask-first rules) only apply in a
   trusted folder.
7. **Load the Creator OS skills here.** In Claude Code in `yt-automation`, run
   `/add-dir ../ai-creator-os` and choose "Yes, and remember this directory". Restart Claude Code.
8. **Check.** Run `/growth-check`. It lists what's connected and what's missing, without spending credits.

The VS Code Claude panel reads the same settings. If a plugin skill or `/growth-*` command doesn't
show in the panel, run `claude` in the integrated terminal from `yt-automation` instead.

## Where files go

- Topic and angle notes: `../ai-creator-os/data/research/growth/` (git-ignored).
- Studio CSV exports: `analytics/exports/<channel>/`; reviews: `analytics/reviews/` (both git-ignored).
- Title and thumbnail options: as comments at the top of each `story.yaml`, like the existing stories.
