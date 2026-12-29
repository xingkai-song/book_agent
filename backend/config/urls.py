from django.conf import settings
from django.contrib import admin
from django.db import connection
from django.http import HttpResponse
from django.urls import path

from backend.accounts import views as accounts
from backend.conversation import views as questions
from backend.library import views as shelf
from backend.providers import views as providers


def health(request):
    # 仅供 Compose 内网探测，公网代理不转发此路径。
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse(status=204)


urlpatterns = [
    path("healthz", health),
    path("admin/", admin.site.urls),
    path("api/me", accounts.me),
    *[path(f"api/auth/{action}", accounts.sign_in, {"action": action})
      for action in ("login", "logout", "register")],
    path("api/books", shelf.shelf),
    path("api/books/<uuid:pk>", shelf.detail),
    path("api/books/<uuid:pk>/status", shelf.summary),
    path("api/books/<uuid:pk>/cover", shelf.cover),
    path("api/books/<uuid:pk>/chapters/<int:number>", shelf.chapter),
    path("api/books/<uuid:pk>/progress", shelf.progress),
    path("api/books/<uuid:pk>/retry", shelf.retry),
    path("api/books/<uuid:pk>/questions", questions.submit),
    path("api/books/<uuid:pk>/conversations", questions.conversations),
    path("api/questions/<uuid:pk>", questions.question),
    path("api/conversations/<uuid:pk>", questions.history),
    path("api/models", providers.catalog),
    path("api/me/keys", providers.profiles),
    path("api/me/keys/<int:pk>", providers.personal),
    path("api/me/keys/<int:pk>/test", providers.test_key),
]

# 仅用于本地联调和浏览器测试。公网由 Nginx 提供前端。
if not settings.TLS:
    from django.views.static import serve
    for asset in ("index.html", "app.js", "style.css"):
        urlpatterns.append(path("" if asset == "index.html" else asset, serve, {
            "path": asset, "document_root": settings.BASE_DIR / "frontend/dist"}))
