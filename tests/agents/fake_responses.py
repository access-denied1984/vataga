"""A minimal OpenAI Responses API server for the Codex tests: each POST /v1/responses answers the next scripted step.

A step is `{"text": str}` (a final message), `{"call": {"name": str, "arguments": dict}}` (a function call) or
`{"custom": {"name": str, "input": str}}` (a custom tool call, as `apply_patch`). `requests` keeps every request body.
"""
import itertools
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeResponses:
    def __init__(self, steps=(), repeat_last_text="done", key=None):
        self.steps, self.requests, self.fallback = list(steps), [], repeat_last_text
        self.key, self.auth = key, []      # with a `key`, a request without `Bearer <key>` is answered 401; `auth` keeps every header seen
        self._count, self._lock = itertools.count(1), threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                outer.auth.append(self.headers.get("authorization"))
                if outer.key is not None and self.headers.get("authorization") != f"Bearer {outer.key}":
                    self.rfile.read(int(self.headers.get("content-length", 0)))
                    self.send_response(401)
                    self.send_header("content-type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error": {"message": "invalid api key", "type": "invalid_request_error"}}')
                    return
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                with outer._lock:
                    outer.requests.append(body)
                    step = outer.steps.pop(0) if outer.steps else {"text": outer.fallback}
                    number = next(outer._count)
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for name, data in outer.events(step, number, body):
                    self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
                    self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def events(self, step, number, body):
        rid = f"resp_{number}"
        if "wait" in step:
            threading.Event().wait(step["wait"])
        yield "response.created", {"type": "response.created", "response": {"id": rid, "object": "response", "status": "in_progress"}}
        if "text" in step:
            item = {"type": "message", "role": "assistant", "id": f"msg_{number}", "status": "completed",
                    "content": [{"type": "output_text", "text": step["text"]}]}
        elif "call" in step:
            item = {"type": "function_call", "id": f"fc_{number}", "call_id": f"call_{number}", "name": step["call"]["name"],
                    "arguments": json.dumps(step["call"]["arguments"]), "status": "completed"}
        else:
            item = {"type": "custom_tool_call", "id": f"ct_{number}", "call_id": f"call_{number}", "name": step["custom"]["name"],
                    "input": step["custom"]["input"], "status": "completed"}
        yield "response.output_item.done", {"type": "response.output_item.done", "output_index": 0, "item": item}
        usage = {"input_tokens": 10, "input_tokens_details": {"cached_tokens": 2}, "output_tokens": 5,
                 "output_tokens_details": {"reasoning_tokens": 1}, "total_tokens": 15}
        yield "response.completed", {"type": "response.completed", "response": {"id": rid, "object": "response", "status": "completed",
                                                                                   "output": [item], "usage": usage}}

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
