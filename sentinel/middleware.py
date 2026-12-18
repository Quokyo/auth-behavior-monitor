from urllib.parse import urlsplit

from django.conf import settings
from django.http import JsonResponse


def csrf_failed(request, reason=""):
    return JsonResponse({"error": "Сессия устарела. Обновите страницу."}, status=403)


class Boundary:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        expected = urlsplit(settings.ORIGINS[settings.ROLE]).netloc
        if request.get_host() != expected:
            return JsonResponse({"error": "Неверный адрес"}, status=400)
        if request.method not in ("GET", "POST", "HEAD"):
            return JsonResponse({"error": "Метод недоступен"}, status=405)
        if request.method == "POST" and request.content_type != "application/json":
            return JsonResponse({"error": "Ожидается JSON"}, status=415)
        try:
            size = int(request.META.get("CONTENT_LENGTH") or "0")
        except ValueError:
            size = -1
        if request.method == "POST" and not 0 <= size <= 65536:
            return JsonResponse({"error": "Слишком большой запрос"}, status=413)
        response = self.get_response(request)
        response["Cache-Control"] = "no-store"
        response["X-Frame-Options"] = "DENY"
        response["Referrer-Policy"] = "no-referrer"
        response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; form-action 'self'; connect-src 'self'"
        )
        return response
