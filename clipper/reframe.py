"""Turn a 16:9 clip into 9:16: find faces, decide a layout, and build the ffmpeg crop filter.

Layouts
  track - a 9:16 window that follows the main face, cutting (not panning) between positions the
          way an editor would. Best for podcasts / IRL / just-chatting.
  split - stream layout: facecam on top, gameplay (centre of frame) below.
  fit   - whole frame, centred over a blurred, zoomed copy of itself. Safe fallback.
  auto  - picks one of the above from what the face detector sees.
"""

from __future__ import annotations

import statistics
import subprocess
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

OUT_W, OUT_H = 1080, 1920
SPLIT_TOP_H = 768  # facecam panel height in split layout; gameplay gets the rest

YUNET_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
    "face_detection_yunet_2023mar.onnx"
)
MODELS_DIR = Path(__file__).resolve().parent.parent / "models"


# --------------------------------------------------------------------------- detection


class FaceDetector:
    """OpenCV YuNet (downloaded once, ~230 KB); falls back to the bundled Haar cascade."""

    def __init__(self, det_width: int = 640):
        self.det_width = det_width
        self.yunet = None
        self.haar = None
        model = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
        try:
            if not model.exists():
                MODELS_DIR.mkdir(parents=True, exist_ok=True)
                print("[reframe] downloading YuNet face detector model (one time)")
                urllib.request.urlretrieve(YUNET_URL, model)
            self.yunet = cv2.FaceDetectorYN.create(str(model), "", (320, 320), 0.7, 0.3, 50)
        except Exception as exc:
            print(f"[reframe] YuNet unavailable ({exc}); using Haar cascade")
            self.haar = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")

    def detect(self, frame: np.ndarray) -> list[tuple[float, float, float, float]]:
        """Return faces as (x, y, w, h) in the frame's own pixel coordinates."""
        h, w = frame.shape[:2]
        scale = self.det_width / w if w > self.det_width else 1.0
        small = cv2.resize(frame, (int(w * scale), int(h * scale))) if scale != 1.0 else frame
        if self.yunet is not None:
            self.yunet.setInputSize((small.shape[1], small.shape[0]))
            _, faces = self.yunet.detect(small)
            boxes = [] if faces is None else [tuple(f[:4]) for f in faces]
        else:
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            boxes = [tuple(b) for b in self.haar.detectMultiScale(gray, 1.1, 5, minSize=(24, 24))]
        return [(x / scale, y / scale, bw / scale, bh / scale) for x, y, bw, bh in boxes]


@dataclass
class FaceTrack:
    width: int
    height: int
    samples: list[tuple[float, list[tuple[float, float, float, float]]]] = field(default_factory=list)

    @property
    def hit_rate(self) -> float:
        return sum(1 for _, f in self.samples if f) / max(1, len(self.samples))

    def main_faces(self) -> list[tuple[float, tuple[float, float, float, float]]]:
        return [(t, max(f, key=lambda b: b[2] * b[3])) for t, f in self.samples if f]


def track_faces(video: Path, start: float, end: float, detector: FaceDetector, sample_fps: float = 4.0) -> FaceTrack:
    """Detect faces a few times per second. ffmpeg decodes (multi-threaded) and hands over only the
    sampled frames, already downscaled, which is far faster than reading every frame in OpenCV."""
    from .media import ffmpeg_exe, probe

    info = probe(video)
    W, H = info.width, info.height
    sw = min(detector.det_width, W) // 2 * 2
    sh = int(round(H * sw / W)) // 2 * 2
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(video),
        "-vf", f"fps={sample_fps},scale={sw}:{sh}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
    ]
    track = FaceTrack(W, H)
    k = W / sw
    frame_bytes = sw * sh * 3
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        i = 0
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            faces = [(x * k, y * k, w * k, h * k) for x, y, w, h in detector.detect(frame)]
            track.samples.append((i / sample_fps, faces))
            i += 1
    return track


# --------------------------------------------------------------------------- layout decisions


def choose_layout(track: FaceTrack) -> str:
    if track.hit_rate < 0.3:
        return "fit"
    faces = [b for _, b in track.main_faces()]
    rel_h = statistics.median(b[3] / track.height for b in faces)
    cx = [(b[0] + b[2] / 2) / track.width for b in faces]
    cy = [(b[1] + b[3] / 2) / track.height for b in faces]
    spread = max(statistics.pstdev(cx), statistics.pstdev(cy))
    # A small face that stays put, away from the centre = a facecam overlay on a stream.
    off_centre = abs(statistics.median(cx) - 0.5) > 0.2 or abs(statistics.median(cy) - 0.5) > 0.2
    if rel_h < 0.16 and spread < 0.05 and off_centre:
        return "split"
    return "track"


def _crop_w(track: FaceTrack) -> int:
    cw = int(track.height * OUT_W / OUT_H) // 2 * 2
    return min(cw, track.width // 2 * 2)


def track_shots(track: FaceTrack, min_shot: float = 1.0, confirm: float = 0.5) -> list[tuple[float, int]]:
    """Piecewise-constant crop x positions: [(t_from, x)]. Holds the shot until the subject has
    clearly moved for `confirm` seconds and the current shot is at least `min_shot` long."""
    cw = _crop_w(track)
    max_x = track.width - cw

    def x_for(face):
        x, _, w, _ = face
        return int(min(max_x, max(0, x + w / 2 - cw / 2)))

    shots: list[tuple[float, int]] = []
    current = None
    last_cut = 0.0
    pending: list[tuple[float, int]] = []
    deadzone = cw * 0.18

    for t, faces in track.samples:
        if not faces:
            pending.clear()
            continue
        if current is None:
            # prefer the largest face; stay on it unless another is clearly bigger
            current = x_for(max(faces, key=lambda b: b[2] * b[3]))
            shots.append((0.0, current))
            continue
        biggest = max(faces, key=lambda b: b[2] * b[3])
        # stick with a face near the current window if it's nearly as big as the biggest one
        near = [f for f in faces if abs(x_for(f) - current) < deadzone and f[2] * f[3] >= 0.6 * biggest[2] * biggest[3]]
        target = current if near else x_for(biggest)
        if abs(target - current) < deadzone:
            pending.clear()
            continue
        pending.append((t, target))
        if pending[-1][0] - pending[0][0] >= confirm and t - last_cut >= min_shot:
            new_x = int(statistics.median(x for _, x in pending))
            cut_t = pending[0][0]
            shots.append((cut_t, new_x))
            current, last_cut = new_x, cut_t
            pending.clear()

    if not shots:
        shots = [(0.0, max_x // 2)]
    return shots


def _facecam_box(track: FaceTrack) -> tuple[int, int, int, int]:
    faces = [b for _, b in track.main_faces()]
    fx = statistics.median(b[0] + b[2] / 2 for b in faces)
    fy = statistics.median(b[1] + b[3] / 2 for b in faces)
    fh = statistics.median(b[3] for b in faces)
    aspect = OUT_W / SPLIT_TOP_H
    bh = min(track.height, fh * 3.2)
    bw = min(track.width, bh * aspect)
    bh = bw / aspect
    x = min(track.width - bw, max(0, fx - bw / 2))
    y = min(track.height - bh, max(0, fy - bh / 2.4))
    return int(x) // 2 * 2, int(y) // 2 * 2, int(bw) // 2 * 2, int(bh) // 2 * 2


# --------------------------------------------------------------------------- ffmpeg filters


def _piecewise(shots: list[tuple[float, int]]) -> str:
    expr = str(shots[-1][1])
    for (t_next, _), (_, x) in zip(reversed(shots[1:]), reversed(shots[:-1])):
        expr = f"if(lt(t,{t_next:.2f}),{x},{expr})"
    return expr


def build_filter(layout: str, track: FaceTrack, facecam: tuple[int, int, int, int] | None = None) -> tuple[str, str]:
    """Return (filter_complex graph ending in [v], caption y-position)."""
    W, H = track.width, track.height
    fit = (
        f"[0:v]split[a][b];"
        f"[a]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},boxblur=25:3[bg];"
        f"[b]scale={OUT_W}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]"
    )
    if layout == "fit":
        return fit, "1450"

    if layout == "track":
        cw = _crop_w(track)
        x = _piecewise(track_shots(track))
        return f"[0:v]crop={cw}:{H}:'{x}':0,scale={OUT_W}:{OUT_H},setsar=1[v]", "1350"

    if layout == "split":
        if facecam is None:
            if not track.main_faces():
                return fit, "1450"
            facecam = _facecam_box(track)
        fx, fy, fw, fh = facecam
        bot_h = OUT_H - SPLIT_TOP_H
        gw = int(H * OUT_W / bot_h) // 2 * 2
        gw = min(gw, W // 2 * 2)
        gx = (W - gw) // 2
        return (
            f"[0:v]split[a][b];"
            f"[a]crop={fw}:{fh}:{fx}:{fy},scale={OUT_W}:{SPLIT_TOP_H}:force_original_aspect_ratio=increase,"
            f"crop={OUT_W}:{SPLIT_TOP_H}[top];"
            f"[b]crop={gw}:{H}:{gx}:0,scale={OUT_W}:{bot_h}:force_original_aspect_ratio=increase,"
            f"crop={OUT_W}:{bot_h}[bot];"
            f"[top][bot]vstack,setsar=1[v]",
            str(SPLIT_TOP_H),
        )
    raise ValueError(f"unknown layout {layout!r}")
