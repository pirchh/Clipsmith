"""Pick the clip-worthy moments from a transcript with an LLM.

Backends (no Anthropic API key needed for either):
  claude  - shells out to the Claude Code CLI in headless mode (`claude -p`), which runs on your
            Claude subscription login. Best judgment of what's funny / quotable / a good hook.
  ollama  - a local model served by Ollama (http://localhost:11434). Free and offline, weaker
            judgment, and long transcripts are judged in windows.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

from .transcribe import all_words

CLIP_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number", "description": "seconds; the start time of a transcript line"},
                    "end": {"type": "number", "description": "seconds; the end time of a transcript line"},
                    "title": {"type": "string", "description": "short punchy title for the upload, max 60 chars"},
                    "cover_text": {"type": "string", "description": "3-6 word ALL CAPS thumbnail text"},
                    "caption": {"type": "string", "description": "TikTok post caption: 1-2 short sentences, then 3-5 hashtags"},
                    "hook": {"type": "string", "description": "the opening words that grab attention"},
                    "reason": {"type": "string", "description": "one sentence: why this will perform"},
                    "score": {"type": "integer", "description": "0-100 predicted short-form performance"},
                },
                "required": ["start", "end", "title", "cover_text", "caption", "hook", "reason", "score"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["clips"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You are a senior short-form video editor who cuts long streams and podcasts into \
TikTok / YouTube Shorts / Reels clips. You are given a timestamped transcript. Each line is \
"[start-end] text" with times in seconds. Pick the moments most likely to perform as standalone \
vertical clips.

What makes a great clip:
- A hook in the first ~3 seconds: a bold claim, a question, a surprising line, conflict, or the \
start of a story. The clip must START on the hook, not on filler before it.
- Self-contained: a viewer with zero context understands it. No dangling "like I said earlier".
- A payoff: a punchline, a reveal, a strong opinion landing, an emotional peak, a useful insight.
- Energy: laughter, arguments, hot takes, hype moments, genuine reactions, relatable stories.
- For streams: big reactions, funny chat interactions, rage/hype moments, clutch plays the streamer \
narrates.
- Ends right after the payoff lands. Don't trail into the next topic.

Avoid: intros/outros, "starting soon", sponsor reads, ad breaks, housekeeping ("let me fix my mic"), \
long setup with no payoff, moments that depend on something only visible on screen and never said, \
dead air.

Rules:
- Every clip's start must be the start time of a transcript line and its end must be the end time \
of a transcript line (you may span multiple lines).
- Respect the duration limits given. Clips must not overlap.
- Score honestly: a 90+ is a clip you'd bet on going viral. Rank by score, best first.
- Titles are written for the upload: short, curiosity-driven, no clickbait lies, no hashtags.
- cover_text is the big block text on the thumbnail: 3-6 words, ALL CAPS, the most intriguing \
idea of the clip (e.g. "HE CRASHED INTO A HEDGE", "THE SNIPER ISN'T THE PROBLEM"). No emojis.
- caption is the text posted under the video on TikTok. Write it in the creator's voice: one or two short sentences (under 150 characters) that add curiosity or invite comments without repeating the title word for word, then 3-5 lowercase hashtags specific to the topic, community or game (at most one broad tag such as #fyp). At most one emoji. Don't claim things the clip doesn't show.
Return only the JSON object."""


@dataclass
class Clip:
    start: float
    end: float
    title: str
    hook: str
    reason: str
    score: int
    cover_text: str = ""
    caption: str = ""

    @property
    def headline(self) -> str:
        """Block text for covers / banners: cover_text, falling back to the title."""
        return (self.cover_text or self.title).upper()

    @property
    def duration(self) -> float:
        return self.end - self.start


# --------------------------------------------------------------------------- transcript formatting


def transcript_lines(transcript: dict, max_words: int = 22, gap: float = 0.8) -> list[dict]:
    """Re-split Whisper output into short lines (sentence ends / pauses) so the model has
    fine-grained timestamps to cut on."""
    lines: list[dict] = []
    cur: list[dict] = []

    def flush():
        if cur:
            lines.append(
                {"start": cur[0]["start"], "end": cur[-1]["end"], "text": "".join(w["word"] for w in cur).strip()}
            )
            cur.clear()

    prev_end = None
    for w in all_words(transcript):
        if cur and prev_end is not None and w["start"] - prev_end > gap:
            flush()
        cur.append(w)
        prev_end = w["end"]
        if w["word"].strip().endswith((".", "?", "!")) or len(cur) >= max_words:
            flush()
    flush()
    return lines


def format_lines(lines: list[dict]) -> str:
    return "\n".join(f"[{ln['start']:.1f}-{ln['end']:.1f}] {ln['text']}" for ln in lines)


def _user_prompt(lines_text: str, n: int, min_len: float, max_len: float, context: str | None) -> str:
    ctx = f"\nAbout this channel / video: {context}\n" if context else ""
    return (
        f"{ctx}\nPick up to {n} clips. Each clip must be between {min_len:.0f} and {max_len:.0f} seconds long "
        f"(sweet spot 25-60s). Fewer is fine if the material isn't there: never pad with weak clips.\n\n"
        f"<transcript>\n{lines_text}\n</transcript>"
    )


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        i, j = text.find("{"), text.rfind("}")
        if i != -1 and j != -1:
            text = text[i : j + 1]
    return json.loads(text)


# --------------------------------------------------------------------------- backends


def claude_exe() -> str | None:
    """The Claude Code CLI: on PATH, or where its installer puts it (~/.local/bin), which a program
    started before the install wouldn't have on its PATH yet."""
    exe = shutil.which("claude")
    if exe:
        return exe
    for name in ("claude.exe", "claude"):
        p = Path.home() / ".local" / "bin" / name
        if p.is_file():
            return str(p)
    return None


_login_cache: dict = {"at": 0.0, "value": None}


def claude_signed_in(max_age: float = 30.0) -> bool | None:
    """Whether Claude Code is signed in (`claude auth status`). None if it isn't installed or the
    check failed. Cached for max_age seconds, because the website asks every few seconds."""
    import time

    if _login_cache["value"] is False:
        max_age = min(max_age, 5.0)  # signed out: check often, so signing in shows up quickly
    if time.time() - _login_cache["at"] < max_age:
        return _login_cache["value"]
    exe, value = claude_exe(), None
    if exe:
        try:
            with tempfile.TemporaryDirectory() as neutral_cwd:
                res = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                                     errors="replace", cwd=neutral_cwd, timeout=20)
            value = bool(json.loads(res.stdout).get("loggedIn"))
        except (OSError, subprocess.SubprocessError, ValueError):
            value = None
    _login_cache.update(at=time.time(), value=value)
    return value


def open_claude_login() -> None:
    """Open Claude Code's sign-in (Claude subscription, not API billing) in a new terminal window."""
    import sys

    exe = claude_exe()
    if not exe:
        raise RuntimeError("Claude Code isn't installed.")
    cwd = Path(tempfile.gettempdir())
    if sys.platform == "win32":
        # cmd keeps the window open afterwards so any message stays readable
        subprocess.Popen(["cmd.exe", "/c", exe, "auth", "login", "--claudeai", "&", "pause"],
                         cwd=cwd, creationflags=subprocess.CREATE_NEW_CONSOLE)
    elif sys.platform == "darwin":
        script = f"tell application \"Terminal\" to do script \"'{exe}' auth login --claudeai\""
        subprocess.Popen(["osascript", "-e", script, "-e", 'tell application "Terminal" to activate'], cwd=cwd)
    else:
        raise RuntimeError(f"Open a terminal and run: {exe} auth login --claudeai")
    _login_cache["at"] = 0.0


def _pick_claude(prompt: str, model: str, workdir: Path) -> list[dict]:
    exe = claude_exe()
    if not exe:
        raise RuntimeError(
            "Claude Code CLI not found on PATH. Install it in PowerShell with:\n"
            "    irm https://claude.ai/install.ps1 | iex\n"
            "then run `claude` once to sign in with your Claude subscription. Or use --picker ollama."
        )
    workdir.mkdir(parents=True, exist_ok=True)
    sys_file = workdir / "picker_system_prompt.txt"
    sys_file.write_text(SYSTEM_PROMPT, encoding="utf-8")
    cmd = [
        exe,
        "-p",
        "--output-format", "json",
        "--model", model,
        "--tools", "",
        "--json-schema", json.dumps(CLIP_SCHEMA),
        "--system-prompt-file", str(sys_file),
        "--no-session-persistence",
    ]
    print(f"[pick] asking Claude Code ({model}) - this can take a minute or two for long videos")
    # Run from an empty temp dir so no project CLAUDE.md, hooks or MCP config get loaded.
    with tempfile.TemporaryDirectory() as neutral_cwd:
        res = subprocess.run(
            cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=neutral_cwd, timeout=1800,
        )
    out = res.stdout.strip()
    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        raise RuntimeError(f"Claude Code returned non-JSON (exit {res.returncode}):\n{out[-2000:]}\n{res.stderr[-2000:]}")
    if payload.get("is_error") or res.returncode != 0:
        raise RuntimeError(f"Claude Code error: {payload.get('result') or payload}")
    if isinstance(payload.get("structured_output"), dict):
        data = payload["structured_output"]
    else:
        data = _extract_json(payload.get("result", ""))
    cost = payload.get("total_cost_usd")
    if cost is not None:
        print(f"[pick] done (usage-equivalent cost ${cost:.3f}; on a subscription this counts against your limits)")
    return data.get("clips", [])


def _pick_ollama(prompt: str, model: str, host: str, num_ctx: int) -> list[dict]:
    body = {
        "model": model,
        "stream": False,
        "format": CLIP_SCHEMA,
        "options": {"num_ctx": num_ctx, "temperature": 0.4},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        f"{host.rstrip('/')}/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=1800) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not reach Ollama at {host} ({exc}). Install it (winget install Ollama.Ollama), "
            f"then `ollama pull {model}`."
        ) from exc
    if "error" in payload:
        raise RuntimeError(f"Ollama error: {payload['error']}")
    return _extract_json(payload["message"]["content"]).get("clips", [])


# --------------------------------------------------------------------------- post-processing


def _snap(c: dict, words: list[dict], min_len: float, max_len: float) -> Clip | None:
    """Move the cut points onto word boundaries with a little breathing room, and enforce length."""
    try:
        start, end = float(c["start"]), float(c["end"])
    except (KeyError, TypeError, ValueError):
        return None
    if end <= start or not words:
        return None

    # first word starting at/after (start - 0.5s)
    si = next((i for i, w in enumerate(words) if w["start"] >= start - 0.5), None)
    # last word ending at/before (end + 0.5s)
    ei = next((i for i in range(len(words) - 1, -1, -1) if words[i]["end"] <= end + 0.5), None)
    if si is None or ei is None or ei < si:
        return None

    # too long: walk the end back, then prefer a nearby sentence end so it doesn't stop mid-thought
    chosen_ei = ei
    while ei > si and words[ei]["end"] - words[si]["start"] > max_len:
        ei -= 1
    if words[ei]["end"] - words[si]["start"] > max_len:
        return None
    if ei != chosen_ei:
        for k in range(ei, si, -1):
            if words[ei]["end"] - words[k]["end"] > 6:
                break
            if words[k]["word"].strip().endswith((".", "?", "!")) and words[k]["end"] - words[si]["start"] >= min_len:
                ei = k
                break

    prev_end = words[si - 1]["end"] if si > 0 else 0.0
    next_start = words[ei + 1]["start"] if ei + 1 < len(words) else words[ei]["end"] + 1.0
    s = max(prev_end, words[si]["start"] - 0.15)
    e = min(next_start, words[ei]["end"] + 0.35)
    if e - s < min_len * 0.85:
        return None
    return Clip(
        start=round(s, 2),
        end=round(e, 2),
        title=str(c.get("title", "")).strip() or "clip",
        hook=str(c.get("hook", "")).strip(),
        reason=str(c.get("reason", "")).strip(),
        score=int(c.get("score", 0) or 0),
        cover_text=str(c.get("cover_text", "")).strip(),
        caption=str(c.get("caption", "")).strip(),
    )


def _dedupe(clips: list[Clip]) -> list[Clip]:
    kept: list[Clip] = []
    for c in sorted(clips, key=lambda c: c.score, reverse=True):
        if all(min(c.end, k.end) - max(c.start, k.start) <= 0.3 * min(c.duration, k.duration) for k in kept):
            kept.append(c)
    return kept


def _windows(lines: list[dict], window_s: float, overlap_s: float) -> list[list[dict]]:
    if not lines:
        return []
    out, t, last = [], lines[0]["start"], lines[-1]["end"]
    while t < last:
        win = [ln for ln in lines if ln["start"] >= t and ln["start"] < t + window_s]
        if win:
            out.append(win)
        t += window_s - overlap_s
    return out


def pick_clips(
    transcript: dict,
    picks_json: Path,
    backend: str = "claude",
    model: str | None = None,
    n: int = 8,
    min_len: float = 20,
    max_len: float = 75,
    context: str | None = None,
    ollama_host: str = "http://localhost:11434",
    force: bool = False,
) -> list[Clip]:
    if picks_json.exists() and not force:
        print(f"[pick] using cached {picks_json} (edit it by hand, or pass --repick)")
        known = set(Clip.__dataclass_fields__)
        return [Clip(**{k: v for k, v in c.items() if k in known})
                for c in json.loads(picks_json.read_text(encoding="utf-8"))]

    lines = transcript_lines(transcript)
    if not lines:
        raise RuntimeError("Transcript is empty: no speech found.")
    words = all_words(transcript)

    raw: list[dict] = []
    if backend == "claude":
        model = model or "opus"
        # Claude handles hours of transcript in one pass; split only very long inputs.
        chunks = [lines] if len(format_lines(lines)) < 600_000 else _windows(lines, 3 * 3600, 120)
        for i, chunk in enumerate(chunks):
            k = n if len(chunks) == 1 else max(3, n // len(chunks) + 2)
            raw += _pick_claude(_user_prompt(format_lines(chunk), k, min_len, max_len, context), model, picks_json.parent)
    elif backend == "ollama":
        model = model or "qwen3:14b"
        chunks = _windows(lines, 15 * 60, 90)
        per = max(2, min(5, n))
        for i, chunk in enumerate(chunks, 1):
            print(f"[pick] ollama {model}: window {i}/{len(chunks)}")
            raw += _pick_ollama(_user_prompt(format_lines(chunk), per, min_len, max_len, context), model, ollama_host, 16384)
    else:
        raise ValueError(f"unknown picker backend {backend!r}")

    clips = [c for c in (_snap(r, words, min_len, max_len) for r in raw) if c]
    clips = _dedupe(clips)[:n]
    clips.sort(key=lambda c: c.score, reverse=True)
    picks_json.parent.mkdir(parents=True, exist_ok=True)
    picks_json.write_text(json.dumps([asdict(c) for c in clips], ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[pick] {len(clips)} clips kept (from {len(raw)} suggestions) -> {picks_json}")
    return clips
