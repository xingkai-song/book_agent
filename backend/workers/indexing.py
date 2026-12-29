from backend.application.indexing import build_index
from backend.engine.domain import CURRENT_INDEX_VERSION as VERSION
from backend.engine.parsers import BookFormatError
from backend.infrastructure.queue.leases import LostLease, active, claim, heartbeat
from backend.infrastructure.telemetry import event
from backend.library.models import IndexJob


def index_once(runtime, *, stopping=None):
    task = claim(IndexJob.objects.filter(version=VERSION, book__orphaned_at=None), "building")
    if task is None:
        return False
    try:
        with heartbeat(task):
            build_index(task, runtime, stopping)
    except LostLease:
        pass
    except Exception as exc:
        message = str(exc) if isinstance(exc, BookFormatError) else "建库失败，请检查文件与推理服务后重试。"
        active(task).update(state="failed", error=message)
        event("index_failed", task=task.pk, reason=type(exc).__name__)
    return True
