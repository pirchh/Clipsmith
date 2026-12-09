"""Background worker: runs one task at a time (the GPU is the bottleneck), in queue order."""

from __future__ import annotations

import json
import sys
import threading
import time
import traceback
from pathlib import Path

from .. import source, tiktok
from ..media import probe, run_ffmpeg
from ..picker import Clip, pick_clips
from ..render import render_clip
from ..transcribe import all_words, transcribe
from . import db

_detector = None
_encoder = "videotoolbox" if sys.platform == "darwin" else "nvenc"
state = {"busy": False, "task": None}
PIPELINE_TASKS = ("process_video", "render_clip")
TIKTOK_TASKS = ("tiktok_upload",)
account = tiktok.Account(db.TIKTOK_FILE)


def _face_detector():
    global _detector
    if _detector is None:
        from ..reframe import FaceDetector

        _detector = FaceDetector()
    return _detector


class _Progress:
    """Throttled progress writer for a video row."""

    def __init__(self, video_id: int, stage: str):
        self.video_id, self.stage, self.last = video_id, stage, 0.0
        db.update("videos", video_id, stage=stage, progress=0.0)

    def __call__(self, frac: float) -> None:
        t = time.time()
        if t - self.last > 0.5 or frac >= 1.0:
            self.last = t
            db.update("videos", self.video_id, progress=round(max(0.0, min(1.0, frac)), 3))


def _clip_from_row(c: dict) -> Clip:
    return Clip(start=c["start"], end=c["end"], title=c["title"], hook=c["hook"] or "", reason=c["reason"] or "",
                score=c["score"] or 0, cover_text=c["cover_text"] or "")


def _remove_clip_files(c: dict) -> int:
    freed = 0
    for key in ("file_path", "cover_path"):
        p = db.absp(c.get(key))
        if p and p.exists() and db.inside_data(p):
            freed += p.stat().st_size
            p.unlink()
            if key == "file_path":
                ass = p.with_suffix(".ass")
                if ass.exists():
                    freed += ass.stat().st_size
                    ass.unlink()
    return freed


def _render(c: dict, v: dict, words: list[dict]) -> None:
    global _encoder
    src = db.absp(v["source_path"])
    out_dir = db.absp(v["work_dir"]) / "clips"
    _remove_clip_files(c)
    db.update("clips", c["id"], render="rendering", error=None)
    kwargs = dict(layout=c["layout"] or "auto", captions=True, banner=bool(c["banner"]), cover=True)
    try:
        try:
            path, layout = render_clip(src, _clip_from_row(c), c["n"], words, out_dir, _face_detector(),
                                       encoder=_encoder, **kwargs)
        except RuntimeError:
            if _encoder == "libx264":
                raise
            print(f"[worker] {_encoder} failed; switching to libx264 (CPU) encoding")
            _encoder = "libx264"
            path, layout = render_clip(src, _clip_from_row(c), c["n"], words, out_dir, _face_detector(),
                                       encoder=_encoder, **kwargs)
    except Exception as exc:
        db.update("clips", c["id"], render="error", error=str(exc)[-500:])
        raise
    cover = path.with_name(path.stem + "_cover.jpg")
    db.update("clips", c["id"], render="ready", layout_used=layout, file_path=db.rel(path),
              cover_path=db.rel(cover) if cover.exists() else None)


def _words(v: dict) -> list[dict]:
    t = json.loads((db.absp(v["work_dir"]) / "transcript.json").read_text(encoding="utf-8"))
    return all_words(t)


def process_video(video_id: int) -> None:
    v = db.q1("SELECT * FROM videos WHERE id = ?", (video_id,))
    if not v:
        return
    opts = {**db.get_settings(), **json.loads(v["options"])}
    work = db.WORK_DIR / str(video_id)
    work.mkdir(parents=True, exist_ok=True)
    db.update("videos", video_id, status="processing", error=None, work_dir=db.rel(work))
    t_from, t_to = source.parse_time(opts.get("from")), source.parse_time(opts.get("to"))

    # 1. source
    src = db.absp(v["source_path"])
    if v["kind"] == "url" and not (src and src.exists()):
        prog = _Progress(video_id, "download")
        path, info = source.download_with_info(
            v["source"], db.SOURCES_DIR, t_from, t_to, progress=prog,
            on_info=lambda i: db.update("videos", video_id, title=i.get("title") or v["title"]),
        )
        db.update("videos", video_id, source_path=db.rel(path), title=info.get("title") or v["title"])
        src = path
        t_from = t_to = None  # the download already holds just the requested range
    elif v["kind"] == "url":
        t_from = t_to = None
    if not src or not src.exists():
        raise RuntimeError("source video file is missing")

    meta = probe(src)
    if not meta.has_audio:
        raise RuntimeError("this video has no audio track, so there is nothing to transcribe")
    thumb = work / "thumb.jpg"
    if not thumb.exists():
        run_ffmpeg(["-ss", f"{meta.duration * 0.1:.1f}", "-i", str(src), "-frames:v", "1",
                    "-vf", "scale=640:-2", "-q:v", "3", thumb.name], cwd=work)
    db.update("videos", video_id, duration=meta.duration, thumb_path=db.rel(thumb))

    # 2. transcript
    transcript = transcribe(src, work / "transcript.json", progress=_Progress(video_id, "transcribe"))
    if t_from is not None or t_to is not None:
        lo, hi = t_from or 0, t_to or float("inf")
        transcript = {**transcript, "segments": [s for s in transcript["segments"] if s["start"] >= lo and s["end"] <= hi]}

    # 3. picks (once; a retry after a render failure keeps the clips it already has)
    if not db.q1("SELECT id FROM clips WHERE video_id = ?", (video_id,)):
        _Progress(video_id, "pick")
        picker = opts.get("picker", "claude")
        clips = pick_clips(
            transcript, work / "picks.json", backend=picker,
            model=opts.get("claude_model") if picker == "claude" else opts.get("ollama_model"),
            n=int(opts.get("clips", 8)), min_len=float(opts.get("min_len", 20)), max_len=float(opts.get("max_len", 75)),
            context=opts.get("context") or None, ollama_host=opts.get("ollama_host", "http://localhost:11434"),
        )
        if not clips:
            raise RuntimeError("the picker found no clip-worthy moments in this video")
        for n, c in enumerate(clips, 1):
            db.ex(
                "INSERT INTO clips(video_id, n, start, end, title, cover_text, caption, hook, reason, score, layout, banner,"
                " created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (video_id, n, c.start, c.end, c.title, c.cover_text, c.caption, c.hook, c.reason, c.score,
                 opts.get("layout", "auto"), int(bool(opts.get("banner"))), db.now()),
            )

    # 4. render
    prog = _Progress(video_id, "render")
    todo = db.q("SELECT * FROM clips WHERE video_id = ? AND render != 'ready' ORDER BY n", (video_id,))
    words = all_words(transcript)
    v = db.q1("SELECT * FROM videos WHERE id = ?", (video_id,))
    failures = 0
    for i, c in enumerate(todo):
        prog(i / max(1, len(todo)))
        try:
            _render(c, v, words)
        except Exception:
            failures += 1
            traceback.print_exc()
    prog(1.0)
    db.update("videos", video_id, status="ready", stage=None,
              error=f"{failures} clip(s) failed to render" if failures else None)


def render_clip_task(clip_id: int) -> None:
    c = db.q1("SELECT * FROM clips WHERE id = ?", (clip_id,))
    if not c:
        return
    v = db.q1("SELECT * FROM videos WHERE id = ?", (c["video_id"],))
    _render(c, v, _words(v))


def tiktok_upload_task(clip_id: int) -> None:
    c = db.q1("SELECT * FROM clips WHERE id = ?", (clip_id,))
    if not c:
        return
    try:
        path = db.absp(c["file_path"])
        if c["render"] != "ready" or not path or not path.exists():
            raise tiktok.TikTokError("This clip isn't rendered yet.")
        meta = probe(path)
        tiktok.check_video(meta.width, meta.height, meta.fps, meta.duration)
        db.update("clips", clip_id, tiktok_status="uploading", tiktok_error=None, tiktok_publish_id=None)
        publish_id = tiktok.upload_to_inbox(account.token(), path)
        account.record_send()
        db.update("clips", clip_id, tiktok_status="processing", tiktok_publish_id=publish_id, tiktok_sent_at=db.now())
        check_tiktok_status(clip_id, wait=180)
    except Exception as exc:
        if not isinstance(exc, tiktok.TikTokError):
            traceback.print_exc()
        db.update("clips", clip_id, tiktok_status="error", tiktok_error=str(exc)[-500:])


def check_tiktok_status(clip_id: int, wait: float = 0) -> str | None:
    """Ask TikTok where an upload is; with wait > 0, keep asking (every 6 s) until it reaches the inbox."""
    deadline = time.time() + wait
    while True:
        c = db.q1("SELECT * FROM clips WHERE id = ?", (clip_id,))
        if not c or not c["tiktok_publish_id"]:
            return None
        data = tiktok.fetch_status(account.token(), c["tiktok_publish_id"])
        st = data.get("status")
        if st == "SEND_TO_USER_INBOX":
            db.update("clips", clip_id, tiktok_status="inbox", tiktok_error=None)
            return "inbox"
        if st == "PUBLISH_COMPLETE":
            db.update("clips", clip_id, tiktok_status="posted", tiktok_error=None, posted_at=c["posted_at"] or db.now())
            return "posted"
        if st == "FAILED":
            raise tiktok.TikTokError(f"TikTok couldn't process the video ({data.get('fail_reason') or 'no reason given'}).")
        if time.time() >= deadline:
            return "processing"
        time.sleep(6)  # status checks are limited to 30 a minute


def _run(task: dict) -> None:
    try:
        if task["kind"] == "process_video":
            process_video(task["video_id"])
        elif task["kind"] == "render_clip":
            render_clip_task(task["clip_id"])
        elif task["kind"] == "tiktok_upload":
            tiktok_upload_task(task["clip_id"])
        db.update("tasks", task["id"], status="done")
    except Exception as exc:
        traceback.print_exc()
        db.update("tasks", task["id"], status="error")
        if task["kind"] == "process_video" and db.q1("SELECT id FROM videos WHERE id = ?", (task["video_id"],)):
            msg = str(exc).replace("Or use --picker ollama.", "Or switch to Ollama in Settings.")
            db.update("videos", task["video_id"], status="error", error=msg[-800:])


def loop(stop: threading.Event) -> None:
    while not stop.is_set():
        task = db.next_task(PIPELINE_TASKS)
        if not task:
            stop.wait(1.0)
            continue
        state.update(busy=True, task=task)
        try:
            _run(task)
        finally:
            state.update(busy=False, task=None)


def tiktok_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        task = db.next_task(TIKTOK_TASKS)
        if not task:
            stop.wait(1.0)
            continue
        _run(task)


def start() -> threading.Event:
    db.recover_after_restart()
    stop = threading.Event()
    threading.Thread(target=loop, args=(stop,), daemon=True, name="clipper-worker").start()
    threading.Thread(target=tiktok_loop, args=(stop,), daemon=True, name="clipper-tiktok").start()
    return stop


def remove_clip_files(c: dict) -> int:
    return _remove_clip_files(c)


def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0
