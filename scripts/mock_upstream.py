"""本地 mock OpenAI 兼容上游：冒烟测试用，验证网关全链路（除真实 LLM 外全真）。

支持：POST /v1/chat/completions（stream / 非 stream）、GET /v1/models（测连用）。
运行：uv run python scripts/mock_upstream.py [port]
"""

from __future__ import annotations

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CHAT_RESPONSE = {
    "id": "chatcmpl-mock1",
    "object": "chat.completion",
    "created": int(time.time()),
    "model": "mock-model-1",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "你好，我是 mock 上游。网关链路一切正常。"},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 12, "completion_tokens": 20, "total_tokens": 32},
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:  # noqa: A002
        sys.stderr.write("[mock] " + fmt % args + "\n")

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.endswith("/models"):
            model_entry = {"id": "mock-model-1", "object": "model", "created": 1, "owned_by": "mock"}
            self._json(200, {"object": "list", "data": [model_entry]})
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        if not self.path.endswith("/chat/completions"):
            self._json(404, {"error": {"message": "not found"}})
            return
        auth = self.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            self._json(401, {"error": {"message": "missing auth"}})
            return
        model = body.get("model", "mock-model-1")
        if body.get("stream"):
            self._stream(model)
            return
        resp = dict(CHAT_RESPONSE)
        resp["model"] = model
        self._json(200, resp)

    def _stream(self, model: str) -> None:
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        pieces = ["你好，", "mock ", "流式", "输出。"]
        for i, piece in enumerate(pieces):
            chunk = {
                "id": "chatcmpl-mock1",
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": piece, "role": "assistant" if i == 0 else None},
                        "finish_reason": None,
                    }
                ],
            }
            if i == 0:
                chunk["choices"][0]["delta"] = {"role": "assistant", "content": piece}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
            time.sleep(0.05)
        end = {
            "id": "chatcmpl-mock1",
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        self.wfile.write(f"data: {json.dumps(end)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9910
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"mock upstream on http://127.0.0.1:{port}", flush=True)
    server.serve_forever()
