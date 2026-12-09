"""Draws assets/app-icon.png (1024x1024): a vertical clip card with a play button and goat horns."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 4                      # supersample, then scale down for smooth edges
N = 1024 * S
OUT = Path(__file__).with_name("app-icon.png")

TOP, BOTTOM = (124, 58, 237), (34, 12, 84)     # violet gradient
HORN, HORN_DARK = (250, 204, 21), (202, 138, 4)
CARD, PLAY = (255, 255, 255), (124, 58, 237)


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def bezier(p0, p1, p2, t):
    return tuple((1 - t) ** 2 * a + 2 * (1 - t) * t * b + t ** 2 * c for a, b, c in zip(p0, p1, p2))


def horn(draw, base, ctrl, tip, w0, colour):
    """Tapered curved horn along a quadratic curve: width w0 at the base, a point at the tip."""
    left, right = [], []
    steps = 60
    for i in range(steps + 1):
        t = i / steps
        x, y = bezier(base, ctrl, tip, t)
        # tangent for the normal
        dx = 2 * (1 - t) * (ctrl[0] - base[0]) + 2 * t * (tip[0] - ctrl[0])
        dy = 2 * (1 - t) * (ctrl[1] - base[1]) + 2 * t * (tip[1] - ctrl[1])
        ln = (dx * dx + dy * dy) ** 0.5 or 1
        nx, ny = -dy / ln, dx / ln
        w = w0 * (1 - t) ** 0.8 / 2
        left.append((x + nx * w, y + ny * w))
        right.append((x - nx * w, y - ny * w))
    draw.polygon(left + right[::-1], fill=colour)


img = Image.new("RGB", (N, N))
px = ImageDraw.Draw(img)
for y in range(N):                                  # diagonal-ish vertical gradient
    px.line([(0, y), (N, y)], fill=lerp(TOP, BOTTOM, y / N))

# soft glow behind the card
glow = Image.new("L", (N, N), 0)
ImageDraw.Draw(glow).ellipse([N * 0.22, N * 0.26, N * 0.78, N * 0.9], fill=110)
glow = glow.filter(ImageFilter.GaussianBlur(N * 0.06))
img.paste(Image.new("RGB", (N, N), (167, 139, 250)), (0, 0), glow)

d = ImageDraw.Draw(img)
cw, ch = N * 0.40, N * 0.40 * 16 / 9 * 0.82          # 9:16-ish card, a little squat so horns fit
cx, cy = N / 2, N * 0.60
card = [cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2]

# horns sprout from the card's top corners and sweep up and outward
top = card[1]
for side in (-1, 1):
    base = (cx + side * cw * 0.26, top + N * 0.03)
    ctrl = (cx + side * cw * 0.30, top - N * 0.30)
    tip = (cx + side * cw * 1.02, top - N * 0.12)
    horn(d, (base[0] + side * N * 0.006, base[1] + N * 0.008), ctrl, (tip[0], tip[1] + N * 0.01),
         N * 0.115, HORN_DARK)                         # shadow layer
    horn(d, base, ctrl, tip, N * 0.10, HORN)

# card with a drop shadow
shadow = Image.new("L", (N, N), 0)
ImageDraw.Draw(shadow).rounded_rectangle([card[0], card[1] + N * 0.02, card[2], card[3] + N * 0.03],
                                         radius=N * 0.06, fill=140)
shadow = shadow.filter(ImageFilter.GaussianBlur(N * 0.025))
img.paste(Image.new("RGB", (N, N), (20, 6, 50)), (0, 0), shadow)
d = ImageDraw.Draw(img)
d.rounded_rectangle(card, radius=N * 0.06, fill=CARD)

# play triangle, optically centred
r = cw * 0.30
px0 = cx + r * 0.12
d.polygon([(px0 - r * 0.8, cy - r), (px0 - r * 0.8, cy + r), (px0 + r * 0.95, cy)], fill=PLAY)

# "clip" brackets: cut marks at the card's bottom corners
m, L, T = N * 0.035, N * 0.06, N * 0.016
for sx in (card[0] + m, card[2] - m):
    k = 1 if sx < cx else -1
    y0 = card[3] - m
    d.rectangle([min(sx, sx + k * L), y0 - T, max(sx, sx + k * L), y0], fill=PLAY)
    d.rectangle([min(sx, sx + k * T), y0 - L, max(sx, sx + k * T), y0], fill=PLAY)

img.resize((1024, 1024), Image.LANCZOS).save(OUT, optimize=True)
print(OUT, OUT.stat().st_size // 1024, "KB")
