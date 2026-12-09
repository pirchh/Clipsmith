# Clipsmith

Turn long videos (streams, podcasts, VODs) into vertical short-form clips for TikTok, YouTube
Shorts and Reels. Everything runs on your own computer: no watermark, no subscription to a clipping
service, no API key.

- **AI clip picking:** the whole transcript goes to Claude (through Claude Code on your Claude
  subscription) or to a local Ollama model. It picks the best moments and writes a title, cover text
  and a TikTok caption for each one.
- **Vertical framing:** face tracking keeps the speaker in frame, a split layout stacks a facecam
  over gameplay, or the video is fitted on a blurred background.
- **Word-by-word captions** burned into the video, plus a cover image with big block text.
- **A local website** to queue links, review and edit clips, and keep a library of saved clips.
- **Send to TikTok as a draft:** one click uploads a clip to your TikTok inbox; you add a sound
  and post it from the app.
- **Cleans up after itself:** deleting a clip deletes its files, and deleting the last clip of a
  video also deletes the downloaded source.

Works on **Windows** and **macOS** (Linux works for the command line).

> Only clip videos you own or have permission to use.

---

## Contents

1. [What you need](#1-what-you-need)
2. [Install](#2-install)
3. [Set up clip picking (Claude Code or Ollama)](#3-set-up-clip-picking)
4. [Start the website](#4-start-the-website)
5. [Make your first clips](#5-make-your-first-clips)
6. [Send clips to TikTok (optional)](#6-send-clips-to-tiktok-optional)
7. [Troubleshooting](#7-troubleshooting)
8. [Where your files live](#8-where-your-files-live)
9. [Command line](#command-line)
10. [How it works](#how-it-works)

---

## 1. What you need

| | Windows | Mac |
|---|---|---|
| OS | Windows 10 or 11 | macOS 13+ (Apple Silicon recommended) |
| Disk space | ~6 GB for the install (NVIDIA libraries) + room for videos | ~2 GB + room for videos |
| GPU | Optional. An NVIDIA card makes transcription and rendering much faster. | Apple Silicon uses the Apple GPU automatically. |
| Clip picking | A Claude Pro/Max subscription **or** a PC that can run a local model (Ollama) | same |

The installers take care of Python 3.12, all Python packages, ffmpeg and the JavaScript runtime
that YouTube downloads need. You do **not** need to install Python yourself.

## 2. Install

First get the code. Either click **Code → Download ZIP** on GitHub and unzip it, or:

```bash
git clone https://github.com/pirchh/Clipsmith.git
cd Clipsmith
```

### Windows

Double-click **`install.cmd`** in the folder (or run `.\install.cmd` from a terminal in the folder).

It installs Python 3.12 and Deno with `winget` if you don't have them, creates a `.venv` folder
and installs the packages. The first run downloads a few GB (the NVIDIA libraries for GPU
transcription), so give it a while. When the window says **Done.**, press a key to close it.

> `install.cmd` exists because Windows often blocks PowerShell scripts (`.ps1`) by default. It
> runs `install.ps1` once without changing your system's settings. If scripts are allowed on your
> PC, `.\install.ps1` works too.

### Mac

You need [Homebrew](https://brew.sh). Then, in Terminal, in the folder:

```bash
bash install.sh
```

It installs ffmpeg, Deno and Python 3.12 with Homebrew if they're missing, then creates `.venv`
and installs the packages.

## 3. Set up clip picking

Clipsmith needs something to read the transcript and pick the moments. Choose **one**:

### Option A: Claude Code (recommended, best picks)

Uses your existing Claude subscription (Pro or Max) through the Claude Code app. No API key and
no extra cost per clip.

1. Install Claude Code.

   Windows (PowerShell):
   ```powershell
   irm https://claude.ai/install.ps1 | iex
   ```
   Mac (Terminal):
   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```

2. Sign in. The easiest way is from the website: start it (next step), open **Settings**, and click
   **Sign in to Claude** under *Claude Code*. A window opens and takes you to your browser to sign in.
   Or open a **new** terminal and run `claude`, sign in, then type `/exit`.

3. In **Settings** the Claude Code badge turns green and says **Ready**.

The **Claude model** setting picks the model: `opus` gives the best picks, `sonnet` is faster
and uses less of your plan's limits.

### Option B: Ollama (free, fully offline)

Runs a model on your own GPU. Picks are noticeably weaker than Claude's, and you need a decent GPU
(about 12 GB of video memory for the default `qwen3:14b`).

Windows:
```powershell
winget install Ollama.Ollama
ollama pull qwen3:14b
```
Mac:
```bash
brew install ollama
ollama serve      # leave this running, or start the Ollama app
ollama pull qwen3:14b
```

Then on the website, in **Settings → Who picks the clips**, choose **Ollama** and click
**Save settings**.

## 4. Start the website

- **Windows:** double-click **`web.cmd`** (or run `.\web.cmd`).
- **Mac:** `./web.sh`

Your browser opens **http://127.0.0.1:8765**. The site is only reachable from your own computer,
not from your network or the internet. Keep the black terminal window open while you use it;
closing it (or pressing Ctrl+C in it) stops the site.

Want another port? `web.cmd --port 8800` (or `./web.sh --port 8800`). Don't want the browser to
open by itself? Add `--no-browser`.

## 5. Make your first clips

1. **Projects page:** paste one or more YouTube or Twitch links (one per line), or drop video
   files on the box, and click **Get clips**.
   - **Options** sets how many clips, their minimum and maximum length, the framing, a time range
     (only that part is downloaded) and *context for the picker*, e.g. "Valorant streamer, chaotic
     humour, audience is 16-24".
2. Videos run one at a time with live progress: **download → transcribe → pick → render**.
   A one-hour video takes roughly 5–10 minutes with an NVIDIA GPU.
3. **Review:** open the project. Clips are shown as vertical previews, best first. The number in
   the corner is the picker's score: its 0–100 guess at how well the clip would do (90+ means it
   would bet on it).
   - **Save** the good ones; they go to your Library.
   - **Edit** changes the title, cover text, TikTok caption, start/end time, framing or banner,
     then re-renders that clip.
4. **Library:** every saved clip from every video. Download the video or its cover image, copy the
   caption, send it to TikTok, mark it as posted, or delete it.
5. **Delete** always shows what will be removed and how much space that frees, and there's no
   undo. Deleting the last clip of a video also deletes the downloaded video and its transcript.

## 6. Send clips to TikTok (optional)

**Send to TikTok** on a Library clip uploads it to your TikTok **inbox as a draft**. You get a
notification in the TikTok app; tap it, add a sound, paste the caption (the 📋 button copies it)
and post. TikTok allows **5 drafts per 24 hours** per account.

Why drafts and not posting straight to your profile? TikTok only lets unaudited apps post as
*private* ("only me") videos, and it doesn't approve personal tools in its audit. Drafts work
right away and let you add trending sounds, which the API can't do.

TikTok requires every app that uploads to have its own developer app, so this is a one-time setup
of about 15 minutes. You use TikTok's **Sandbox**, which needs no review and no public website.

### 6.1 Create the developer app

1. Go to [developers.tiktok.com](https://developers.tiktok.com/) and click **Log in**. Sign in
   with the same method you use for TikTok (Google sign-in works).
2. Create an **organization** if asked (any name), then **Manage apps → Connect an app** /
   **Create app**. Choose app type **Other**.
3. Fill in **Basic information**:
   - **App icon:** a 1024×1024 PNG. You can use `assets/app-icon.png`, or run
     `python assets/make_icon.py` to make your own.
   - **App name:** anything, e.g. "Clipsmith Uploader".
   - **Category:** Entertainment.
   - **Description:** e.g. "Sends my own edited clips to my TikTok drafts so I can finish and post
     them in the TikTok app."
   - **Terms of Service URL** and **Privacy Policy URL:** TikTok wants an `https://` link for each.
     Templates are in `docs/terms.html` and `docs/privacy.html`; edit the app name and host them
     anywhere that gives you a public https link (for example GitHub Pages, or a GitHub Gist
     rendered through a site like htmlpreview).
   - **Platforms:** tick **Desktop** only. For the **Web/Desktop URL** use any page about your app,
     e.g. your hosted `docs/about.html` or this repository's GitHub page.

### 6.2 Switch to the Sandbox

At the top of the app page, switch from **Production** to **Sandbox** and create a sandbox (any
name). Everything below is done **inside the Sandbox**. The Sandbox has its **own client key and
secret**, shown at the top of its page; those are the ones you'll use.

### 6.3 Products and scopes

Under **Products → Add products**, add:

- **Login Kit.** On its **Desktop** tab, add this redirect URI exactly, including the final slash:
  ```
  http://127.0.0.1:8765/tiktok/callback/
  ```
  (If you run the site on another port, use that port. The exact address is also shown in the
  site's **Settings → TikTok → App keys and setup**.)
- **Content Posting API.** "Upload to TikTok" (drafts) is on by default, which is what Clipsmith
  uses. You can leave **Direct Post** off.

Don't add Share Kit or Webhooks; they aren't used (and Webhooks demands a URL).

Under **Scopes**, check that **user.info.basic** and **video.upload** are listed.

### 6.4 Add yourself as a test user

Under **Sandbox settings → Target Users**, click **Add account** and sign in with your TikTok
account. Only these accounts can connect to a Sandbox app. It can take up to an hour to become
active.

Click **Apply changes** (top right) to save.

### 6.5 Connect Clipsmith

1. On the website, open **Settings → TikTok → App keys and setup**.
2. Paste the Sandbox **Client key** and **Client secret** and click **Save keys**.
3. Click **Connect TikTok**, sign in, and approve.
4. Settings now shows **Connected as** with your TikTok name.

The keys and sign-in tokens are stored only in `data/tiktok.json` on your computer. Never share
or commit that file (it's already in `.gitignore`). TikTok keeps you signed in for 180 days of
inactivity; after that, click Connect TikTok again.

## 7. Troubleshooting

**"running scripts is disabled on this system" (Windows).** Use `install.cmd` and `web.cmd`
instead of the `.ps1` files. They run the same thing without changing your system settings.

**Settings says Claude Code "Not installed" but you installed it.** The installer puts `claude`
in `%USERPROFILE%\.local\bin`, and on some PCs that folder isn't on your PATH until you sign out
and back in. Clipsmith checks that folder itself, so restart the site (close the `web.cmd` window,
open it again). If it still says not installed, run the install command again.

**Settings says "Not signed in".** Click **Sign in to Claude**, or run `claude` in a new terminal
and sign in.

**YouTube says "Sign in to confirm you're not a bot".** Turn off any VPN (e.g. Cloudflare WARP)
and try again. On the command line you can also add `--cookies-from-browser firefox` (or
`chrome`, `edge`) to use your browser's YouTube login.

**Transcription is very slow.** Without an NVIDIA GPU (or Apple Silicon) Whisper runs on the CPU.
Use a smaller model: `--whisper-model small` on the command line.

**"Address already in use" when starting the site.** The site is already running in another
window, or another program uses port 8765. Close the other window, or start with `--port 8800`
(and use that port in TikTok's redirect URI).

**TikTok: "redirect_uri" error when connecting.** The redirect URI in Login Kit must match exactly:
`http://127.0.0.1:8765/tiktok/callback/` with the final slash, on the **Desktop** tab, in the
**Sandbox** (not Production). Click **Apply changes** after editing.

**TikTok: "unauthorized" or "not a target user".** Add your account under Sandbox → Target
Users, wait up to an hour, and make sure you pasted the **Sandbox** key and secret, not the
Production ones.

**TikTok: "spam risk" or "too many posts".** TikTok allows 5 pending drafts per 24 hours. Post
or delete some drafts in the TikTok app and try later.

## 8. Where your files live

Everything the website makes is in the `data/` folder inside the project:

| Path | What |
|---|---|
| `data/clipper.db` | the list of projects, clips and settings |
| `data/sources/` | downloaded videos |
| `data/work/<video>/` | transcript, picks and rendered clips for each video |
| `data/tiktok.json` | your TikTok app keys and sign-in tokens (**private**) |

Set the `CLIPPER_DATA` environment variable to keep data somewhere else (e.g. a bigger drive).
Nothing in `data/` is ever uploaded anywhere, except a clip you send to TikTok.

The face detection model (`models/`, a few hundred KB) downloads automatically on first use.

---

## Command line

```powershell
# local file
.venv\Scripts\python -m clipper "D:\vods\podcast_ep12.mp4"

# YouTube video or Twitch VOD (downloads with yt-dlp, up to 1080p)
.venv\Scripts\python -m clipper "https://www.twitch.tv/videos/123456789"

# only part of a long VOD (only that part is downloaded)
.venv\Scripts\python -m clipper "https://www.twitch.tv/videos/123456789" --from 1:00:00 --to 2:30:00

# fully local picker
.venv\Scripts\python -m clipper podcast.mp4 --picker ollama
```

Output goes to `out\<video name>\`:

| File | What |
|---|---|
| `clips\NN_title.mp4` | finished 1080x1920 clips |
| `clips.md` | titles, hooks, scores, source timestamps |
| `transcript.json` | Whisper transcript with word timestamps (cached) |
| `picks.json` | the chosen clips (cached; **edit it by hand** and re-run to re-render) |

Useful options:

| Option | Effect |
|---|---|
| `--clips 12` | how many clips (default 8) |
| `--min-len 15 --max-len 60` | clip length range in seconds |
| `--context "Valorant streamer, chaotic humour, audience is 16-24"` | steers what counts as a good clip |
| `--layout split --facecam 1400,700,480,340` | stream layout with your facecam box (x,y,w,h in source pixels) |
| `--layout track` / `fit` / `auto` | force a framing; `auto` (default) decides per clip |
| `--repick` | ask the picker again instead of using `picks.json` |
| `--pick-only` | stop after picking, so you can review/edit `picks.json` first |
| `--only 1,3` | re-render just those clips |
| `--no-captions`, `--encoder libx264` | no burned-in captions / CPU encoding instead of the GPU encoder |
| `--device cpu`, `--whisper-model small` | transcription without the GPU / a smaller model |
| `--cookies-from-browser firefox` | use your browser login for downloads (YouTube bot check) |

Only clip content you own or have permission to use.

## How it works

```
 file or URL
     │
     ▼
 1. source.py      yt-dlp: YouTube / Twitch VODs, clips, live-from-start; optional time range
     │             (local files pass straight through)
     ▼
 2. transcribe.py  faster-whisper large-v3-turbo on the GPU, word-level timestamps, VAD
     │             -> transcript.json  (cached)
     ▼
 3. picker.py      transcript -> short timestamped lines -> LLM picks clips (JSON schema)
     │               claude: `claude -p` headless, whole transcript in one pass
     │               ollama: local model, 15-min windows, merged
     │             then: snap cuts to word boundaries, trim to length, drop overlaps
     │             -> picks.json  (cached, hand-editable)
     ▼
 4. reframe.py     YuNet face detection sampled at 4 fps over each clip
     │             layout = track (follow the face, hard cuts, not pans) | split (facecam over
     │             gameplay) | fit (blurred background); auto picks from face size/position
     ▼
 5. captions.py    ASS subtitles: 1-3 word groups, current word highlighted and enlarged
     ▼
 6. render.py      one ffmpeg pass per clip: seek, crop/stack, scale, burn captions, NVENC
                   -> clips/NN_title.mp4, clips.md, clips.json
```

Every stage caches its output, so re-runs only redo what changed. To change the picks, edit
`picks.json` and run the same command again: only rendering happens.

## Roadmap

Ideas:

- **Active-speaker framing for 2-person podcasts:** speaker diarization (pyannote) or
  mouth-movement scoring to frame whoever is talking, or a stacked two-face layout.
- **Visual moments:** pass frames from candidate moments to the picker so gameplay-only hype
  without speech can be caught. Twitch chat replay activity spikes are also a strong signal.
- **Learn your taste:** keep the clips that did well and put them in the prompt as examples.
- **Watch folder / batch mode.**
