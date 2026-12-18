"""Probe the shipped Playwright MCP server by starting its browser; exit 0 only when a page opens."""
import json
import os
import select
import signal
import subprocess
import sys
import time

DEADLINE = 45  # seconds; below the shipped `tools.check_timeout`, so this process cleans up before it would be killed


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    proc = subprocess.Popen(["npx", "--no-install", "@playwright/mcp@0.0.87", "--browser", "chromium", "--headless", "--isolated"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        def send(message):
            proc.stdin.write((json.dumps(message) + "\n").encode())
            proc.stdin.flush()

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "vataga", "version": "1"}}})
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "browser_navigate", "arguments": {"url": "about:blank"}}})
        end = time.monotonic() + DEADLINE
        buffer = b""
        while (left := end - time.monotonic()) > 0:
            if b"\n" not in buffer:
                if not select.select([proc.stdout], [], [], left)[0]:
                    break
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                buffer += chunk
                continue
            line, buffer = buffer.split(b"\n", 1)
            try:
                response = json.loads(line)
            except ValueError:
                continue
            if response.get("id") == 2:
                return 1 if "error" in response or response.get("result", {}).get("isError") else 0
        return 1
    except OSError:
        return 1
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            pass
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()


if __name__ == "__main__":
    sys.exit(main())
