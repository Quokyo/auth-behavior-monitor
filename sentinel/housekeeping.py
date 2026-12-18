from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import bridge, pilot
from .models import Access, Event, Intent, Rate, Setting, Termination, Trail


def cleanup():
    now = timezone.now()
    cutoff = now - timedelta(days=30)
    pilot.cleanup(now)
    for key in Intent.objects.filter(status="open", expires__lt=now).values_list("pk", flat=True)[
        :100
    ]:
        with transaction.atomic():
            item = Intent.objects.select_for_update().filter(pk=key, status="open").first()
            if item:
                bridge.finish(item.ticket, "expired")
                item.status = "expired"
                item.save()
    Intent.objects.filter(expires__lt=now - timedelta(days=1)).delete()
    Rate.objects.filter(window__lt=now - timedelta(hours=1)).delete()
    Setting.objects.filter(name__startswith="purged:", updated__lt=now - timedelta(days=8)).delete()
    Setting.objects.filter(name__startswith="stop:", updated__lt=now - timedelta(days=2)).delete()
    Access.objects.filter(expires__lt=cutoff).delete()
    Termination.objects.filter(created__lt=cutoff).delete()
    Trail.objects.filter(at__lt=cutoff).delete()
    Event.objects.filter(at__lt=cutoff).delete()
