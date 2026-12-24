"""A minimal OpenAI-compatible chat-completions server for the Hermes tests: each completion request that carries `tools`
answers the next scripted step; any other request (a title) answers "title". `requests` keeps every body.

A step is `{"text": str}` or `{"call": {"name": str, "arguments": dict}}`, with an optional `"wait": seconds` before it answers,
or `{"error": {"status": int, "message": str, "type": str, "code": str}}` for a provider answer with that HTTP status.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USAGE = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}


class FakeChat:
    def __init__(self, steps=(), fallback="done", key=None):
        self.steps, self.requests, self.fallback = list(steps), [], fallback
        self.key, self.auth = key, []      # with a `key`, a request without `Bearer <key>` is answered 401; `auth` keeps every header seen
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"data":[{"id":"fake"}]}')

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
                    if body.get("tools"):
                        step = outer.steps[0] if outer.steps else {"text": outer.fallback}
                        if not (isinstance(step, dict) and "error" in step):
                            outer.steps.pop(0)      # an error answer is the provider's answer to every attempt: it stays
                    else:
                        step = {"text": "title"}
                    number = len(outer.requests)
                if "wait" in step:
                    threading.Event().wait(step["wait"])
                if isinstance(step, dict) and "error" in step:              # the provider answers an HTTP error: the gateway reports it as a failed turn
                    error = step["error"]
                    body = json.dumps({"error": {"message": error.get("message", "the provider refused the request"),
                                                 "type": error.get("type", "server_error"),
                                                 "code": error.get("code")}}).encode()
                    self.send_response(error.get("status", 500))
                    self.send_header("content-type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                message = {"role": "assistant", "content": step.get("text")}
                finish = "stop"
                if "call" in step:
                    message["tool_calls"] = [{"id": f"call_{number}", "type": "function",
                                              "function": {"name": step["call"]["name"], "arguments": json.dumps(step["call"]["arguments"])}}]
                    finish = "tool_calls"
                if body.get("stream"):
                    self.send_response(200)
                    self.send_header("content-type", "text/event-stream")
                    self.end_headers()
                    delta = {"role": "assistant"}
                    if message["content"]:
                        delta["content"] = message["content"]
                    if "tool_calls" in message:
                        delta["tool_calls"] = [dict(index=0, **message["tool_calls"][0])]
                    for choice in ({"delta": delta, "finish_reason": None}, {"delta": {}, "finish_reason": finish}):
                        chunk = {"id": "x", "object": "chat.completion.chunk", "model": "fake", "choices": [{"index": 0, **choice}]}
                        if choice["finish_reason"]:
                            chunk["usage"] = USAGE
                        self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n")
                else:
                    out = json.dumps({"id": "x", "object": "chat.completion", "model": "fake", "usage": USAGE,
                                      "choices": [{"index": 0, "message": message, "finish_reason": finish}]}).encode()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.end_headers()
                    self.wfile.write(out)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
