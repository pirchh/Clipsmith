"""Start the local website:  python -m clipper.web  [--port 8765] [--no-browser]"""

from __future__ import annotations

import argparse
import threading
import webbrowser


def main() -> None:
    p = argparse.ArgumentParser(prog="clipper.web")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args()

    import uvicorn

    url = f"http://127.0.0.1:{args.port}"
    print(f"Clipsmith is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    # 127.0.0.1 only: the app is not reachable from other devices on your network.
    uvicorn.run("clipper.web.app:app", host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
