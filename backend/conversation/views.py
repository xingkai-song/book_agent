from hashlib import sha256
import json

from django.http import JsonResponse

from backend.application.questions import Question, submit_question
from backend.config.http import endpoint, identifier, integer, payload, string
from backend.conversation import history as queries


@endpoint("POST")
def submit(request, pk):
    data = payload(request, "question", "request_id", "conversation_id", "progress_revision",
                   "model_id", "profile_version", "source")
    # 保持已有客户端请求编号的摘要兼容，包括省略字段与显式 null 的差别。
    cmd = Question(
        request_id=identifier(data, "request_id"),
        fingerprint=sha256(json.dumps([str(pk), data], sort_keys=True).encode()).hexdigest(),
        text=string(data, "question", 2000), revision=integer(data, "progress_revision"),
        source=string(data, "source"),
        conversation_id=identifier(data, "conversation_id") if data.get("conversation_id") is not None else None,
        model_id=integer(data, "model_id") if "model_id" in data else None,
        profile_version=identifier(data, "profile_version") if "profile_version" in data else None,
    )
    turn, entry = submit_question(request.user, pk, cmd)
    return JsonResponse(queries.serialize(turn, entry), status=202)


@endpoint("GET")
def question(request, pk):
    return queries.question(request.user, pk, compact=request.GET.get("compact") == "1")


@endpoint("GET")
def conversations(request, pk):
    return queries.conversations(request.user, pk)


@endpoint("GET")
def history(request, pk):
    before = identifier(request.GET, "before") if "before" in request.GET else None
    return queries.history(request.user, pk, before=before, compact=request.GET.get("compact") == "1")
