from django.conf import settings
from django.http import JsonResponse
from django.urls import path

from .collector import service
from .views import api


def health(request):
    return JsonResponse({"service": settings.ROLE, "ok": True})


urlpatterns = [
    path("api/<slug:action>", api),
    path("v1/<slug:kind>", service),
    path("health", health),
]
