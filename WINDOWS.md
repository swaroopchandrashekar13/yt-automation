# Windows setup: one workspace for the studio and Creator OS

This sets up both repos on one Windows laptop: one VS Code window, one Python
environment, the free Kokoro voice, a one-command dashboard, and the YouTube
upload stage. Everything here is free.

## 1. Put the two repos side by side

The workspace expects both folders in the same parent folder, for example:

```
C:\Users\you\code\yt-automation      (this repo)
C:\Users\you\code\ai-creator-os      (already cloned)
```

```
cd C:\Users\you\code
git clone https://github.com/swaroopchandrashekar13/yt-automation.git
cd yt-automation
git checkout feature/workspace-and-uploads
```

If ai-creator-os lives somewhere else, pass `-CreatorOsPath` in step 2 and change
the second folder's path in `creator-studio.code-workspace`.

## 2. Run the setup script

In PowerShell, from the yt-automation folder:

```
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

`-ExecutionPolicy Bypass` applies to this one run only; it changes no setting.

The script:

- finds Python 3.11 or newer (3.13 preferred; Creator OS is tested on it),
- makes one `.venv` in yt-automation and installs both repos' packages into it,
  with Creator OS installed in editable mode, so changes in either repo apply at once,
- checks FFmpeg (required) and eSpeak NG (optional draft voice),
- downloads the Kokoro voice model (about 350 MB, checked against its SHA-256),
- writes `ai-creator-os\backend\.env` if there isn't one yet: a new owner token
  and encryption key, uploads defaulting to private, and the studio's Kokoro model,
  so both repos share one copy,
- ends with `python -m studio doctor`, which lists anything still missing.

It installs nothing outside these two folders unless you add `-InstallTools`, which
installs any missing tools with winget:

| Tool | winget command (if you'd rather run it yourself) |
| --- | --- |
| Python 3.13 | `winget install --id Python.Python.3.13 -e` |
| FFmpeg | `winget install --id Gyan.FFmpeg -e` |
| eSpeak NG (optional) | `winget install --id eSpeak-NG.eSpeak-NG -e` |

Open a new terminal after installing a tool, so it's on PATH. eSpeak NG's
installer doesn't add itself to PATH; the studio finds it in
`C:\Program Files\eSpeak NG` anyway.

## 3. Open the workspace

In VS Code: **File > Open Workspace from File** and pick
`creator-studio.code-workspace`. Install the two recommended extensions when asked
(Python, YAML). The Python interpreter is already set to `.venv`.

**Terminal > Run Task** lists everything: Setup, Start dashboard, Doctor, Render a
story, Make (render then upload as Private), Make from Creator OS, Connect a
channel, YouTube status, and both test suites.

## 4. Start both apps

```
.\start.cmd
```

It starts Creator OS (http://127.0.0.1:8000) and the studio in one process, and opens the dashboard at
http://127.0.0.1:8800. Close the window, or press Ctrl+C, to stop it. It also stops by itself when there's nothing
to do, and Windows starts it again when the next video is due. `.\start.cmd -Phone` also shows a private link for
your phone. [PRODUCTION.md](PRODUCTION.md) explains the production queue.

`scripts\start.ps1` still starts the studio alone; its `-WithCreatorOs` starts Creator OS on
http://127.0.0.1:8000 in a second window. Creator OS has its own web pages, which need a one-time build with
Node.js (free): `cd ..\ai-creator-os\dashboard; npm ci; npm run build`.

## 5. Connect your channels (needed only to upload)

Uploads use your own Google Cloud project and OAuth client, so nothing passes
through anyone else's app. It's free; no billing account is needed.

### 5a. Create the Google Cloud project and turn on the API

1. Go to https://console.cloud.google.com and sign in with the Google account that
   owns The Unseen Years, Hard Light and Fortune and Folly.
2. Click the project picker in the top bar, then **New project**. Name it
   `creator-studio` and click **Create**. Make sure it's selected in the top bar.
3. Open **APIs & Services > Library**, search for **YouTube Data API v3**, open it
   and click **Enable**.

### 5b. Set up the consent screen

4. Open **APIs & Services > OAuth consent screen** (Google now calls this section
   **Google Auth Platform**) and click **Get started**.
5. **App information:** app name `creator-studio`, and your own email as the
   support email. **Audience:** choose **External**. **Contact information:** your
   email. Read and accept Google's API Services User Data Policy, then **Create**.
6. Open **Audience**. Leave the publishing status as **Testing**. Under **Test
   users**, click **Add users** and add the Google account from step 1. Only test
   users can sign in to an app in Testing.
7. Optional but tidy: open **Data Access > Add or remove scopes** and add
   `.../auth/youtube.upload` and `.../auth/youtube.force-ssl` (captions and
   thumbnails need the second one). Save.

### 5c. Create the Desktop app client

8. Open **Clients** (or **APIs & Services > Credentials > Create credentials >
   OAuth client ID**). Choose application type **Desktop app**, name it `studio`,
   and click **Create**.
9. Click **Download JSON** and save the file as:

   ```
   yt-automation\secrets\client_secret.json
   ```

   The `secrets` folder is in `.gitignore`, so it's never committed. Don't share
   this file.

### 5d. Connect each channel, one token per channel

10. Run, once per channel:

    ```
    .venv\Scripts\python -m studio connect the-unseen-years
    .venv\Scripts\python -m studio connect hard-light
    .venv\Scripts\python -m studio connect fortune-and-folly
    ```

11. Each time, a browser window opens. Pick your Google account. Google warns
    "Google hasn't verified this app": that's your own app, so click **Continue**.
    When Google asks you to choose an account or brand account, pick the channel
    named in the command, then allow access.
12. The studio asks YouTube which channel the token belongs to and keeps it only
    if the handle matches the profile (`@UnseenYearsStories`, `@HardLightStories`,
    `@FortuneAndFollyDocs`). A token for any other channel is thrown away.
    **Fatal Flaws (@fatalflawsdocs) is blocked in the code**: the studio refuses to
    keep a token for it or upload to it, whatever you pick.
13. Check with `.venv\Scripts\python -m studio youtube`, or the **Uploads** page in
    the dashboard. Tokens are stored in `secrets\tokens\<channel>.json`.

`python -m studio disconnect <channel>` revokes a token and deletes it.

### Things to know

- **Weekly reconnect while in Testing.** Google expires the sign-in of an app in
  Testing after 7 days. When that happens the studio says so; run `connect` again.
- **Uploads stay locked to Private until Google audits the project.** YouTube
  locks videos uploaded through an unaudited API project to Private. That matches
  how the studio works, but to publish a studio upload later, the project needs
  YouTube's free API compliance audit (the "YouTube API Services Audit and Quota
  Extension Form"). Until then, you can still publish by uploading by hand.
- **Quota.** The project gets 10,000 units a day plus 100 uploads a day, reset at
  midnight Pacific (1:30 PM India time in winter, 12:30 PM in summer). A story's video and Short cost about 850
  units, mostly the two caption uploads (400 each), so about 11 stories a day. The
  studio checks before starting and never begins an upload it can't finish.
- **Custom thumbnails** need a phone-verified channel. If YouTube refuses one, the
  video still uploads and the Uploads page says the thumbnail failed.

## 6. Uploading

Every upload is **Private**, with nothing scheduled. That's hard-coded: no
setting, story or command can change it. You publish in YouTube Studio yourself.

- **One story:** `.venv\Scripts\python -m studio upload dyson-unseen-years`
  (add `--only main` or `--only short`), or **Upload as Private** on the story's
  page in the dashboard.
- **Render and upload in one go:** `.venv\Scripts\python -m studio make dyson-unseen-years`
- **From Creator OS:** `.venv\Scripts\python -m studio make --from-creator-os <run id> --channel the-unseen-years`
  imports Creator OS's fact-checked research as a studio story, renders it in that
  channel's style, and uploads it as Private.
- **After every render, automatically:** Settings > "After each render, upload
  ... as Private". Off by default.

Each upload sends the title, description (with sources, the chapters and the
synthetic-voice disclosure), tags, the captions file, and the thumbnail (video
only). Uploads are resumable and retried on network and server errors. Every
upload is logged with its video ID on the **Uploads** page and in
`output\uploads.jsonl`. Uploading the same rendered file twice is skipped.

### Made for kids and altered content are your answers

The studio leaves both unset, so YouTube Studio asks you before you publish. To
answer them for a video in advance, add this to its `story.yaml`:

```yaml
youtube:
  made_for_kids: false        # true, false, or leave the line out
  altered_content: false      # YouTube's "altered or synthetic content" question
```

## Troubleshooting

- `python -m studio doctor` lists what's missing and the command that fixes it.
- "isn't connected yet" or "sign-in has expired": run `connect` for that channel.
- "You signed in to ... but the profile is for ...": you picked another channel on
  Google's list. Run `connect` again and pick the right one.
- "Today's upload limit is used up": wait until midnight Pacific.
