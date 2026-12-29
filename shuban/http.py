import json
from collections.abc import Callable
from functools import wraps
from time import monotonic
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist, RequestDataTooBig, ValidationError
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token

from .telemetry import event


class Problem(Exception):
    def __init__(self, message, status=400, code="invalid", **info):
        self.status = status
        self.data = {"error": message, "code": code, **info}
        super().__init__(message)


def csrf_failure(request, reason=""):
    return JsonResponse({"error": "页面验证已过期，请刷新。", "code": "csrf"}, status=403)


def private_api(get_response):
    def middleware(request):
        if not request.path.startswith("/api/"):
            return get_response(request)
        start = monotonic()
        if request.path == "/api/me" or request.path in ("/api/auth/register", "/api/auth/login"):
            get_token(request)
            response = get_response(request)
        elif not request.user.is_authenticated:
            response = JsonResponse({"error": "请重新登录。"}, status=401)
        elif request.headers.get("X-Reader", str(request.user.pk)) != str(request.user.pk):
            response = JsonResponse({"error": "账号已切换，请刷新。"}, status=401)
        else:
            response = get_response(request)
        if "/chapters/" in request.path or response.status_code >= 400:
            route = request.resolver_match.route if request.resolver_match else "private"
            event("http", route=route, status=response.status_code, ms=round((monotonic()-start)*1000))
        response["Cache-Control"] = "private, no-store"
        return response
    return middleware


def endpoint(*methods: str) -> Callable[[Callable], Callable[..., HttpResponse]]:
    def decorate(view):
        @wraps(view)
        def handle(request, **kwargs):
            try:
                if request.method not in methods:
                    raise Problem("请求方式错误。", 405)
                data = view(request, **kwargs)
                if isinstance(data, HttpResponse):
                    return data
                return JsonResponse(data, safe=False)
            except Problem as error:
                return JsonResponse(error.data, status=error.status)
            except ObjectDoesNotExist:
                return JsonResponse({"error": "资源不存在。"}, status=404)
            except (ValueError, ValidationError, RequestDataTooBig, RecursionError):
                return JsonResponse({"error": "请求数据无效。"}, status=400)
        return handle
    return decorate


def payload(request, *fields):
    data = json.loads(request.body or b"{}")
    if not isinstance(data, dict) or data.keys() - set(fields):
        raise Problem("请求包含未知字段，请重新选择 API 服务。")
    return data


def string(data, key, maximum=200):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\x00" in value:
        raise Problem("请检查必填项、格式及长度。")
    return value.strip()


def integer(data, key):
    value = data.get(key)
    if type(value) is not int or not 0 <= value <= 2147483647:
        raise Problem("参数必须是非负整数。")
    return value


def identifier(data, key):
    return UUID(string(data, key, 36))
