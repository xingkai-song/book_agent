from backend.application.answering import execute_question
from backend.application.recovery import compatible_turns, recover
from backend.infrastructure.queue.leases import claim, heartbeat


def answer_once(runtime):
    if recover():
        return True
    task = claim(compatible_turns(), "retrieving")
    if task is None:
        return False
    with heartbeat(task):
        execute_question(task, runtime)
    return True
