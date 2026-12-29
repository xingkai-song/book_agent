import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from django.conf import settings

from .scheduler import Scheduler


def serve(runtime, address):
    scheduler = Scheduler(runtime)
    worker = Thread(target=scheduler.run, daemon=True)
    worker.start()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/healthz":
                return self.send_error(404)
            self.send_response(204 if worker.is_alive() else 503)
            self.end_headers()

        def do_POST(self):
            if not settings.BGE_TOKEN or not hmac.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + settings.BGE_TOKEN
            ):
                return self.send_error(403)
            try:
                size = int(self.headers.get("Content-Length", 0))
                if self.path not in ("/embed", "/rerank") or not 0 < size <= 1024**2:
                    return self.send_error(400)
                data = json.loads(self.rfile.read(size))
                if (not isinstance(data, dict) or not isinstance(data.get("texts"), list)
                        or not 0 < len(data["texts"]) <= 128
                        or not all(isinstance(t, str) for t in data["texts"])
                        or (self.path == "/rerank" and not isinstance(data.get("question"), str))):
                    return self.send_error(400)
                result = json.dumps(scheduler.submit(self.path, data), allow_nan=False).encode()
            except Exception:
                return self.send_error(503)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)

    ThreadingHTTPServer(address, Handler).serve_forever()
