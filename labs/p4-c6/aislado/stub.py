"""Stand-in for Core (Discovery) or VOD in the isolated C6 rehearsal. Standard library only.

VOD writes one JSON line per call it receives, with the requestId and the calling Gateway, so the
rehearsal can count from the dependency's side how many calls arrived while a circuit was open.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import time

ROLE = sys.argv[1]
VODS = {"items": [{"vodId": "vod_c6", "title": "Ensayo C6", "channelId": "chn_c6"}], "nextCursor": None}
STREAMS = {"data": {"streams": {"items": [{"streamId": "str_c6", "title": "En vivo C6"}], "nextCursor": None}}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/healthz":
            return self.answer(200, {"status": "UP"})
        if ROLE == "vod" and self.path.startswith("/api/vods"):
            print(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + f".{int(time.time() * 1000) % 1000:03d}Z",
                              "event": "vod_request", "requestId": self.headers.get("X-Request-ID", ""),
                              "caller": self.client_address[0]}), flush=True)
            return self.answer(200, VODS)
        self.answer(404, {"code": "NOT_FOUND"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if ROLE == "core" and self.path == "/api/discovery/graphql":
            return self.answer(200, STREAMS)
        self.answer(404, {"code": "NOT_FOUND"})

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
