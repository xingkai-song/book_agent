"""保留旧模块入口，所有启动参数由 Django 管理命令处理。"""
from shuban.cli import main


if __name__ == "__main__":
    main()
