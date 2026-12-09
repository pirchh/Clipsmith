"""CLI:  python -m clipper <file-or-url> [options]

Examples
  python -m clipper "D:/vods/podcast_ep12.mp4"
  python -m clipper https://www.youtube.com/watch?v=XXXX --clips 10
  python -m clipper https://www.twitch.tv/videos/123456789 --from 1:00:00 --to 2:30:00 --layout split
  python -m clipper podcast.mp4 --picker ollama --model qwen3:14b
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import source
from .media import probe
from .picker import pick_clips
from .reframe import FaceDetector
from .render import render_clip, safe_name
from .transcribe import all_words, transcribe


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="clipper", description="Long video -> vertical short-form clips, locally.")
    p.add_argument("input", help="video file, or a YouTube / Twitch / other yt-dlp supported link")
    p.add_argument("--out", default="out", help="output root folder (default: out)")
    p.add_argument("--from", dest="t_from", help="only use the video from this time (e.g. 1:00:00)")
    p.add_argument("--to", dest="t_to", help="only use the video up to this time (e.g. 2:30:00)")
    p.add_argument("--cookies-from-browser", metavar="BROWSER",
                   help="use this browser's login cookies for downloads (firefox works best on Windows)")
    p.add_argument("--cookies", metavar="FILE", help="cookies.txt (Netscape format) for downloads")

    g = p.add_argument_group("picking")
    g.add_argument("--picker", choices=["claude", "ollama"], default="claude",
                   help="claude = Claude Code CLI on your subscription (default); ollama = local model")
    g.add_argument("--model", help="picker model (claude: opus/sonnet; ollama: e.g. qwen3:14b)")
    g.add_argument("--clips", type=int, default=8, help="max number of clips (default 8)")
    g.add_argument("--min-len", type=float, default=20, help="min clip seconds (default 20)")
    g.add_argument("--max-len", type=float, default=75, help="max clip seconds (default 75)")
    g.add_argument("--context", help="who the creator / audience is, what to look for")
    g.add_argument("--ollama-host", default="http://localhost:11434")
    g.add_argument("--repick", action="store_true", help="ignore cached picks.json and pick again")
    g.add_argument("--pick-only", action="store_true", help="stop after picking (edit picks.json, then rerun)")

    g = p.add_argument_group("video")
    g.add_argument("--layout", choices=["auto", "track", "split", "fit"], default="auto")
    g.add_argument("--facecam", help="split layout facecam box in source pixels: x,y,w,h")
    g.add_argument("--no-captions", action="store_true")
    g.add_argument("--banner", action="store_true", help="pin the block-text headline at the top of the video")
    g.add_argument("--no-cover", action="store_true", help="skip the cover image (thumbnail)")
    g.add_argument("--encoder", choices=["auto", "nvenc", "videotoolbox", "libx264"], default="auto",
                   help="auto = videotoolbox on Mac, nvenc (NVIDIA) elsewhere, falling back to libx264 (CPU)")
    g.add_argument("--only", help="render only these clip numbers, e.g. 1,3,4")

    g = p.add_argument_group("transcription")
    g.add_argument("--whisper-model", help="default: large-v3-turbo on GPU, small on CPU")
    g.add_argument("--device", choices=["auto", "cuda", "mlx", "cpu"], default="auto",
                   help="auto = Apple GPU (mlx) on Apple Silicon Macs, NVIDIA (cuda) if present, else CPU")
    g.add_argument("--language", help="force language code, e.g. en (default: auto-detect)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    out_root = Path(args.out)
    t_from, t_to = source.parse_time(args.t_from), source.parse_time(args.t_to)

    # 1. source
    if source.is_url(args.input):
        video = source.download(
            args.input, out_root / "_downloads", t_from, t_to,
            cookies_from_browser=args.cookies_from_browser, cookies_file=args.cookies,
        )
        t_from = t_to = None  # the download already contains only the requested range
    else:
        video = Path(args.input)
        if not video.exists():
            print(f"error: {video} not found", file=sys.stderr)
            return 2

    info = probe(video)
    print(f"[source] {video.name}: {info.width}x{info.height} @ {info.fps:.0f}fps, {info.duration / 60:.1f} min")
    if not info.has_audio:
        print("error: video has no audio track, nothing to transcribe", file=sys.stderr)
        return 2

    work = out_root / safe_name(video.stem, 80)
    work.mkdir(parents=True, exist_ok=True)

    # 2. transcript
    transcript = transcribe(video, work / "transcript.json", args.whisper_model, args.device, args.language)
    if t_from is not None or t_to is not None:
        lo, hi = t_from or 0, t_to or float("inf")
        transcript = {**transcript, "segments": [s for s in transcript["segments"] if s["start"] >= lo and s["end"] <= hi]}

    # 3. picks
    clips = pick_clips(
        transcript,
        work / "picks.json",
        backend=args.picker,
        model=args.model,
        n=args.clips,
        min_len=args.min_len,
        max_len=args.max_len,
        context=args.context,
        ollama_host=args.ollama_host,
        force=args.repick,
    )
    for i, c in enumerate(clips, 1):
        print(f"  {i:2d}. [{c.score:3d}] {c.start:8.1f}-{c.end:8.1f} ({c.duration:4.0f}s)  {c.title}")
    if args.pick_only or not clips:
        return 0

    # 4. render
    if args.encoder == "auto":
        args.encoder = "videotoolbox" if sys.platform == "darwin" else "nvenc"
    only = {int(x) for x in args.only.split(",")} if args.only else None
    facecam = tuple(int(v) for v in args.facecam.split(",")) if args.facecam else None
    detector = FaceDetector()
    words = all_words(transcript)
    results = []
    for i, c in enumerate(clips, 1):
        if only and i not in only:
            continue
        t0 = time.time()
        try:
            path, layout = render_clip(
                video, c, i, words, work / "clips", detector,
                layout=args.layout, facecam=facecam, captions=not args.no_captions,
                banner=args.banner, cover=not args.no_cover, encoder=args.encoder,
            )
        except RuntimeError as exc:
            if args.encoder in ("nvenc", "videotoolbox"):
                print(f"[render] {args.encoder} hardware encoding failed, falling back to libx264 (CPU)")
                args.encoder = "libx264"
                path, layout = render_clip(
                    video, c, i, words, work / "clips", detector,
                    layout=args.layout, facecam=facecam, captions=not args.no_captions,
                banner=args.banner, cover=not args.no_cover, encoder=args.encoder,
                )
            else:
                raise
        print(f"[render] {i:2d}/{len(clips)} {layout:5s} {time.time() - t0:5.1f}s -> {path}")
        results.append({"n": i, "file": str(path), "layout": layout, **c.__dict__})

    # merge with earlier renders so `--only` doesn't drop clips from the summary
    index_json = work / "clips.json"
    merged = {}
    if index_json.exists():
        merged = {r["n"]: r for r in json.loads(index_json.read_text(encoding="utf-8"))}
    merged.update({r["n"]: r for r in results})
    results = [merged[k] for k in sorted(merged) if Path(merged[k]["file"]).exists()]

    summary = work / "clips.md"
    lines = [f"# Clips from {video.name}\n"]
    for r in results:
        lines.append(
            f"## {r['n']:02d}. {r['title']}  (score {r['score']})\n"
            f"- File: `{Path(r['file']).name}`  ({r['end'] - r['start']:.0f}s, {r['layout']} layout)\n"
            f"- Source: {r['start']:.1f}s - {r['end']:.1f}s\n"
            f"- Cover text: {r.get('cover_text') or r['title'].upper()}\n"
            f"- Hook: {r['hook']}\n- Why: {r['reason']}\n"
            + (f"- Caption: {r['caption']}\n" if r.get("caption") else "")
        )
    summary.write_text("\n".join(lines), encoding="utf-8")
    index_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nDone: {len(results)} clips in {work / 'clips'}  (summary: {summary})")
    return 0


def cli() -> int:
    try:
        return main()
    except KeyboardInterrupt:
        print("\ninterrupted")
        return 130
    except RuntimeError as exc:
        print(f"\nerror: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(cli())
