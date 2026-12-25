# [Layer 1 · 检索与索引模块 · 内部实现] 后台索引线程。按批将入库的正文块编码为稠密向量并断点提交。
from __future__ import annotations

import logging
import sqlite3
from threading import Event, Thread
from typing import TYPE_CHECKING

from reader.library import Store

from ._runtime import ModelRuntime, RetrievalRuntime

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


LOG: logging.Logger = logging.getLogger(__name__)


def _storage_busy(error: Exception) -> bool:
    if not isinstance(error, sqlite3.OperationalError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    if code is not None:
        return (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    return "locked" in str(error).lower() or "busy" in str(error).lower()


class IndexWorker:
    """后台向量建库守护线程（Layer 1）：持续领取 queued 书籍并分批编码提交，支持断点续传。"""

    def __init__(self, store: Store, runtime: RetrievalRuntime, batch_size: int | None = None) -> None:
        self.store: Store = store  # 书库存储实例，用于领取任务和批量保存向量
        self.runtime: RetrievalRuntime = runtime  # 向量编码运行时
        self.batch_size = batch_size  # 可显式指定每次提交的块数，模型内部仍分小批推理
        self._wake: Event = Event()  # 唤醒信号：导入新书或失败重试时立即触发扫描
        self._stop: Event = Event()  # 停止信号：服务退出时通知后台线程安全收敛
        self._thread: Thread = Thread(target=self._run, name="book-indexer", daemon=True)  # 后台索引线程句柄

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def wake(self) -> None:
        self._wake.set()

    def close(self) -> None:
        # 唤醒可能在等任务的线程，让它尽快检查停止标志。
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=3)

    def _run(self) -> None:
        # 已领取的任务不能重新 claim。存储忙时保留书号和待写入的失败原因。
        book_id: str | None = None
        failure: str | None = None
        delay = 0.1
        while not self._stop.is_set():
            try:
                if book_id is None:
                    self._wake.clear()
                    book_id = self.store.claim_job()
                    if book_id is None:
                        delay = 0.1
                        self._wake.wait(timeout=3)
                        continue
                if failure is None:
                    self._index(book_id)
                else:
                    self.store.fail_job(book_id, failure)
                book_id = failure = None
                delay = 0.1
            except Exception as error:
                # 领取或记录失败时必须重试同一步。批次写锁超时则从已提交进度续建。
                if book_id is None or failure is not None or _storage_busy(error):
                    LOG.warning("Index storage unavailable (%s), retrying in %.1fs: %s", book_id, delay, error)
                    self._stop.wait(delay)
                    delay = min(delay * 2, 5.0)
                    continue
                LOG.exception("Book index failed: %s", book_id)
                if isinstance(error, sqlite3.Error):
                    failure = "索引读写失败。请检查本地存储后重试。"
                elif isinstance(error, FileNotFoundError):
                    failure = str(error)
                else:
                    failure = "本地向量模型运行失败。请检查模型文件和运行环境后重试。"

    def _batch_size(self) -> int:
        if self.batch_size is not None:
            return self.batch_size
        if not isinstance(self.runtime, ModelRuntime) or self.runtime._device() != "mps":
            return 16
        # FlagEmbedding 每次 encode 都试算第一小批。合并提交可减少试算和补齐。
        # 已有可问答书籍时缩短持有模型锁的时间，让其他书的查询能穿插执行。
        return 32 if any(b["index_state"] == "ready" for b in self.store.books()) else 160

    def _index(self, book_id: str) -> None:
        batch_size = self._batch_size()
        while not self._stop.is_set():
            # 每次从已提交进度继续。先在事务外计算，再由 Store 一次提交向量及新进度。
            rows: list[sqlite3.Row] = self.store.index_batch(book_id, batch_size)
            if not rows:
                raise RuntimeError("索引任务没有可处理的正文块。")
            vectors: NDArray[np.float32] = self.runtime.embed([row["text"] for row in rows])
            if self.store.save_batch(book_id, rows[0]["number"], [row.tobytes() for row in vectors]):
                return
