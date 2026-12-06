"""A loopback OpenAI-compatible streaming endpoint for the F10 SSE checks.

POST any path: answers text/event-stream, one chat.completion.chunk per token every
DELAY seconds, then ``data: [DONE]``. Prints one line per request and whether the
client closed the connection early (the Stop button). Never reaches the network.
Usage: python3 fake_sse.py <port-file> [delay]
"""

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DELAY = float(sys.argv[2]) if len(sys.argv) > 2 else 0.05
ANSWER = (
    "**Fake endpoint** on 127.0.0.1 streaming over SSE. "
    + " ".join(f"token{i}" for i in range(1, 121))
    + "\n\n- the end of the answer"
)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        prompt = body.get("messages", [{}])[-1].get("content", "")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        words = [f"You asked: *{prompt}*\n\n"] + [w + " " for w in ANSWER.split(" ")]
        sent = 0
        try:
            for w in words:
                chunk = {"choices": [{"delta": {"content": w}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.flush()
                sent += 1
                time.sleep(DELAY)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            print(f"request complete: {sent} chunks", flush=True)
        except (BrokenPipeError, ConnectionResetError):
            print(f"client closed the stream after {sent} of {len(words)} chunks", flush=True)
        self.close_connection = True

    def log_message(self, format: str, *args: object) -> None:
        print("request:", format % args, flush=True)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
with open(sys.argv[1], "w", encoding="utf-8") as f:
    f.write(str(server.server_address[1]))
server.serve_forever()
