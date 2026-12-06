"""Start the app:  python -m app [--port 8765] [--no-browser]"""
import argparse
import os
import threading
import webbrowser

import uvicorn


def main():
    ap = argparse.ArgumentParser(description="My AI - local assistant")
    ap.add_argument("--host", default=os.environ.get("MYAI_HOST", "127.0.0.1"),
                    help="Interface to bind. Default 127.0.0.1 (this computer only).")
    ap.add_argument("--port", type=int, default=int(os.environ.get("MYAI_PORT", "8765")))
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"WARNING: binding to {a.host} exposes your chats to other devices on the network. "
              f"Also set MYAI_ALLOWED_HOSTS to the hostname you'll use.")
    url = f"http://127.0.0.1:{a.port}"
    print(f"My AI is running at {url}  (Ctrl+C to stop)")
    if not a.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run("app.server:create_app", factory=True, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
