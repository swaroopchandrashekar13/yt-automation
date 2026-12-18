"""Who may use the dashboard.

This computer: always. Any other device (your phone on the same Wi-Fi): only with the access key, and only when the
app was started for it (start.cmd -Phone). The key comes in once with the link (?key=...) and is then kept in a cookie.
A web page you happen to visit can't press buttons here either: changes sent from another site are refused."""
from __future__ import annotations

import hmac
import os
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import PlainTextResponse, RedirectResponse

LOCAL = {"127.0.0.1", "::1", "testclient"}   # testclient: FastAPI's test client, never a real address
COOKIE = "studio_key"


async def guard(request: Request, call_next):
    from .. import ondemand
    ondemand.seen()
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and urlparse(origin).netloc != request.headers.get("host"):
        return PlainTextResponse("This request came from another site, so it was refused.", status_code=403)
    if request.client and request.client.host in LOCAL:
        return await call_next(request)
    key = os.environ.get("STUDIO_ACCESS_KEY", "")
    given = request.query_params.get("key", "")
    if key and given and hmac.compare_digest(given.encode(), key.encode()):
        response = RedirectResponse(request.url.path, status_code=303)   # so the key doesn't stay in the address bar
        response.set_cookie(COOKIE, key, httponly=True, samesite="strict", max_age=90 * 24 * 3600)
        return response
    if key and hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), key.encode()):
        return await call_next(request)
    return PlainTextResponse("Open the link shown in the studio window on your computer.", status_code=403)
