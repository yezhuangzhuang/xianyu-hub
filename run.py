"""启动入口：python run.py"""
import os
import sys
import threading
import time
import webbrowser

HOST = "127.0.0.1"
PORT = int(os.environ.get("XYHUB_PORT", "8765"))


def _open_browser():
    time.sleep(1.5)
    try:
        webbrowser.open(f"http://{HOST}:{PORT}")
    except Exception:
        pass


if __name__ == "__main__":
    if "--no-browser" not in sys.argv:
        threading.Thread(target=_open_browser, daemon=True).start()
    import uvicorn
    uvicorn.run("app.server:app", host=HOST, port=PORT, log_level="info")
