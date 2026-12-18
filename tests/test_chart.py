from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from sentinel.control import trends
from sentinel.models import Event


@pytest.mark.django_db
def test_overview_independent_of_journal_page():
    now = timezone.now()
    rows = [
        Event(
            site="shop" if i <= 110 else "office",
            subject=uuid4(),
            sid=uuid4(),
            eid=uuid4(),
            op="read" if i % 2 else "login",
            observation={},
            evaluation={},
            rule=1,
            at=now,
            decision="allow",
            fallback=bool(i % 2),
        )
        for i in range(120)
    ]
    rows[0].at = now - timedelta(days=2)
    rows[1].at = now - timedelta(hours=2)
    Event.objects.bulk_create(rows)
    shop = Event.objects.filter(site="shop")
    day = trends(shop, "1440")
    assert len(day["series"]) == 24
    assert sum(x["total"] for x in day["series"]) == 110
    assert sum(x["logins"] for x in day["series"]) == 55
    assert sum(x["alerts"] for x in day["series"]) == 55
    half = trends(shop, "30")
    assert len(half["series"]) == 30
    assert sum(x["total"] for x in half["series"]) == 109
