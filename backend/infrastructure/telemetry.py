"""只记录固定事件名、任务编号和数值，不传入正文、密钥、模型载荷或异常文本。"""
import json
import logging

logger = logging.getLogger("backend")


def event(name, **fields):
    logger.info(json.dumps({"event": name, **fields}, ensure_ascii=False, default=str))
