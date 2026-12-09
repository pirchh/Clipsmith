"""Word-by-word "karaoke" captions as an ASS subtitle file (burned in by ffmpeg/libass)."""

from __future__ import annotations

from pathlib import Path

from .reframe import OUT_H, OUT_W

# ASS colours are &HAABBGGRR
WHITE = "&H00FFFFFF"
YELLOW = "&H0000E5FF"
BLACK = "&H00000000"


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(word: str) -> str:
    return word.strip().replace("{", "").replace("}", "").replace("\\", "")


def _groups(words: list[dict], max_words: int, max_chars: int, gap: float) -> list[list[dict]]:
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        text = " ".join(_clean(x["word"]) for x in cur + [w])
        if cur and (len(cur) >= max_words or len(text) > max_chars or w["start"] - cur[-1]["end"] > gap):
            groups.append(cur)
            cur = []
        cur.append(w)
        if _clean(w["word"]).endswith((".", "?", "!", ",")):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def write_ass(
    words: list[dict],
    clip_start: float,
    clip_end: float,
    out_path: Path,
    y: int = 1350,
    font: str = "Arial Black",
    size: int = 112,
    max_words: int = 3,
    words_on: bool = True,
    headline: str | None = None,
    headline_y: int = 300,
) -> Path:
    """Write captions for the words inside [clip_start, clip_end], timed relative to clip_start.
    With `headline`, also pin a block-text banner (black on white box) for the whole clip."""
    in_clip = [
        {**w, "start": w["start"] - clip_start, "end": w["end"] - clip_start}
        for w in words
        if w["end"] > clip_start and w["start"] < clip_end and _clean(w["word"])
    ]
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},{WHITE},{WHITE},{BLACK},&H80000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1
Style: Head,{font},86,{BLACK},{BLACK},{WHITE},{WHITE},-1,0,0,0,100,100,0,0,3,20,0,5,90,90,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    if headline:
        events.append(
            f"Dialogue: 1,{_ts(0)},{_ts(clip_end - clip_start)},Head,,0,0,0,,"
            f"{{\\pos({OUT_W // 2},{headline_y})}}{_clean(headline).upper()}"
        )
    groups = _groups(in_clip, max_words=max_words, max_chars=16, gap=0.6) if words_on else []
    for gi, g in enumerate(groups):
        next_start = groups[gi + 1][0]["start"] if gi + 1 < len(groups) else g[-1]["end"] + 0.4
        group_end = min(next_start, g[-1]["end"] + 0.4)
        tokens = [_clean(w["word"]).upper() for w in g]
        for wi, w in enumerate(g):
            w_start = w["start"]
            w_end = g[wi + 1]["start"] if wi + 1 < len(g) else group_end
            if w_end <= w_start:
                continue
            parts = []
            for k, tok in enumerate(tokens):
                if k == wi:
                    parts.append(f"{{\\c{YELLOW}\\fscx112\\fscy112}}{tok}{{\\c{WHITE}\\fscx100\\fscy100}}")
                else:
                    parts.append(tok)
            text = f"{{\\pos({OUT_W // 2},{y})}}" + " ".join(parts)
            events.append(f"Dialogue: 0,{_ts(w_start)},{_ts(w_end)},Cap,,0,0,0,,{text}")
    out_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_path
