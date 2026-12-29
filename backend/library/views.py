from django.http import HttpResponse, JsonResponse

from backend.application.importing import upload
from backend.application.reading import change_progress, remove_book
from backend.config.http import endpoint, integer, payload
from backend.engine.domain import Position
from backend.errors import Problem
from backend.library import selectors, services


@endpoint("GET", "POST")
def shelf(request):
    if request.method == "POST":
        entry = upload(request.user, request, request.content_type)
        return JsonResponse(selectors.status(entry), status=202)
    return selectors.list_shelf(request.user)


@endpoint("GET", "DELETE")
def detail(request, pk):
    if request.method == "DELETE":
        remove_book(request.user, pk)
        return {"ok": True}
    return selectors.contents(request.user, pk)


@endpoint("GET")
def summary(request, pk):
    return selectors.status(selectors.owned(request.user, pk))


@endpoint("GET")
def chapter(request, pk, number):
    return selectors.chapter_body(request.user, pk, number)


@endpoint("GET")
def cover(request, pk):
    book = selectors.owned(request.user, pk).book
    if book.cover_type not in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
        raise Problem("无封面。", 404)
    return HttpResponse(bytes(book.cover), content_type=book.cover_type)


@endpoint("PUT")
def progress(request, pk):
    data = payload(request, "chapter", "offset", "progress_revision")
    pos = Position(integer(data, "chapter"), integer(data, "offset"))
    return selectors.status(change_progress(request.user, pk, integer(data, "progress_revision"), pos))


@endpoint("POST")
def retry(request, pk):
    return services.retry(request.user, pk)
