"""Speech-to-text with word-level timestamps (faster-whisper, runs locally)."""

from __future__ import annotations

import json
import os
import platform
import sys
import time
from pathlib import Path


def _add_cuda_dll_dirs() -> None:
    """Make the cuBLAS/cuDNN DLLs from the nvidia-* pip wheels findable on Windows."""
    if os.name != "nt":
        return
    try:
        import nvidia  # namespace package from nvidia-cublas-cu12 / nvidia-cudnn-cu12
    except ImportError:
        return
    for base in getattr(nvidia, "__path__", []):
        for sub in ("cublas", "cudnn", "cuda_nvrtc"):
            bin_dir = Path(base) / sub / "bin"
            if bin_dir.is_dir():
                os.add_dll_directory(str(bin_dir))
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


def _cuda_available() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _mlx_available() -> bool:
    """Apple Silicon Mac with mlx-whisper installed: Whisper on the Apple GPU."""
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return False
    try:
        import mlx_whisper  # noqa: F401

        return True
    except ImportError:
        return False


def _run_mlx(video: Path, model_size: str, language: str | None) -> dict:
    import mlx_whisper
    from faster_whisper.audio import decode_audio  # PyAV decode, so no system ffmpeg needed

    repos = {
        "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
        "turbo": "mlx-community/whisper-large-v3-turbo",
        "large-v3": "mlx-community/whisper-large-v3-mlx",
        "medium": "mlx-community/whisper-medium-mlx",
        "small": "mlx-community/whisper-small-mlx",
        "base": "mlx-community/whisper-base-mlx",
        "tiny": "mlx-community/whisper-tiny-mlx",
    }
    repo = model_size if "/" in model_size else repos.get(model_size, f"mlx-community/whisper-{model_size}-mlx")
    print(f"[transcribe] whisper '{model_size}' on Apple GPU (mlx); no live progress, this takes a few minutes")
    t0 = time.time()
    audio = decode_audio(str(video), sampling_rate=16000)
    result = mlx_whisper.transcribe(audio, path_or_hf_repo=repo, word_timestamps=True, language=language)
    segments = [
        {
            "start": round(s["start"], 3),
            "end": round(s["end"], 3),
            "text": s["text"].strip(),
            "words": [
                {"start": round(w["start"], 3), "end": round(w["end"], 3), "word": w["word"]}
                for w in s.get("words", [])
            ],
        }
        for s in result["segments"]
    ]
    print(f"[transcribe] done in {time.time() - t0:.0f}s")
    return {"language": result.get("language"), "duration": len(audio) / 16000, "segments": segments}


def _run(video: Path, model_size: str, device: str, language: str | None, progress=None) -> dict:
    from faster_whisper import WhisperModel

    compute_type = "float16" if device == "cuda" else "int8"
    print(f"[transcribe] loading whisper '{model_size}' on {device} ({compute_type})")
    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    segments, info = model.transcribe(
        str(video),
        language=language,
        word_timestamps=True,
        vad_filter=True,
        beam_size=5,
    )
    total = info.duration or 1.0
    out_segments = []
    t0 = time.time()
    for seg in segments:
        words = [
            {"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word}
            for w in (seg.words or [])
        ]
        out_segments.append(
            {"start": round(seg.start, 3), "end": round(seg.end, 3), "text": seg.text.strip(), "words": words}
        )
        pct = min(100.0, 100.0 * seg.end / total)
        if progress:
            progress(pct / 100)
        sys.stdout.write(f"\r[transcribe] {pct:5.1f}%  ({time.time() - t0:5.0f}s elapsed)")
        sys.stdout.flush()
    sys.stdout.write("\n")
    return {"language": info.language, "duration": info.duration, "segments": out_segments}


def transcribe(
    video: Path,
    out_json: Path,
    model_size: str | None = None,
    device: str = "auto",
    language: str | None = None,
    progress=None,
) -> dict:
    """Transcribe once and cache to out_json. `progress(fraction)` is called as it advances."""
    if out_json.exists():
        print(f"[transcribe] using cached {out_json}")
        return json.loads(out_json.read_text(encoding="utf-8"))

    _add_cuda_dll_dirs()
    if device == "auto":
        device = "mlx" if _mlx_available() else "cuda" if _cuda_available() else "cpu"
    if model_size is None:
        model_size = "large-v3-turbo" if device in ("cuda", "mlx") else "small"

    try:
        data = _run_mlx(video, model_size, language) if device == "mlx" else _run(video, model_size, device, language, progress)
    except Exception as exc:
        gpu_error = any(k in str(exc).lower() for k in ("cuda", "cublas", "cudnn", "out of memory", "gpu"))
        if device != "cuda" or not gpu_error:
            raise
        print(f"\n[transcribe] GPU failed ({exc}); retrying on CPU. Use --device cpu to skip the GPU.")
        data = _run(video, "small" if model_size.startswith("large") else model_size, "cpu", language, progress)

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def all_words(transcript: dict) -> list[dict]:
    return [w for seg in transcript["segments"] for w in seg["words"]]
