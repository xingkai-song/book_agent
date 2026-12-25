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

    def wake(self) -> None:
        self._wake.set()

    def close(self) -> None:
        # 唤醒可能在等任务的线程，让它尽快检查停止标志。
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=3)

    def _run(self) -> None:
        while not self._stop.is_set():
            # 从 SQLite 领取排队的书籍。没有任务时等上传或重试唤醒，并定期再检查。
            self._wake.clear()
            book_id: str | None = self.store.claim_job()
            if book_id is None:
                self._wake.wait(timeout=3)
                continue
            try:
                self._index(book_id)
            except Exception as error:
                LOG.exception("Book index failed: %s", book_id)
                detail: str = str(error) if isinstance(error, FileNotFoundError) else "本地向量模型运行失败。请检查模型文件和运行环境后重试。"
                self.store.fail_job(book_id, detail)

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
