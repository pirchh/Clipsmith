"""HTTP API + static frontend."""

from __future__ import annotations

import json
import re
import shutil
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import tiktok
from ..picker import claude_exe, claude_signed_in, open_claude_login
from ..source import is_url
from . import db, worker

STATIC = Path(__file__).parent / "static"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".flv", ".ts"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.conn()
    stop = worker.start()
    yield
    stop.set()


app = FastAPI(title="Clipsmith", lifespan=lifespan)


@app.middleware("http")
async def revalidate_ui(request: Request, call_next):
    """Make the browser check for a newer page/script/stylesheet on every load (cheap: ETag -> 304).
    Also refuse changing requests sent by other websites open in the same browser: a page elsewhere
    could otherwise POST to 127.0.0.1 and, say, delete clips or open the Claude sign-in window."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin:
            from urllib.parse import urlsplit

            o = urlsplit(origin)
            if o.hostname not in ("127.0.0.1", "localhost", "::1") or o.port != request.url.port:
                from fastapi.responses import JSONResponse

                return JSONResponse({"detail": "request from another website refused"}, status_code=403)
    response = await call_next(request)
    if not request.url.path.startswith("/media/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


# --------------------------------------------------------------------------- helpers


def _media_url(p: str | None) -> str | None:
    if not p:
        return None
    path = db.absp(p)
    if not path or not path.exists() or not db.inside_data(path):
        return None
    return f"/media/{db.rel(path)}?v={int(path.stat().st_mtime)}"


def _clip_out(c: dict) -> dict:
    return {
        **c,
        "duration": round(c["end"] - c["start"], 1),
        "video_url": _media_url(c["file_path"]),
        "cover_url": _media_url(c["cover_path"]),
        "posted": bool(c["posted_at"]),
        "banner": bool(c["banner"]),
    }


def _video_out(v: dict) -> dict:
    counts = db.q1(
        "SELECT COUNT(*) AS total, SUM(status = 'saved') AS saved, SUM(render = 'ready') AS ready, "
        "SUM(posted_at IS NOT NULL) AS posted FROM clips WHERE video_id = ?", (v["id"],))
    return {
        **v,
        "options": json.loads(v["options"]),
        "thumb_url": _media_url(v["thumb_path"]),
        "clip_count": counts["total"] or 0,
        "saved_count": counts["saved"] or 0,
        "ready_count": counts["ready"] or 0,
        "posted_count": counts["posted"] or 0,
    }


def _get_video(video_id: int) -> dict:
    v = db.q1("SELECT * FROM videos WHERE id = ?", (video_id,))
    if not v:
        raise HTTPException(404, "video not found")
    return v


def _get_clip(clip_id: int) -> dict:
    c = db.q1("SELECT * FROM clips WHERE id = ?", (clip_id,))
    if not c:
        raise HTTPException(404, "clip not found")
    return c


def _size(p: str | None) -> int:
    path = db.absp(p)
    return path.stat().st_size if path and path.exists() else 0


def _clip_bytes(c: dict) -> int:
    n = _size(c["file_path"]) + _size(c["cover_path"])
    if c["file_path"]:
        n += _size(str(Path(c["file_path"]).with_suffix(".ass")))
    return n


def _source_shared(v: dict) -> bool:
    return bool(v["source_path"]) and bool(
        db.q1("SELECT id FROM videos WHERE source_path = ? AND id != ?", (v["source_path"], v["id"])))


def _video_storage(v: dict) -> dict:
    """Bytes held by a video's source file (unless another video uses it) and its work folder."""
    src = 0 if _source_shared(v) else _size(v["source_path"])
    work = worker.dir_size(db.absp(v["work_dir"])) if v["work_dir"] else 0
    return {"source_bytes": src, "work_bytes": work}


def _remove_video_storage(v: dict) -> int:
    freed = 0
    src = db.absp(v["source_path"])
    if src and src.exists() and db.inside_data(src) and not _source_shared(v):
        freed += src.stat().st_size
        src.unlink()
    work = db.absp(v["work_dir"])
    if work and work.exists() and db.inside_data(work):
        freed += worker.dir_size(work)
        shutil.rmtree(work, ignore_errors=True)
    return freed


def _busy(video_id: int) -> bool:
    t = worker.state.get("task")
    if t and (t.get("video_id") == video_id or
              (t.get("clip_id") and db.q1("SELECT id FROM clips WHERE id = ? AND video_id = ?", (t["clip_id"], video_id)))):
        return True
    v = db.q1("SELECT status FROM videos WHERE id = ?", (video_id,))
    return bool(v and v["status"] == "processing")


# --------------------------------------------------------------------------- status & settings


def _ollama_models(host: str) -> list[str] | None:
    try:
        with urllib.request.urlopen(f"{host.rstrip('/')}/api/tags", timeout=0.5) as r:
            return [m["name"] for m in json.loads(r.read())["models"]]
    except Exception:
        return None


@app.get("/api/status")
def status():
    s = db.get_settings()
    queued = db.q1("SELECT COUNT(*) AS n FROM tasks WHERE status IN ('pending', 'running')")["n"]
    return {
        "claude": bool(claude_exe()),
        "claude_signed_in": claude_signed_in(),
        "ollama_models": _ollama_models(s["ollama_host"]),
        "busy": worker.state["busy"],
        "queued": queued,
        "data_dir": str(db.DATA_DIR),
        "data_bytes": worker.dir_size(db.DATA_DIR),
    }


@app.post("/api/claude/login")
def claude_login():
    try:
        open_claude_login()
    except (RuntimeError, OSError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/settings")
def get_settings():
    return db.get_settings()


@app.put("/api/settings")
def put_settings(values: dict):
    return db.set_settings(values)


# --------------------------------------------------------------------------- videos


class NewVideos(BaseModel):
    urls: list[str]
    options: dict = {}


def _clean_options(o: dict) -> dict:
    keep = {"clips", "min_len", "max_len", "layout", "banner", "from", "to", "context", "picker"}
    return {k: v for k, v in o.items() if k in keep and v not in (None, "")}


@app.get("/api/videos")
def list_videos():
    return [_video_out(v) for v in db.q("SELECT * FROM videos ORDER BY id DESC")]


@app.post("/api/videos")
def add_videos(body: NewVideos):
    urls = [u.strip() for u in body.urls if u.strip()]
    bad = [u for u in urls if not is_url(u)]
    if bad:
        raise HTTPException(400, f"not a link: {bad[0]}")
    if not urls:
        raise HTTPException(400, "paste at least one link")
    opts = json.dumps(_clean_options(body.options))
    ids = []
    for u in urls:
        vid = db.ex("INSERT INTO videos(source, kind, title, status, options, created_at) VALUES(?, 'url', ?, 'queued', ?, ?)",
                    (u, u, opts, db.now()))
        db.enqueue("process_video", video_id=vid)
        ids.append(vid)
    return {"ids": ids}


@app.post("/api/upload")
def upload(file: UploadFile = File(...), options: str = Form("{}")):
    name = Path(file.filename or "upload.mp4").name
    if Path(name).suffix.lower() not in VIDEO_EXTS:
        raise HTTPException(400, f"not a video file: {name}")
    safe = re.sub(r"[^\w.\- ]+", "", name).replace(" ", "_") or "upload.mp4"
    dest = db.SOURCES_DIR / f"upload-{int(db.now())}-{safe}"
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f, length=8 * 1024 * 1024)
    vid = db.ex(
        "INSERT INTO videos(source, kind, title, status, source_path, options, created_at) VALUES(?, 'upload', ?, 'queued', ?, ?, ?)",
        (name, Path(name).stem, db.rel(dest), json.dumps(_clean_options(json.loads(options or "{}"))), db.now()))
    db.enqueue("process_video", video_id=vid)
    return {"id": vid}


@app.get("/api/videos/{video_id}")
def get_video(video_id: int):
    v = _get_video(video_id)
    # In the order they happen in the source video, first moment first.
    clips = db.q("SELECT * FROM clips WHERE video_id = ? ORDER BY start, n", (video_id,))
    return {**_video_out(v), "clips": [_clip_out(c) for c in clips]}


@app.post("/api/videos/{video_id}/retry")
def retry_video(video_id: int):
    v = _get_video(video_id)
    if v["status"] in ("queued", "processing"):
        raise HTTPException(409, "already in the queue")
    db.update("videos", video_id, status="queued", error=None, progress=0)
    db.enqueue("process_video", video_id=video_id)
    return {"ok": True}


@app.get("/api/videos/{video_id}/delete-preview")
def video_delete_preview(video_id: int):
    v = _get_video(video_id)
    clips = db.q("SELECT * FROM clips WHERE video_id = ?", (video_id,))
    st = _video_storage(v)
    return {"clips": len(clips), "bytes": st["source_bytes"] + st["work_bytes"], "busy": _busy(video_id)}


@app.delete("/api/videos/{video_id}")
def delete_video(video_id: int):
    v = _get_video(video_id)
    if _busy(video_id):
        raise HTTPException(409, "this video is being processed right now; wait for the current step to finish")
    freed = sum(worker.remove_clip_files(c) for c in db.q("SELECT * FROM clips WHERE video_id = ?", (video_id,)))
    freed += _remove_video_storage(v)
    db.ex("DELETE FROM clips WHERE video_id = ?", (video_id,))
    db.ex("DELETE FROM tasks WHERE video_id = ? AND status = 'pending'", (video_id,))
    db.ex("DELETE FROM videos WHERE id = ?", (video_id,))
    return {"freed_bytes": freed}


# --------------------------------------------------------------------------- clips


@app.get("/api/clips")
def list_clips(status: str | None = None, posted: str | None = None):
    sql = ("SELECT c.*, v.title AS video_title FROM clips c JOIN videos v ON v.id = c.video_id WHERE 1=1")
    args: list = []
    if status:
        sql += " AND c.status = ?"
        args.append(status)
    if posted == "1":
        sql += " AND c.posted_at IS NOT NULL"
    elif posted == "0":
        sql += " AND c.posted_at IS NULL"
    sql += " ORDER BY c.posted_at IS NOT NULL, c.id DESC"
    return [_clip_out(c) for c in db.q(sql, tuple(args))]


class ClipPatch(BaseModel):
    title: str | None = None
    cover_text: str | None = None
    caption: str | None = None
    start: float | None = None
    end: float | None = None
    layout: str | None = None
    banner: bool | None = None
    status: str | None = None
    posted: bool | None = None


@app.patch("/api/clips/{clip_id}")
def patch_clip(clip_id: int, body: ClipPatch):
    c = _get_clip(clip_id)
    v = _get_video(c["video_id"])
    fields: dict = {}
    if body.title is not None:
        fields["title"] = body.title.strip()[:120] or c["title"]
    if body.cover_text is not None:
        fields["cover_text"] = body.cover_text.strip()[:80]
    if body.caption is not None:
        fields["caption"] = body.caption.strip()[:2200]  # TikTok's caption limit
    if body.layout is not None:
        if body.layout not in ("auto", "track", "split", "fit"):
            raise HTTPException(400, "bad layout")
        fields["layout"] = body.layout
    if body.banner is not None:
        fields["banner"] = int(body.banner)
    if body.start is not None or body.end is not None:
        s = c["start"] if body.start is None else body.start
        e = c["end"] if body.end is None else body.end
        if s < 0 or e <= s or (v["duration"] and e > v["duration"]) or not (3 <= e - s <= 180):
            raise HTTPException(400, "clip must be 3-180 seconds long and inside the video")
        fields["start"], fields["end"] = round(s, 2), round(e, 2)
    if body.status is not None:
        if body.status not in ("new", "saved"):
            raise HTTPException(400, "bad status")
        fields["status"] = body.status
    if body.posted is not None:
        fields["posted_at"] = db.now() if body.posted else None

    rerender = any(k in fields and fields[k] != c[k] for k in ("cover_text", "start", "end", "layout", "banner"))
    db.update("clips", clip_id, **fields)
    if rerender:
        db.update("clips", clip_id, render="pending")
        db.enqueue("render_clip", video_id=c["video_id"], clip_id=clip_id)
    return {**_clip_out(_get_clip(clip_id)), "rerendering": rerender}


@app.post("/api/clips/{clip_id}/rerender")
def rerender_clip(clip_id: int):
    c = _get_clip(clip_id)
    db.update("clips", clip_id, render="pending")
    db.enqueue("render_clip", video_id=c["video_id"], clip_id=clip_id)
    return {"ok": True}


def _cleanup_after(c: dict) -> tuple[bool, dict]:
    """Would deleting clip c leave its video with no clips (so its source and work files go too)?"""
    v = _get_video(c["video_id"])
    others = db.q1("SELECT COUNT(*) AS n FROM clips WHERE video_id = ? AND id != ?", (v["id"], c["id"]))["n"]
    last = others == 0 and v["status"] in ("ready", "error")
    return last, v


@app.get("/api/clips/{clip_id}/delete-preview")
def clip_delete_preview(clip_id: int):
    c = _get_clip(clip_id)
    last, v = _cleanup_after(c)
    st = _video_storage(v) if last else {"source_bytes": 0, "work_bytes": 0}
    return {
        "clip_bytes": _clip_bytes(c),
        "removes_source": last,
        "source_bytes": st["source_bytes"],
        "work_bytes": max(0, st["work_bytes"] - _clip_bytes(c)) if last else 0,
        "video_title": v["title"],
        "busy": _busy(v["id"]) and c["render"] == "rendering",
    }


@app.delete("/api/clips/{clip_id}")
def delete_clip(clip_id: int):
    c = _get_clip(clip_id)
    if c["render"] == "rendering":
        raise HTTPException(409, "this clip is rendering right now; try again in a moment")
    if c["tiktok_status"] in ("queued", "uploading"):
        raise HTTPException(409, "this clip is being sent to TikTok right now; try again in a moment")
    last, v = _cleanup_after(c)
    freed = worker.remove_clip_files(c)
    db.ex("DELETE FROM tasks WHERE clip_id = ? AND status = 'pending'", (clip_id,))
    db.ex("DELETE FROM clips WHERE id = ?", (clip_id,))
    removed_source = False
    if last:
        freed += _remove_video_storage(v)
        db.ex("DELETE FROM videos WHERE id = ?", (v["id"],))
        removed_source = True
    return {"freed_bytes": freed, "removed_source": removed_source}


@app.get("/api/clips/{clip_id}/download")
def download_clip(clip_id: int, what: str = "video"):
    c = _get_clip(clip_id)
    p = db.absp(c["cover_path"] if what == "cover" else c["file_path"])
    if not p or not p.exists():
        raise HTTPException(404, "file not rendered yet")
    base = re.sub(r"[^\w\- ]+", "", c["title"]).strip() or "clip"
    return FileResponse(p, filename=f"{base}{' cover' if what == 'cover' else ''}{p.suffix}")


@app.post("/api/clips/{clip_id}/reveal")
def reveal_clip(clip_id: int):
    """Show the rendered clip in Explorer / Finder, selected, so it can be dragged into TikTok Studio."""
    import subprocess
    import sys

    c = _get_clip(clip_id)
    p = db.absp(c["file_path"])
    if not p or not p.exists() or not db.inside_data(p):
        raise HTTPException(404, "file not rendered yet")
    if sys.platform == "win32":
        subprocess.Popen(["explorer", f"/select,{p}"])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p.parent)])
    return {"ok": True}


# --------------------------------------------------------------------------- TikTok

_logins: dict[str, dict] = {}   # state -> pending sign-in (PKCE verifier etc.), kept in memory for 15 min
_tiktok_notice: dict = {}       # one-shot result of the last sign-in, shown on the Settings page


def _redirect_uri(request: Request) -> str:
    return f"http://127.0.0.1:{request.url.port or 8765}/tiktok/callback/"


@app.get("/api/tiktok")
def tiktok_status(request: Request):
    notice = dict(_tiktok_notice)
    _tiktok_notice.clear()
    return {**worker.account.public(), "redirect_uri": _redirect_uri(request), "notice": notice or None,
            "test_mode": tiktok.TEST_MODE}


class TikTokConfig(BaseModel):
    client_key: str
    client_secret: str = ""


@app.put("/api/tiktok/config")
def tiktok_config(body: TikTokConfig):
    key = body.client_key.strip()
    secret = body.client_secret.strip()
    if not key:
        raise HTTPException(400, "enter the client key")
    current = worker.account.load()
    if not secret and not current.get("client_secret"):
        raise HTTPException(400, "enter the client secret")
    if key != current.get("client_key"):
        worker.account.disconnect()  # tokens belong to the old app
    worker.account.update(client_key=key, client_secret=secret or current.get("client_secret"))
    return worker.account.public()


@app.get("/tiktok/connect")
def tiktok_connect(request: Request):
    d = worker.account.load()
    if not (d.get("client_key") and d.get("client_secret")):
        raise HTTPException(400, "add your TikTok app's client key and secret in Settings first")
    now = db.now()
    for s in [s for s, v in _logins.items() if now - v["created"] > 900]:
        _logins.pop(s, None)
    login = tiktok.new_login(d["client_key"], _redirect_uri(request))
    _logins[login["state"]] = login
    return RedirectResponse(login["url"], status_code=302)


@app.get("/tiktok/callback/")
@app.get("/tiktok/callback")
def tiktok_callback(state: str = "", code: str = "", error: str = "", error_description: str = "", scopes: str = ""):
    login = _logins.pop(state, None)
    if error:
        _tiktok_notice.update(ok=False, message=f"TikTok sign-in was cancelled or failed: {error_description or error}")
    elif not login or db.now() - login["created"] > 900:
        _tiktok_notice.update(ok=False, message="That sign-in link expired or didn't come from this app. Click Connect again.")
    else:
        try:
            worker.account.exchange(code, login["redirect_uri"], login["verifier"])
            granted = worker.account.load().get("scope") or scopes
            if "video.upload" not in granted:
                _tiktok_notice.update(ok=False, message="Connected, but TikTok didn't grant video upload permission "
                                      "(video.upload). Check the app's products and scopes, then connect again.")
            else:
                _tiktok_notice.update(ok=True, message="TikTok connected.")
        except tiktok.TikTokError as e:
            _tiktok_notice.update(ok=False, message=str(e))
    return RedirectResponse("/#/settings", status_code=302)


@app.post("/api/tiktok/disconnect")
def tiktok_disconnect():
    worker.account.disconnect()
    return worker.account.public()


@app.post("/api/clips/{clip_id}/tiktok")
def send_to_tiktok(clip_id: int):
    c = _get_clip(clip_id)
    if not worker.account.connected():
        raise HTTPException(400, "connect TikTok in Settings first")
    if c["render"] != "ready":
        raise HTTPException(400, "this clip isn't rendered yet")
    if c["tiktok_status"] in ("queued", "uploading", "processing"):
        raise HTTPException(409, "this clip is already on its way to TikTok")
    if len(worker.account.recent_sends()) >= tiktok.PENDING_LIMIT:
        raise HTTPException(429, f"TikTok allows {tiktok.PENDING_LIMIT} drafts per 24 hours, and you've sent that many. "
                                 "Post or delete some in the TikTok app, or try again later.")
    db.update("clips", clip_id, tiktok_status="queued", tiktok_error=None)
    db.enqueue("tiktok_upload", video_id=c["video_id"], clip_id=clip_id)
    return _clip_out(_get_clip(clip_id))


@app.post("/api/clips/{clip_id}/tiktok/check")
def check_tiktok(clip_id: int):
    c = _get_clip(clip_id)
    if not c["tiktok_publish_id"]:
        raise HTTPException(400, "this clip hasn't been sent to TikTok")
    try:
        worker.check_tiktok_status(clip_id)
    except tiktok.TikTokError as e:
        db.update("clips", clip_id, tiktok_status="error", tiktok_error=str(e))
    return _clip_out(_get_clip(clip_id))


# --------------------------------------------------------------------------- static

db.DATA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=db.DATA_DIR), name="media")
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
