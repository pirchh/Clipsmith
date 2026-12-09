"""Resolve the input: a local file, or a YouTube / Twitch (or any yt-dlp supported) link."""

from __future__ import annotations

import re
from pathlib import Path

from .media import ffmpeg_exe

URL_RE = re.compile(r"^https?://", re.I)


def is_url(s: str) -> bool:
    return bool(URL_RE.match(s))


def parse_time(s: str | None) -> float | None:
    """'1:02:03', '62:03', '3723' or '3723.5' -> seconds."""
    if not s:
        return None
    parts = [float(p) for p in s.split(":")]
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return secs


def _slug(text: str, max_len: int = 60) -> str:
    text = re.sub(r"[^\w\- ]+", "", text, flags=re.UNICODE).strip().replace(" ", "_")
    return (text[:max_len] or "video").strip("_")


def _auth_opts(cookies_from_browser: str | None, cookies_file: str | None) -> dict:
    """yt-dlp auth options. YouTube asks VPN / datacenter IPs to "sign in to confirm you're not a
    bot"; passing your browser's cookies (or a cookies.txt export) gets past it."""
    # YouTube needs a JS runtime to solve its player challenges; use deno or Node.js, whichever exists.
    opts: dict = {"js_runtimes": {"deno": {}, "node": {}}}
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)
    if cookies_file:
        opts["cookiefile"] = cookies_file
    return opts


BOT_CHECK_HINT = (
    "YouTube is asking to confirm you're not a bot. This usually means a VPN (e.g. Cloudflare WARP) "
    "is on: disconnect it and retry, or pass --cookies-from-browser firefox (or --cookies cookies.txt)."
)


def video_info(url: str, cookies_from_browser: str | None = None, cookies_file: str | None = None) -> dict:
    import yt_dlp
    from yt_dlp.utils import DownloadError

    opts = {
        "quiet": True, "skip_download": True, "noplaylist": True, "ffmpeg_location": ffmpeg_exe(),
        **_auth_opts(cookies_from_browser, cookies_file),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)
    except DownloadError as exc:
        if "not a bot" in str(exc):
            raise RuntimeError(BOT_CHECK_HINT) from None
        raise RuntimeError(f"could not read {url}: {exc}") from None


def download(url: str, downloads_dir: Path, *args, **kwargs) -> Path:
    """Download a video with yt-dlp; see download_with_info. Returns the local video path."""
    return download_with_info(url, downloads_dir, *args, **kwargs)[0]


def download_with_info(
    url: str,
    downloads_dir: Path,
    start: float | None = None,
    end: float | None = None,
    max_height: int = 1080,
    cookies_from_browser: str | None = None,
    cookies_file: str | None = None,
    progress=None,
    on_info=None,
) -> tuple[Path, dict]:
    """Download a video with yt-dlp (optionally only a time range). Returns (local path, yt-dlp info).
    `progress(fraction)` is called as the download advances.

    Works for YouTube videos/VODs, Twitch VODs and clips, and most other sites yt-dlp supports.
    Already-downloaded files are reused.
    """
    import yt_dlp
    from yt_dlp.utils import download_range_func

    info = video_info(url, cookies_from_browser, cookies_file)
    if on_info:
        on_info(info)
    name = f"{_slug(info.get('uploader') or info.get('extractor_key') or 'src')}-{_slug(info.get('title') or info['id'])}-{info['id']}"
    if start is not None or end is not None:
        name += f"-{int(start or 0)}-{int(end) if end else 'end'}"
    downloads_dir.mkdir(parents=True, exist_ok=True)
    out_path = downloads_dir / f"{name}.mp4"
    if out_path.exists():
        print(f"[download] using cached {out_path}")
        return out_path, info

    opts: dict = {
        "outtmpl": str(downloads_dir / f"{name}.%(ext)s"),
        # Prefer H.264: AV1/VP9 at the same resolution decode several times slower, and every clip
        # is decoded three times (face tracking, cover, render).
        "format": (
            f"bv*[height<={max_height}][vcodec^=avc1]+ba[ext=m4a]/"
            f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/"
            f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b"
        ),
        "merge_output_format": "mp4",
        "ffmpeg_location": ffmpeg_exe(),
        "noplaylist": True,
        "concurrent_fragment_downloads": 8,  # Twitch VODs are HLS: many small fragments
        **_auth_opts(cookies_from_browser, cookies_file),
    }
    if progress:
        def hook(d):
            if d.get("status") != "downloading":
                return
            if d.get("fragment_count"):
                progress(min(1.0, (d.get("fragment_index") or 0) / d["fragment_count"]))
            elif d.get("total_bytes") or d.get("total_bytes_estimate"):
                progress(min(1.0, d.get("downloaded_bytes", 0) / (d.get("total_bytes") or d["total_bytes_estimate"])))
        opts["progress_hooks"] = [hook]
        opts["noprogress"] = True
    if info.get("is_live"):
        opts["live_from_start"] = True
        print("[download] stream is live: downloading from the start until it ends (Ctrl+C to stop early)")
    if start is not None or end is not None:
        opts["download_ranges"] = download_range_func(None, [(start or 0, end or float("inf"))])
        opts["force_keyframes_at_cuts"] = True

    print(f"[download] {info.get('title')} ({info.get('extractor_key')})")
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])

    if not out_path.exists():
        # yt-dlp may have picked another container; find what it wrote
        matches = sorted(downloads_dir.glob(f"{glob_escape(name)}.*"))
        matches = [m for m in matches if m.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}]
        if not matches:
            raise RuntimeError(f"download finished but no video file found for {name}")
        return matches[0], info
    return out_path, info


def glob_escape(s: str) -> str:
    return re.sub(r"([\[\]\*\?])", r"[\1]", s)
