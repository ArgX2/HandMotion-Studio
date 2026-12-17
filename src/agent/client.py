"""The running HandMotion server, seen from a separate process. Starts it when it is not up."""

import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / ".data"


class ApiError(Exception):
    pass


def explain(response):
    """The server's error as one readable line."""
    try:
        detail = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        return f"HTTP {response.status_code}"
    if isinstance(detail, dict) and "code" in detail:
        return f"{detail['code']}: {detail.get('message', '')} {detail.get('fix', '')}".strip()
    return str(detail)


class Api:
    def __init__(self, url=None):
        url = (url or os.environ.get("HANDMOTION_URL") or "http://127.0.0.1:8000").rstrip("/")
        if urlsplit(url).hostname not in ("127.0.0.1", "localhost"):
            raise ApiError("HANDMOTION_URL must point at this PC (127.0.0.1 or localhost)")
        self.url = url
        # Solving a long clip takes a while: no read timeout.
        self.http = httpx.Client(base_url=url + "/api", timeout=httpx.Timeout(None, connect=3), trust_env=False)

    def health(self):
        try:
            return self.http.get("/health", timeout=3).json()
        except (httpx.HTTPError, ValueError):
            return None

    def ensure(self):
        """A server of this folder is answering (the video files are read from its .data)."""
        info = self.health()
        if info is None:
            info = self.start()
        if Path(info["folder"]).resolve() != ROOT:
            raise ApiError(f"The server at {self.url} runs from {info['folder']}, not {ROOT}. Stop it, or set HANDMOTION_URL to another port.")
        if not info["ok"]:
            raise ApiError("hand.task is missing: run start.cmd once to finish the installation")
        return info

    def start(self):
        DATA.mkdir(exist_ok=True)
        port = urlsplit(self.url).port or 80
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        # stdin/stdout belong to the MCP protocol: the server must not inherit them.
        with (DATA / "server.log").open("ab") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "src.api.server:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT,
                env={**os.environ, "UVICORN_PORT": str(port), "HANDMOTION_OPEN": ""},
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                creationflags=flags,
            )
        for _ in range(120):
            if info := self.health():
                return info
            if process.poll() is not None:
                break
            time.sleep(0.5)
        raise ApiError(f"The HandMotion server did not start. See {DATA / 'server.log'}")

    def request(self, method, path, **kwargs):
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise ApiError(f"Cannot reach the HandMotion server at {self.url}: {e}") from e
        if not response.is_success:
            raise ApiError(explain(response))
        return response

    def get(self, path, **params):
        return self.request("GET", path, params=params).json()

    def post(self, path, body):
        return self.request("POST", path, json=body).json()

    def upload(self, path, file):
        with Path(file).open("rb") as stream:
            return self.request("POST", path, files={"file": (Path(file).name, stream)}).json()
