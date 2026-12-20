"""A minimal Anthropic Messages API server for the Claude Code recordings and tests: scripted replies, recorded requests.

Never a real model or account: Claude Code is pointed here with `ANTHROPIC_BASE_URL` and a synthetic key.

    with FakeAnthropic([[text("hi")], [tool("Bash", {"command": "ls"})]]) as server:
        ...server.url, server.requests...

A script is a list of replies; a reply is a list of content blocks (`text(...)`, `tool(...)`). The main loop's requests
(those that carry tools) take the replies in order; once the script is used up they get `fallback`. Any other request (title
and summary side queries) gets a short text.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USAGE = {"input_tokens": 11, "output_tokens": 7, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 2}
_counter = [0]


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def tool(name: str, arguments: dict) -> dict:
    _counter[0] += 1
    return {"type": "tool_use", "id": f"toolu_fake{_counter[0]:04d}", "name": name, "input": arguments}


def _events(blocks: list[dict], model: str) -> list[tuple[str, dict]]:
    stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
    out = [("message_start", {"type": "message_start", "message": {
        "id": "msg_fake", "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {**USAGE, "output_tokens": 1}}})]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            out.append(("content_block_start", {"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}}))
            out.append(("content_block_delta", {"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": block["text"]}}))
        else:
            out.append(("content_block_start", {"type": "content_block_start", "index": index, "content_block": {
                "type": "tool_use", "id": block["id"], "name": block["name"], "input": {}}}))
            out.append(("content_block_delta", {"type": "content_block_delta", "index": index, "delta": {
                "type": "input_json_delta", "partial_json": json.dumps(block["input"])}}))
        out.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
    out.append(("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": USAGE["output_tokens"]}}))
    out.append(("message_stop", {"type": "message_stop"}))
    return out


class FakeAnthropic:
    def __init__(self, script=(), fallback=None, delay: float = 0.0, headers=None):
        self.script = list(script)
        self.fallback = fallback if fallback is not None else [text("done")]
        self.delay = delay              # seconds a main-loop reply waits before it is sent (an interrupt lands inside it)
        self.headers = dict(headers or {})      # added to every reply (the rate-limit headers)
        self.requests: list[dict] = []
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_POST(self):
                size = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(size) if size else b"{}"
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = {}
                owner._answer(self, body)

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("content-length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()

    def main_requests(self) -> list[dict]:
        return [r for r in self.requests if r.get("tools")]

    def _answer(self, handler, body: dict) -> None:
        if handler.path.split("?")[0].endswith("/count_tokens"):
            return self._json(handler, {"input_tokens": 10})
        main = bool(body.get("tools"))
        with self._lock:
            self.requests.append(body)
            blocks = (self.script.pop(0) if self.script else self.fallback) if main else [text("ok")]
        if main and self.delay:
            import time
            time.sleep(self.delay)
        model = body.get("model", "fake-model")
        if not body.get("stream"):
            return self._json(handler, {"id": "msg_fake", "type": "message", "role": "assistant", "model": model, "content": blocks,
                                        "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn",
                                        "stop_sequence": None, "usage": USAGE})
        payload = b"".join(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode() for name, data in _events(blocks, model))
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        for name, value in self.headers.items():
            handler.send_header(name, value)
        handler.send_header("content-length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    @staticmethod
    def _json(handler, value) -> None:
        payload = json.dumps(value).encode()
        handler.send_response(200)
        handler.send_header("content-type", "application/json")
        handler.send_header("content-length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)
