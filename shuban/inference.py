"""内网单实例推理。在线队列连续处理四次后给等待中的建库任务一次机会。"""
import hmac
import json
import logging
from collections import deque
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Condition, Thread
from time import monotonic
from urllib.request import Request, urlopen

import numpy as np
from django.conf import settings

from .telemetry import event


class RemoteRuntime:
    def __init__(self, background=False):
        self.background = background

    def call(self, path, **body):
        req = Request(settings.BGE_URL + path, json.dumps(body, ensure_ascii=False).encode(),
                      {"Authorization": "Bearer " + settings.BGE_TOKEN, "Content-Type": "application/json"})
        with urlopen(req, timeout=240) as response:
            return json.load(response)

    def embed(self, texts):
        return np.asarray(self.call("/embed", texts=texts, background=self.background), dtype="<f4")

    def rerank(self, question, passages):
        return self.call("/rerank", question=question, texts=passages)


class Scheduler:
    def __init__(self, runtime):
        self.runtime = runtime
        self.condition = Condition()
        self.online, self.jobs = deque(), deque()
        self.streak = 0

    def submit(self, path, data):
        future = Future()
        with self.condition:
            if len(self.jobs) + len(self.online) >= 64:
                raise OverflowError
            queue = self.jobs if data.get("background") else self.online
            queue.append((path, data, future, monotonic()))
            self.condition.notify()
        return future.result(timeout=230)

    def run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.online or self.jobs)
                if self.online and (self.streak < 4 or not self.jobs):
                    queue = self.online
                    self.streak += 1
                else:
                    queue = self.jobs
                    self.streak = 0
                path, data, future, queued = queue.popleft()
            started = monotonic()
            try:
                texts = data["texts"]
                if path == "/embed":
                    future.set_result(self.runtime.embed(texts).tolist())
                else:
                    future.set_result([float(x) for x in self.runtime.rerank(data["question"], texts)])
            except Exception as exc:
                logging.error("BGE %s %s", path, type(exc).__name__)
                future.set_exception(exc)
            finally:
                event("inference", route=path, background=bool(data.get("background")),
                      wait_ms=round((started-queued)*1000), ms=round((monotonic()-started)*1000))


def serve(runtime, address):
    scheduler = Scheduler(runtime)
    Thread(target=scheduler.run, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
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
                if not 0 < len(data["texts"]) <= 128:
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
