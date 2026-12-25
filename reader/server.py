# [Composition Root · 应用总装入口] 从项目根目录运行 python -m reader.server 会进入 main()。
# 允许依赖：Layer 1~5 各子包（library, retrieval, llm, strategies, web）的对外接口。
# 只负责解析命令行参数、获取数据目录文件锁，以及组装各模块并启动服务。
import argparse
import fcntl
import logging
from pathlib import Path
from typing import cast

from reader.library import Store
from reader.llm import SettingsFile
from reader.retrieval import IndexWorker, ModelRuntime
from reader.strategies import Answerer, StrategyName, available_strategies, create_strategy
from reader.web import ReaderServer


PROJECT_ROOT: Path = Path(__file__).resolve().parents[1]


def main() -> None:
    strategies: tuple[StrategyName, ...] = available_strategies()
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="在本机启动书伴。")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=PROJECT_ROOT / "data")
    parser.add_argument("--model-dir", type=Path, default=PROJECT_ROOT / "models")
    parser.add_argument("--device", choices=["cpu", "mps"])
    parser.add_argument("--strategy", choices=strategies, default="base")
    args: argparse.Namespace = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    root: Path = args.data_dir.expanduser()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)

    # 文件锁以数据目录为单位，在服务运行期间防止另一进程同时管理同一书架的索引任务。
    with (root / "service.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise SystemExit("该书架已由另一个服务打开。") from error
        # 在应用入口组装依赖。问答检索与后台索引共享同一个本地模型运行时。
        store: Store = Store(root)
        runtime: ModelRuntime = ModelRuntime(args.model_dir.expanduser(), args.device)
        worker: IndexWorker = IndexWorker(store, runtime)
        settings: SettingsFile = SettingsFile(root, PROJECT_ROOT / ".env")
        answers: Answerer = create_strategy(cast(StrategyName, args.strategy), store, settings, runtime)
        with ReaderServer(("127.0.0.1", args.port), store, settings, worker, answers) as server:
            worker.start()
            print(f"书伴已启动 http://127.0.0.1:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                worker.close()


if __name__ == "__main__":
    main()
