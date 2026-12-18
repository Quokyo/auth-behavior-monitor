import os

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.urls import path

from .collector import service
from .views import api


def health(request):
    return JsonResponse(
        {
            "service": settings.ROLE,
            "ok": True,
            "run": os.environ.get("ABM_INSTANCE", "") if not settings.PUBLIC else "",
        }
    )


def web(request, asset="index.html"):
    root = (settings.ROOT / "dist").resolve()
    target = (root / asset).resolve()
    if (
        not target.is_relative_to(root)
        or not target.is_file()
        or request.method not in ("GET", "HEAD")
    ):
        raise Http404
    types = {
        ".html": "text/html; charset=utf-8",
        ".js": "application/javascript",
        ".css": "text/css",
        ".woff2": "font/woff2",
        ".woff": "font/woff",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".ico": "image/x-icon",
    }
    if target.suffix not in types:
        raise Http404
    if asset == "index.html":
        template = target.read_text("utf8")
        page = template.replace('data-app="service"', f'data-app="{settings.ROLE}"')
        if settings.ROLE == "console":
            page = page.replace('content="light"', 'content="dark"').replace("#111a33", "#141618")
        return HttpResponse(page, content_type=types[".html"])
    return FileResponse(target.open("rb"), content_type=types[target.suffix])


urlpatterns = [
    path("api/<slug:action>", api),
    path("v1/<slug:kind>", service),
    path("health", health),
    path("assets/<path:asset>", web),
    path("", web),
]
