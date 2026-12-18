from django.conf import settings
from django.http import JsonResponse
from django.urls import path


def health(request):
    return JsonResponse({"service": settings.ROLE, "ok": True})


urlpatterns = [path("health", health)]
