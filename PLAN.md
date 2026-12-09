# Clipsmith: plan for the local website

Stage 1 (done): the `clipper` command-line pipeline works on real videos.
Stage 2 (built): a local website on top of it (`web.ps1` / `web.sh`). Stage 3 (next): send clips to TikTok.

## Requirements

- Runs **locally** on Windows and **macOS**: one install command each (`install.ps1`, `install.sh`),
  then one command to start the site, which opens in the browser at `http://localhost:<port>`.
- Similar workflow and dark card-grid feel to Opus Clip, with **our own name and branding**.
- **Queue**: paste many YouTube / Twitch links (or drop files); jobs run one at a time (GPU-bound),
  with live progress per stage (download -> transcribe -> pick -> render).
- **Review**: grid of vertical previews per video with score, title, hook. Per clip: play, edit title,
  nudge start/end, change layout, re-render, **Save** or **Discard**.
- **Library**: saved clips across all videos, filter by source / posted / not posted.
- **Post**: send a saved clip to TikTok (see below); mark it posted.
- **Delete ("I don't need this anymore")** on any clip, posted or not:
  - deletes the clip's files (mp4, captions, thumbnail) from disk and its database row;
  - when the **last clip of a source video** is deleted (or discarded), also delete that video's
    **source file** (downloaded or copied in) and its work folder (transcript, picks).
  - Discarded clips count as deleted for this rule. A video with clips still to review is never cleaned up.
  - Show what will be removed and how much space it frees before deleting; no undo.

## Architecture

```
browser UI (localhost)  <->  FastAPI server  <->  SQLite (videos, clips, jobs)
                                   |
                              job worker (1 at a time) -> clipper pipeline (existing modules)
                                   |
                              data/ folder: sources/, work/<video>/, clips/
```

- Server: FastAPI + Uvicorn (`clipper/web/app.py`); tasks in SQLite, one background worker thread
  (`clipper/web/worker.py`); the page polls for progress every 2 s.
- Frontend: plain HTML/CSS/JS in `clipper/web/static/`, no build step.
- As built, "discard" is the same as delete: removing a clip deletes its files right away.
- Storage: everything under one `data/` folder so deletes and disk usage are easy to reason about.
  Each clip row stores its file paths; each video row stores its source path and work dir.
- Pipeline modules stay usable from the command line.

## TikTok (stage 3, built), from TikTok's developer docs (checked 2026-12-09)

- Direct Post isn't usable: TikTok won't approve apps made for posting to your own account, and
  unapproved apps can only post privately. So clips go to the **inbox as drafts** instead
  (Content Posting API, `video.upload`), and you post them from the TikTok app.
- Sign-in uses **Login Kit for Desktop**: PKCE (hex SHA-256 challenge) and an
  `http://127.0.0.1:<port>/tiktok/callback/` redirect, so no https tunnel is needed.
  Code: `clipper/tiktok.py`; routes `/tiktok/connect` and `/tiktok/callback/`.
- Tokens: the access token lasts 2 hours and is refreshed automatically. The refresh token lasts
  180 days and changes on every refresh. Both are stored in `data/tiktok.json`.
- Upload: files up to 64 MB go in one request; larger files go in 32 MB parts, with the last part
  taking the remainder. Then the status is checked until `SEND_TO_USER_INBOX`.
- Limits: 5 pending drafts per 24 hours, 6 upload starts per minute, videos up to 10 minutes at
  23-60 fps.
- **Not yet checked against real TikTok** (only against a fake server that follows the docs):
  whether a Sandbox app with your account as a target user can use `video.upload`.

## Open items

- Active-speaker framing for two-person podcasts.
- Thumbnails, batch export, YouTube Shorts / Instagram later.
