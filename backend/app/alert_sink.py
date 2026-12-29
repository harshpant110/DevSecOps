"""Receives Alertmanager webhooks and writes them to the log: a local stand-in for a pager or chat channel."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import logs
from .logs import log


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        for a in payload.get("alerts", []):
            log.warning("alert_notification", extra={
                "status": a["status"], "alert": a["labels"].get("alertname"), "severity": a["labels"].get("severity"),
                "summary": a["annotations"].get("summary"), "starts_at": a["startsAt"]})
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    logs.setup()
    ThreadingHTTPServer(("", 8080), Handler).serve_forever()
