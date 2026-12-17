"""The shipped browser MCP server masks the live-check secrets: a local page holds a synthetic secret in its text, the model
side (`browser_navigate` over stdio) and the snapshot file see the mask, never the raw value.

Skipped, naming the prerequisite, without `npx`, or when the shipped `check` says the server is not in the npx cache
(`vataga engine tools install` fills it) or its Chromium is missing.

Run: `python -m pytest -q tests/live/test_browser_secrets.py`
"""
import json
import queue
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from vataga import shipped
from vataga.engine import settings, tools

SECRET = "syn-s3cret-7Hq2"


def shipped_loaded(tmp_path):
    return settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)


def prerequisite(tmp_path):
    """The named missing prerequisite, or None."""
    if shutil.which("npx") is None:
        return "no npx on PATH"
    loaded = shipped_loaded(tmp_path)
    if not tools.ready(loaded, "claude", "browser", 0.0, tmp_path / "state"):
        return "the shipped browser server is not in the npx cache or its check failed: run `vataga engine tools install`"
    return None


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        body = f"<!doctype html><title>t</title><body><p id=pw>password: {SECRET}</p></body>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Rpc:
    """Newline-delimited JSON-RPC over the server's stdio."""

    def __init__(self, argv, cwd):
        self.proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.lines, self.next = queue.Queue(), 0
        threading.Thread(target=lambda: [self.lines.put(line) for line in self.proc.stdout], daemon=True).start()

    def send(self, method, params=None, notify=False):
        message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.next += 1
            message["id"] = self.next
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        while not notify:
            answer = json.loads(self.lines.get(timeout=120))
            if answer.get("id") == message["id"]:
                return answer

    def close(self):
        self.proc.kill()
        self.proc.wait()


def test_browser_secret_masked(tmp_path):
    missing = prerequisite(tmp_path)
    if missing:
        pytest.skip(missing)
    loaded = shipped_loaded(tmp_path)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    secrets = run_dir / "browser.secrets"
    secrets.write_text(f"PASSWORD={SECRET}\n")
    secrets.chmod(0o600)
    words = {"{folder}": str(tmp_path), "{run_dir}": str(run_dir), "{secrets_file}": str(secrets)}
    argv = []
    for word in tools.server(loaded, "claude", "browser"):
        for name, value in words.items():
            word = word.replace(name, value)
        argv.append(word)
    http = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    rpc = Rpc(argv, tmp_path)
    try:
        rpc.send("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}})
        rpc.send("notifications/initialized", notify=True)
        answer = rpc.send("tools/call", {"name": "browser_navigate", "arguments": {"url": f"http://127.0.0.1:{http.server_address[1]}/"}})
    finally:
        rpc.close()
        http.shutdown()
    text = json.dumps(answer)
    assert "result" in answer and not answer["result"].get("isError"), text
    assert SECRET not in text
    snapshots = sorted((run_dir / "browser").glob("*.yml"))
    assert snapshots, text
    held = "".join(path.read_text() for path in snapshots)
    assert "password" in held and "<secret>PASSWORD</secret>" in held
    for path in run_dir.rglob("*"):
        if path.is_file() and path != secrets:
            assert SECRET not in path.read_text(errors="replace"), path
