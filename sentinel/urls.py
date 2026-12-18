from django.conf import settings
from django.http import JsonResponse
from django.urls import path

from .collector import service


def health(request):
    return JsonResponse({"service": settings.ROLE, "ok": True})


urlpatterns = [path("v1/<slug:kind>", service), path("health", health)]
