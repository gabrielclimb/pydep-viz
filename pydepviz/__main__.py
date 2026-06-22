"""Launch the pydep-viz web app and open it in the browser."""

from __future__ import annotations

import argparse
import threading
import webbrowser

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(prog="pydepviz", description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8077)
    parser.add_argument("--no-browser", action="store_true", help="don't auto-open")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}/"
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    print(f"\n  pydep-viz → {url}\n")
    uvicorn.run("pydepviz.server:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
