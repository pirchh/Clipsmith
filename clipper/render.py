"""Cut, reframe and caption one clip with a single ffmpeg pass, plus a cover image."""

from __future__ import annotations

import re
from pathlib import Path

from .captions import write_ass
from .media import run_ffmpeg
from .picker import Clip
from .reframe import FaceDetector, FaceTrack, _crop_w, build_filter, choose_layout, track_faces, track_shots
from .thumbnail import make_cover


def safe_name(text: str, max_len: int = 50) -> str:
    text = re.sub(r"[^\w\- ]+", "", text).strip().replace(" ", "_")
    return text[:max_len].strip("_") or "clip"


def _cover_moment(track: FaceTrack, duration: float, layout: str) -> tuple[float, float]:
    """Pick (time into clip, vertical text position 0..1) for the cover: the biggest face in the
    middle of the clip, with the text placed away from it."""
    lo, hi = 0.1 * duration, 0.8 * duration
    shots = track_shots(track) if layout == "track" else None
    cw = _crop_w(track)

    def visible(t: float, f) -> bool:
        x, y, w, h = f
        if y < 0.04 * track.height or y + h > 0.9 * track.height:  # head cut off at the top / too low
            return False
        if shots is None:
            return True
        crop_x = [sx for st, sx in shots if st <= t][-1] if shots else 0
        return x >= crop_x + 0.05 * cw and x + w <= crop_x + 0.95 * cw  # whole face inside the 9:16 crop

    best = None
    for t, faces in track.samples:
        if lo <= t <= hi and faces:
            f = max(faces, key=lambda b: b[2] * b[3])
            if visible(t, f) and (best is None or f[2] * f[3] > best[1][2] * best[1][3]):
                best = (t, f)
    if best is None:
        return 0.35 * duration, 0.25
    t, (_, y, _, h) = best
    if layout == "split":
        return t, 0.62  # face is in the top panel; text goes over the gameplay
    if layout == "fit":
        return t, 0.22
    top, bottom = y / track.height, (y + h) / track.height
    # text block is ~0.2 of the frame tall: put it clear of the face, below it if there's room
    if bottom + 0.2 < 0.85:
        return t, bottom + 0.14
    return t, max(0.14, top - 0.14)


def render_clip(
    video: Path,
    clip: Clip,
    index: int,
    words: list[dict],
    out_dir: Path,
    detector: FaceDetector,
    layout: str = "auto",
    facecam: tuple[int, int, int, int] | None = None,
    captions: bool = True,
    banner: bool = False,
    cover: bool = True,
    encoder: str = "libx264",
) -> tuple[Path, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{index:02d}_{safe_name(clip.title)}"
    out_mp4 = out_dir / f"{stem}.mp4"
    src = str(video.resolve())

    track = track_faces(video, clip.start, clip.end, detector)
    chosen = layout
    if layout == "auto":
        chosen = "split" if facecam else choose_layout(track)
    graph, cap_y = build_filter(chosen, track, facecam)

    # Cover: grab the reframed frame (no captions) and draw block text on it.
    if cover:
        t, text_y = _cover_moment(track, clip.duration, chosen)
        raw = out_dir / f"{stem}_frame.jpg"
        # input seek to the clip start, output seek into it, so the crop timeline matches the clip
        run_ffmpeg(["-ss", f"{clip.start:.3f}", "-i", src, "-ss", f"{t:.3f}", "-filter_complex", graph,
                    "-map", "[v]", "-frames:v", "1", "-q:v", "2", raw.name], cwd=out_dir)
        make_cover(raw, clip.headline, out_dir / f"{stem}_cover.jpg", y_center=text_y)
        raw.unlink(missing_ok=True)

    if captions or banner:
        ass = write_ass(
            words, clip.start, clip.end, out_dir / f"{stem}.ass", y=int(cap_y), words_on=captions,
            headline=clip.headline if banner else None, headline_y=120 if chosen == "split" else 330,
        )
        # Relative filename + cwd=out_dir sidesteps Windows drive-letter escaping in the filter.
        assert graph.endswith("[v]")
        graph = graph[: -len("[v]")] + f"[vraw];[vraw]subtitles={ass.name}[v]"

    if encoder == "nvenc":
        venc = ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "21", "-b:v", "0"]
    elif encoder == "videotoolbox":  # Apple hardware encoder (Mac)
        venc = ["-c:v", "h264_videotoolbox", "-q:v", "65"]
    else:
        venc = ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]

    run_ffmpeg(
        [
            "-ss", f"{clip.start:.3f}",
            "-i", src,
            "-t", f"{clip.duration:.3f}",
            "-filter_complex", graph,
            "-map", "[v]",
            "-map", "0:a:0?",
            *venc,
            "-pix_fmt", "yuv420p",
            "-r", "30",
            "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart",
            out_mp4.name,
        ],
        cwd=out_dir,
    )
    return out_mp4, chosen
