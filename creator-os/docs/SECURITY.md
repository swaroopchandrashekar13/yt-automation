# Security

## Secrets

| Secret | Where it lives |
|---|---|
| Owner token (dashboard login) | `backend/.env`; your browser's localStorage after you enter it |
| Encryption key | `backend/.env` only |
| Google OAuth client JSON | `secrets/client_secret.json` (read-only mount in Docker) |
| YouTube refresh token | database, Fernet-encrypted with the encryption key |
| Gemini / OpenRouter keys | `.env`, or database encrypted (entered in Settings) |
| RunPod API key, GPU worker token (optional AI video) | `.env`, or database encrypted (entered in Settings) |
| AWS credentials | standard AWS environment / instance role; never stored by the app |

- Secrets are never sent to the browser. The settings API reports only whether a key is configured.
- No secret is compiled into the dashboard bundle. `.gitignore` excludes `.env`, `secrets/`, `data/` and `models/`.
- Logs are JSON and never include key values; agent inputs are stored, but no agent takes a secret as input.
- Losing the encryption key makes stored tokens unreadable: reconnect YouTube and re-enter keys.

## Access

- Every `/api` and `/media` route needs `Authorization: Bearer <owner token>` (media URLs accept `?token=` because `<video>` can't send headers).
- With no owner token configured, only localhost requests are accepted.
- The OAuth callback checks a single-use `state` value, so a forged callback can't attach someone else's channel.
- Disconnecting YouTube revokes the token at Google and deletes it locally.

## What the system never does

- No browser automation of YouTube or Google. Only the official Data and Analytics APIs.
- No downloading or re-uploading of other creators' videos. Competitor work (planned) reads public statistics only.
- No GPU rented or started, and no provider account created, by the app on its own: you set up the provider; the app only starts a RunPod Pod you named, for a run that asked for AI video, and stops it when idle.
- No paid API call unless `ALLOW_PAID_CALLS=true` **and** daily and monthly budgets are set on the server.
- No upload without the owner's explicit approval of that run (a LangGraph interrupt). The first three videos upload as unlisted regardless of the requested privacy, and public publishing stays off until `PUBLIC_PUBLISHING_ENABLED=true`.
- No deleting published videos, purchases, sponsorships, licence purchases, channel-identity or ownership changes: these actions are not implemented at all, so they always need the owner to do them in YouTube Studio.
- Every published video is marked `containsSyntheticMedia=true` and the description says the voice is AI-generated.
