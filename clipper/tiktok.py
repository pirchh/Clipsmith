"""Send finished clips to your own TikTok account as drafts.

Uses TikTok's Login Kit for Desktop (PKCE, http://127.0.0.1 redirect, so no tunnel is needed) and
the Content Posting API "upload to inbox" flow (scope video.upload): the video lands in the TikTok
app's inbox, where you add the caption and sounds and post it yourself.

Docs (checked 2026-12-09):
  https://developers.tiktok.com/doc/login-kit-desktop
  https://developers.tiktok.com/doc/oauth-get-a-user-access-token
  https://developers.tiktok.com/doc/content-posting-api-reference-upload-video
  https://developers.tiktok.com/doc/content-posting-api-media-transfer-guide
  https://developers.tiktok.com/doc/content-posting-api-reference-get-video-status
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Overridable so the flow can be tested against a fake server.
AUTH_URL = os.environ.get("TIKTOK_AUTH_URL", "https://www.tiktok.com/v2/auth/authorize/")
API_BASE = os.environ.get("TIKTOK_API_BASE", "https://open.tiktokapis.com").rstrip("/")
TEST_MODE = "TIKTOK_AUTH_URL" in os.environ or "TIKTOK_API_BASE" in os.environ

SCOPES = "user.info.basic,video.upload"
SINGLE_MAX = 64 * 1024 * 1024   # files up to this size go up in one request
CHUNK = 32 * 1024 * 1024        # otherwise 32 MB parts; the last part takes the remainder (< 64 MB)
MAX_DURATION = 600              # 10 minutes
PENDING_LIMIT = 5               # drafts waiting in the inbox per 24 hours

_FRIENDLY = {
    "spam_risk_too_many_pending_share": "TikTok allows at most 5 drafts waiting in your inbox per 24 hours. "
                                        "Post or delete some in the TikTok app, then try again.",
    "access_token_invalid": "Your TikTok sign-in has expired. Reconnect TikTok in Settings.",
    "scope_not_authorized": "Your TikTok app isn't allowed to upload videos (video.upload). Check that the "
                            "Content Posting API is added to your app and that you allowed it when connecting.",
    "rate_limit_exceeded": "Too many requests to TikTok. Wait a minute and try again.",
    "spam_risk_user_banned_from_posting": "TikTok says this account can't post right now.",
    "invalid_grant": "TikTok rejected the sign-in. Connect again from Settings.",
}


class TikTokError(RuntimeError):
    def __init__(self, message: str, code: str | None = None, retry: bool = False):
        super().__init__(message)
        self.code, self.retry = code, retry


# --------------------------------------------------------------------------- HTTP


def _request(method: str, url: str, *, token: str | None = None, json_body=None, form: dict | None = None,
             data: bytes | None = None, headers: dict | None = None, timeout: float = 60) -> tuple[int, bytes]:
    hdrs = dict(headers or {})
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode()
        hdrs["Content-Type"] = "application/json; charset=UTF-8"
    elif form is not None:
        body = urllib.parse.urlencode(form).encode()
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = data
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except urllib.error.URLError as e:
        raise TikTokError(f"Couldn't reach TikTok: {e.reason}", retry=True) from None


def _api(method: str, path: str, token: str | None = None, **kw) -> dict:
    status, raw = _request(method, API_BASE + path, token=token, **kw)
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise TikTokError(f"TikTok returned HTTP {status}", retry=status >= 500) from None
    err = data.get("error")
    if isinstance(err, str) and err:  # OAuth endpoints: {"error": "invalid_grant", "error_description": ...}
        raise TikTokError(_FRIENDLY.get(err) or f"{err}: {data.get('error_description', '')}", code=err)
    if isinstance(err, dict) and err.get("code") not in (None, "", "ok"):
        code = err.get("code")
        raise TikTokError(_FRIENDLY.get(code) or f"TikTok error {code}: {err.get('message', '')}",
                          code=code, retry=status == 429 or status >= 500)
    if status >= 400:
        raise TikTokError(f"TikTok returned HTTP {status}", retry=status >= 500)
    return data


# --------------------------------------------------------------------------- sign-in


def new_login(client_key: str, redirect_uri: str) -> dict:
    """Authorization URL plus the state and PKCE verifier to keep until the callback."""
    verifier = secrets.token_urlsafe(48)                          # 64 chars of [A-Za-z0-9_-]
    challenge = hashlib.sha256(verifier.encode()).hexdigest()     # TikTok wants hex, not base64url
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_key": client_key,
        "scope": SCOPES,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return {"url": url, "state": state, "verifier": verifier, "redirect_uri": redirect_uri, "created": time.time()}


class Account:
    """App credentials and tokens, kept in a local JSON file (holds secrets: never commit it)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self) -> dict:
        with self._lock:
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except (FileNotFoundError, ValueError):
                return {}

    def _save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def update(self, **fields) -> dict:
        with self._lock:
            d = self.load()
            for k, v in fields.items():
                if v is None:
                    d.pop(k, None)
                else:
                    d[k] = v
            self._save(d)
            return d

    # -- state

    def configured(self) -> bool:
        d = self.load()
        return bool(d.get("client_key") and d.get("client_secret"))

    def connected(self) -> bool:
        d = self.load()
        return bool(d.get("refresh_token")) and d.get("refresh_expires_at", 0) > time.time()

    def public(self) -> dict:
        d = self.load()
        key = d.get("client_key", "")
        return {
            "configured": self.configured(),
            "connected": self.connected(),
            "client_key_hint": (key[:4] + "…" + key[-3:]) if len(key) > 8 else key,
            "display_name": d.get("display_name"),
            "avatar_url": d.get("avatar_url"),
            "scope": d.get("scope"),
            "sends_24h": len(self.recent_sends()),
            "pending_limit": PENDING_LIMIT,
        }

    def recent_sends(self) -> list[float]:
        cutoff = time.time() - 86400
        return [t for t in self.load().get("sends", []) if t > cutoff]

    def record_send(self) -> None:
        with self._lock:
            self.update(sends=self.recent_sends() + [time.time()])

    # -- tokens

    def _store_tokens(self, t: dict) -> None:
        now = time.time()
        self.update(
            access_token=t["access_token"],
            expires_at=now + int(t.get("expires_in", 7200)),
            refresh_token=t["refresh_token"],
            refresh_expires_at=now + int(t.get("refresh_expires_in", 15552000)),
            open_id=t.get("open_id"),
            scope=t.get("scope"),
        )

    def exchange(self, code: str, redirect_uri: str, verifier: str) -> dict:
        d = self.load()
        t = _api("POST", "/v2/oauth/token/", form={
            "client_key": d["client_key"],
            "client_secret": d["client_secret"],
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        })
        self._store_tokens(t)
        try:
            u = user_info(t["access_token"])
            self.update(display_name=u.get("display_name"), avatar_url=u.get("avatar_url"))
        except TikTokError:
            pass
        return self.load()

    def token(self) -> str:
        """A valid access token, refreshing it when it has under 5 minutes left."""
        with self._lock:
            d = self.load()
            if not d.get("refresh_token"):
                raise TikTokError("TikTok isn't connected. Connect it in Settings.", code="not_connected")
            if d.get("access_token") and d.get("expires_at", 0) - 300 > time.time():
                return d["access_token"]
            if d.get("refresh_expires_at", 0) < time.time():
                raise TikTokError("Your TikTok sign-in has expired. Reconnect TikTok in Settings.", code="not_connected")
            t = _api("POST", "/v2/oauth/token/", form={
                "client_key": d["client_key"],
                "client_secret": d["client_secret"],
                "grant_type": "refresh_token",
                "refresh_token": d["refresh_token"],
            })
            self._store_tokens(t)  # refresh tokens rotate: always keep the newest
            return t["access_token"]

    def disconnect(self) -> None:
        self.update(access_token=None, expires_at=None, refresh_token=None, refresh_expires_at=None,
                    open_id=None, scope=None, display_name=None, avatar_url=None)


def user_info(token: str) -> dict:
    return _api("GET", "/v2/user/info/?fields=open_id,display_name,avatar_url", token)["data"]["user"]


# --------------------------------------------------------------------------- upload


def check_video(width: int, height: int, fps: float, duration: float) -> None:
    problems = []
    if duration > MAX_DURATION:
        problems.append("longer than 10 minutes")
    if not (23 <= round(fps) <= 60):
        problems.append(f"{fps:.0f} fps (TikTok needs 23-60)")
    if not (360 <= width <= 4096 and 360 <= height <= 4096):
        problems.append(f"{width}x{height} (TikTok needs 360-4096 px per side)")
    if problems:
        raise TikTokError("TikTok won't accept this video: " + ", ".join(problems))


def plan_chunks(size: int) -> tuple[int, list[tuple[int, int]]]:
    """(chunk_size, [(offset, length), ...]) following TikTok's rules: parts of 5-64 MB, the count is
    floor(size / chunk_size), and the last part absorbs the remainder (it may be up to 128 MB)."""
    if size <= SINGLE_MAX:
        return size, [(0, size)]
    n = size // CHUNK
    parts = [(i * CHUNK, CHUNK) for i in range(n - 1)]
    parts.append(((n - 1) * CHUNK, size - (n - 1) * CHUNK))
    return CHUNK, parts


def upload_to_inbox(token: str, path: Path, progress=None) -> str:
    """Upload a video to the creator's TikTok inbox. Returns the publish_id."""
    path = Path(path)
    size = path.stat().st_size
    chunk_size, parts = plan_chunks(size)
    data = _api("POST", "/v2/post/publish/inbox/video/init/", token, json_body={
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk_size,
                        "total_chunk_count": len(parts)},
    })["data"]
    publish_id, url = data["publish_id"], data["upload_url"]
    ctype = {".mov": "video/quicktime", ".webm": "video/webm"}.get(path.suffix.lower(), "video/mp4")

    with path.open("rb") as f:
        for i, (start, length) in enumerate(parts):
            f.seek(start)
            body = f.read(length)
            for attempt in range(3):
                status, _ = _request("PUT", url, data=body, timeout=600, headers={
                    "Content-Type": ctype,
                    "Content-Length": str(length),
                    "Content-Range": f"bytes {start}-{start + length - 1}/{size}",
                })
                if status in (200, 201, 206):
                    break
                if status >= 500 and attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue
                why = " (the upload link expired)" if status == 403 else ""
                raise TikTokError(f"Upload to TikTok failed on part {i + 1} of {len(parts)}: HTTP {status}{why}")
            if progress:
                progress((i + 1) / len(parts))
    return publish_id


def fetch_status(token: str, publish_id: str) -> dict:
    """data.status is PROCESSING_UPLOAD, SEND_TO_USER_INBOX (waiting in the inbox), PUBLISH_COMPLETE or FAILED."""
    return _api("POST", "/v2/post/publish/status/fetch/", token, json_body={"publish_id": publish_id})["data"]
