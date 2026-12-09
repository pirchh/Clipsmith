"""Cover images: a strong frame from the clip with big block text on top (TikTok cover / Shorts thumbnail)."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .reframe import OUT_H, OUT_W

FONT_CANDIDATES = {
    "win32": ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/ariblk.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    "darwin": [
        "/System/Library/Fonts/Supplemental/Impact.ttf",
        "/System/Library/Fonts/Supplemental/Arial Black.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ],
    "linux": [
        "/usr/share/fonts/truetype/msttcorefonts/Impact.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
}

YELLOW = (255, 229, 0)
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)


def _font_path() -> str | None:
    key = "darwin" if sys.platform == "darwin" else "win32" if sys.platform == "win32" else "linux"
    return next((p for p in FONT_CANDIDATES[key] if Path(p).exists()), None)


def _font(size: int) -> ImageFont.FreeTypeFont:
    path = _font_path()
    return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if font.getlength(trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _fit(text: str, max_w: int, max_lines: int = 4, start: int = 150, min_size: int = 70):
    size = start
    while size > min_size:
        font = _font(size)
        lines = _wrap(text, font, max_w)
        if len(lines) <= max_lines and all(font.getlength(ln) <= max_w for ln in lines):
            return font, lines
        size -= 6
    font = _font(min_size)
    return font, _wrap(text, font, max_w)


def make_cover(frame_path: Path, text: str, out_path: Path, style: str = "box", y_center: float = 0.30) -> Path:
    """Draw block text on a 1080x1920 frame.

    style "box": each line on its own white block with black text (the classic clipper look),
                 last line highlighted yellow.
    style "outline": white text with a heavy black outline, last line yellow.
    """
    img = Image.open(frame_path).convert("RGB").resize((OUT_W, OUT_H))
    text = " ".join(text.upper().split())

    # darken the top so the text pops regardless of the frame
    shade = Image.new("L", (1, OUT_H))
    for yy in range(OUT_H):
        shade.putpixel((0, yy), int(150 * max(0.0, 1 - yy / (OUT_H * 0.6))))
    img.paste(Image.new("RGB", img.size, BLACK), (0, 0), shade.resize(img.size))

    font, lines = _fit(text, OUT_W - 160)
    ascent, descent = font.getmetrics()
    line_h = ascent + descent
    pad_x, pad_y, gap = 34, 14, 16
    block_h = len(lines) * (line_h + 2 * pad_y) + (len(lines) - 1) * gap
    y = int(OUT_H * y_center - block_h / 2)

    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for i, ln in enumerate(lines):
        w = font.getlength(ln)
        x = (OUT_W - w) / 2
        last = i == len(lines) - 1 and len(lines) > 1
        if style == "box":
            box = (x - pad_x, y, x + w + pad_x, y + line_h + 2 * pad_y)
            # drop shadow, then the block
            draw.rounded_rectangle([b + 10 for b in box], radius=18, fill=(0, 0, 0, 140))
            draw.rounded_rectangle(box, radius=18, fill=YELLOW if last else WHITE)
            draw.text((x, y + pad_y), ln, font=font, fill=BLACK)
        else:
            draw.text(
                (x, y + pad_y), ln, font=font, fill=YELLOW if last else WHITE,
                stroke_width=max(6, font.size // 12), stroke_fill=BLACK,
            )
        y += line_h + 2 * pad_y + gap

    shadow = layer.filter(ImageFilter.GaussianBlur(2)) if style == "outline" else None
    if shadow:
        img.paste(shadow, (4, 6), shadow)
    img.paste(layer, (0, 0), layer)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=92)
    return out_path
