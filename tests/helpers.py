"""Small in-process OpenAI-compatible mock server for LLM tests.

Serves /v1/models and /v1/chat/completions on an ephemeral port so tests never
touch a real model server. Behaviour is configurable per instance.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MockModelServer:
    """stream_mode controls how a stream=true request is answered:
    "sse"       — proper text/event-stream with sse_pieces deltas,
    "plain"     — ignores streaming and answers with plain JSON,
    "reject400" — refuses with HTTP 400 (server without streaming support).
    """

    def __init__(
        self,
        completion="Hello from mock",
        sse_pieces=None,
        stream_mode="sse",
        post_error=None,
        sse_delay=0.0,
        sse_first_delay=0.0,
        completion_delay=0.0,
        embedding_dim=None,
        embedding_error=None,
        models=None,
        finish_reasons=None,
    ):
        # a list of completions answers consecutive requests from the queue
        # (the last one repeats) — tests for retry logic
        self.completions = completion if isinstance(completion, list) else [completion]
        self.sse_pieces = (
            sse_pieces if sse_pieces is not None else ["Hello", " from", " mock"]
        )
        self.stream_mode = stream_mode
        self.post_error = post_error  # int: answer every POST with this status
        self.sse_delay = sse_delay  # seconds between SSE pieces (stop tests)
        self.sse_first_delay = sse_first_delay  # silence after SSE headers
        self.completion_delay = completion_delay  # seconds before a plain
        # (non-stream) answer — a non-streaming model server sends nothing
        # until the generation ends, so the block sits inside urlopen()
        self.embedding_dim = embedding_dim or 4
        self.embedding_error = embedding_error
        self.models = models if models is not None else ["test-model", "other-model"]
        self.finish_reasons = (
            finish_reasons
            if isinstance(finish_reasons, list)
            else [finish_reasons or "stop"]
        )
        self.requests = []  # [(method, path, payload_or_None, headers)]
        outer = self

        class Handler(BaseHTTPRequestHandler):
            # HTTP/1.0 (default): the connection closes after every response,
            # which is exactly what the SSE client expects (read until EOF).

            def log_message(self, *args):
                pass  # keep test output clean

            def _send_json(self, obj, status=200, ctype="application/json"):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer.requests.append(("GET", self.path, None, dict(self.headers)))
                if self.path.rstrip("/").endswith("/models"):
                    self._send_json({"data": [{"id": m} for m in outer.models]})
                else:
                    self._send_json({"error": "not found"}, 404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    payload = json.loads(self.rfile.read(n) or b"{}")
                except json.JSONDecodeError:
                    payload = {}
                outer.requests.append(("POST", self.path, payload, dict(self.headers)))
                if self.path.rstrip("/").endswith("/embeddings"):
                    if outer.embedding_error:
                        self._send_json(
                            {"error": {"message": "embeddings failed"}},
                            outer.embedding_error,
                        )
                        return
                    inputs = payload.get("input") or []
                    if isinstance(inputs, str):
                        inputs = [inputs]
                    data = []
                    for i, text in enumerate(inputs):
                        base = sum(ord(ch) for ch in str(text)) % 97 + 1
                        vec = [
                            round(((base + j * 13) % 97) / 97.0, 4)
                            for j in range(outer.embedding_dim)
                        ]
                        data.append({"index": i, "embedding": vec})
                    self._send_json({"data": data})
                    return
                if outer.post_error:
                    self._send_json(
                        {"error": {"message": "server refused"}}, outer.post_error
                    )
                    return
                if not payload.get("stream"):
                    if outer.completion_delay:
                        time.sleep(outer.completion_delay)
                    self._send_json(
                        {
                            "choices": [
                                {
                                    "message": {"content": outer._next_completion()},
                                    "finish_reason": outer._next_finish_reason(),
                                }
                            ]
                        }
                    )
                    return
                if outer.stream_mode == "reject400":
                    self._send_json(
                        {"error": {"message": "streaming unsupported"}}, 400
                    )
                elif outer.stream_mode == "plain":
                    if outer.completion_delay:
                        # a non-streaming server stays silent while "thinking"
                        # even for a stream=true request (heartbeat tests)
                        time.sleep(outer.completion_delay)
                    self._send_json(
                        {
                            "choices": [
                                {
                                    "message": {"content": outer._next_completion()},
                                    "finish_reason": outer._next_finish_reason(),
                                }
                            ]
                        }
                    )
                else:  # sse
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    if outer.sse_first_delay:
                        time.sleep(outer.sse_first_delay)
                    try:
                        for piece in outer.sse_pieces:
                            frame = {"choices": [{"delta": {"content": piece}}]}
                            self.wfile.write(
                                b"data: " + json.dumps(frame).encode() + b"\n\n"
                            )
                            self.wfile.flush()
                            if outer.sse_delay:
                                time.sleep(outer.sse_delay)
                        finish = {
                            "choices": [
                                {
                                    "delta": {},
                                    "finish_reason": outer._next_finish_reason(),
                                }
                            ]
                        }
                        self.wfile.write(
                            b"data: " + json.dumps(finish).encode() + b"\n\n"
                        )
                        self.wfile.write(b"data: [DONE]\n\n")
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        return  # client cancelled the stream (stop test)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def url(self):
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/v1"

    def _next_completion(self):
        """One answer per request; the queue shrinks, the last one repeats."""
        if len(self.completions) > 1:
            return self.completions.pop(0)
        return self.completions[0]

    def _next_finish_reason(self):
        if len(self.finish_reasons) > 1:
            return self.finish_reasons.pop(0)
        return self.finish_reasons[0]

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()

    # convenience for assertions
    def last_post(self):
        for method, _path, payload, headers in reversed(self.requests):
            if method == "POST":
                return payload, headers
        return None, None
