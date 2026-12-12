"""Serve the dashboard on a local port and open it in the default browser."""

import socket
import sys
import webbrowser
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend" / "src"))

if __name__ == "__main__":
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 8877))
        sock.listen()
        from trad.server import app

        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8877))
        print("http://127.0.0.1:8877   |   Ctrl+C to stop", flush=True)
        webbrowser.open("http://127.0.0.1:8877")
        server.run(sockets=[sock])
