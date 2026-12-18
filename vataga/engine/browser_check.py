"""Probe the shipped Playwright MCP server by starting its browser."""
import json
import subprocess
import sys


def main():
    proc = subprocess.Popen(["npx", "--no-install", "@playwright/mcp@0.0.87", "--browser", "chromium", "--headless", "--isolated"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        def send(message):
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "vataga", "version": "1"}}})
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "browser_navigate", "arguments": {"url": "about:blank"}}})
        for line in proc.stdout:
            response = json.loads(line)
            if response.get("id") == 2:
                return 1 if "error" in response or response.get("result", {}).get("isError") else 0
        return 1
    finally:
        proc.terminate()
        proc.wait()


if __name__ == "__main__":
    sys.exit(main())
