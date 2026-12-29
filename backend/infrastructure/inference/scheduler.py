"""单个模型执行者。在线和建库各用一个 FIFO，连续四批在线请求后让出一批。"""
import logging
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field
from threading import Condition
from time import monotonic

from backend.infrastructure.telemetry import event


@dataclass(eq=False)
class Job:
    path: str
    data: dict
    queued: float = field(default_factory=monotonic)
    future: Future = field(default_factory=Future)


class Scheduler:
    def __init__(self, runtime):
        self.runtime = runtime
        self.condition = Condition()
        self.online, self.jobs = deque(), deque()
        self.streak = 0

    def enqueue(self, path, data):
        job = Job(path, data)
        with self.condition:
            if len(self.jobs) + len(self.online) >= 64:
                raise OverflowError
            queue = self.jobs if data.get("background") else self.online
            queue.append(job)
            self.condition.notify()
        return job

    def submit(self, path, data, *, timeout=230):
        job = self.enqueue(path, data)
        try:
            return job.future.result(timeout=timeout)
        except TimeoutError:
            # 只有排队中的请求能撤销。运行中的本地推理必须自然结束。
            with self.condition:
                if job.future.cancel():
                    queue = self.jobs if data.get("background") else self.online
                    queue.remove(job)
            raise

    def take_batch(self):
        with self.condition:
            self.condition.wait_for(lambda: self.online or self.jobs)
            if self.online and (self.streak < 4 or not self.jobs):
                queue = self.online
                self.streak += 1
            else:
                queue = self.jobs
                self.streak = 0
            first = queue.popleft()
            batch = [first]
            size = len(first.data["texts"])
            # 只合并已经在队首等待、优先级一致的编码请求，不为凑批延迟新请求。
            while first.path == "/embed" and queue and queue[0].path == "/embed":
                size += len(queue[0].data["texts"])
                if size > 128:
                    break
                batch.append(queue.popleft())
            return [job for job in batch if job.future.set_running_or_notify_cancel()]

    def run_once(self):
        batch = self.take_batch()
        if not batch:
            return
        first = batch[0]
        started = monotonic()
        try:
            texts = [text for job in batch for text in job.data["texts"]]
            if first.path == "/embed":
                result = self.runtime.embed(texts).tolist()
            else:
                result = [float(x) for x in self.runtime.rerank(first.data["question"], texts)]
            if len(result) != len(texts):
                raise ValueError("推理结果数量不符")
            offset = 0
            for job in batch:
                end = offset + len(job.data["texts"])
                job.future.set_result(result[offset:end])
                offset = end
        except Exception as exc:
            logging.error("BGE %s %s", first.path, type(exc).__name__)
            for job in batch:
                if not job.future.done():
                    job.future.set_exception(exc)
        finally:
            event("inference", route=first.path, background=bool(first.data.get("background")),
                  requests=len(batch), wait_ms=round((started-first.queued)*1000),
                  ms=round((monotonic()-started)*1000))

    def run(self):
        while True:
            self.run_once()
