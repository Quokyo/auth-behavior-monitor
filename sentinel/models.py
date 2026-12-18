import uuid

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


class Setting(models.Model):
    name = models.CharField(max_length=100, primary_key=True)
    data = models.JSONField(default=dict)
    updated = models.DateTimeField(auto_now=True)


class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="identity")
    subject = models.UUIDField(default=uuid.uuid4, unique=True)
    group = models.CharField(max_length=1, blank=True)
    participant = models.CharField(max_length=64, blank=True)
    confirmed_at = models.DateTimeField(null=True)
    otp = models.TextField(blank=True)
    last_step = models.BigIntegerField(default=-1)
    extra = models.JSONField(default=dict)


class Access(models.Model):
    sid = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    started = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    expires = models.DateTimeField()
    revoked = models.DateTimeField(null=True)
    device = models.CharField(max_length=96)
    context = models.JSONField(default=dict)


class Policy(models.Model):
    site = models.CharField(max_length=16)
    version = models.PositiveIntegerField()
    rules = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "version"], name="one_policy_version")
        ]


class Event(models.Model):
    site = models.CharField(max_length=16)
    eid = models.UUIDField()
    subject = models.UUIDField()
    sid = models.UUIDField()
    op = models.CharField(max_length=20)
    at = models.DateTimeField()
    received = models.DateTimeField(auto_now_add=True)
    observation = models.JSONField()
    evaluation = models.JSONField()
    decision = models.CharField(max_length=16)
    outcome = models.CharField(max_length=20, default="pending")
    actual = models.CharField(max_length=16, blank=True)
    rule = models.PositiveIntegerField()
    fallback = models.BooleanField(default=False)
    trusted = models.BooleanField(default=False)
    reviewed = models.CharField(max_length=16, default="new")
    label = models.CharField(max_length=16, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "eid"], name="one_delivery")]
        indexes = [
            models.Index(fields=["site", "subject", "-at"]),
            models.Index(fields=["site", "sid"]),
            models.Index(fields=["-at"]),
        ]


class Trail(models.Model):
    at = models.DateTimeField(auto_now_add=True)
    actor = models.CharField(max_length=64)
    verb = models.CharField(max_length=64)
    site = models.CharField(max_length=16, blank=True)
    ref = models.CharField(max_length=64, blank=True)
    note = models.CharField(max_length=400, blank=True)


class Delivery(models.Model):
    created = models.DateTimeField(auto_now_add=True)
    subject = models.UUIDField(null=True)
    data = models.JSONField()
    attempts = models.PositiveIntegerField(default=0)
    retry = models.DateTimeField(default=timezone.now)


class Termination(models.Model):
    site = models.CharField(max_length=16)
    sid = models.UUIDField()
    created = models.DateTimeField(auto_now_add=True)
    confirmed = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "sid"], name="unique_stop")]


class Research(models.Model):
    created = models.DateTimeField(auto_now_add=True)
    seed = models.PositiveIntegerField()
    result = models.JSONField()
    artifact = models.JSONField(default=dict)
    active = models.BooleanField(default=False)
    model_digest = models.CharField(max_length=64, blank=True)
    journal = models.BinaryField(default=bytes)
    journal_digest = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["active"], condition=models.Q(active=True), name="one_observer"
            )
        ]


class Rate(models.Model):
    token = models.CharField(max_length=64, primary_key=True)
    window = models.DateTimeField(default=timezone.now)
    count = models.PositiveIntegerField(default=0)


class Intent(models.Model):
    """Short-lived server-side binding between proof, session, decision and operation."""

    key = models.UUIDField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    binding = models.CharField(max_length=64)
    expires = models.DateTimeField()
    ticket = models.JSONField()
    status = models.CharField(max_length=12, default="open")
    tries = models.PositiveIntegerField(default=0)


class Purchase(models.Model):
    number = models.UUIDField(primary_key=True, default=uuid.uuid4)
    buyer = models.ForeignKey(User, on_delete=models.CASCADE)
    at = models.DateTimeField(auto_now_add=True)
    total = models.PositiveIntegerField()
    items = models.JSONField()
    location = models.CharField(max_length=80)
    cancelled = models.BooleanField(default=False)


class Document(models.Model):
    ref = models.UUIDField(primary_key=True, default=uuid.uuid4)
    author = models.ForeignKey(User, on_delete=models.CASCADE)
    updated = models.DateTimeField(auto_now=True)
    title = models.CharField(max_length=96)
    body = models.TextField()
    shared = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)


class PilotInvitation(models.Model):
    """Console only. The plaintext invitation is returned once and never stored."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    digest = models.CharField(max_length=64, unique=True)
    group = models.CharField(max_length=1)
    research = models.ForeignKey(Research, on_delete=models.PROTECT)
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField()
    study_end = models.BigIntegerField()
    public = models.BooleanField(default=False)
    retire_at = models.DateTimeField(null=True, db_index=True)


class PilotEnrollment(models.Model):
    invitation = models.ForeignKey(
        PilotInvitation, related_name="enrollments", on_delete=models.CASCADE
    )
    site = models.CharField(max_length=16)
    subject = models.UUIDField()
    confirmed_at = models.DateTimeField(default=timezone.now)
    version = models.CharField(max_length=16)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "subject"], name="one_pilot_subject"),
            models.UniqueConstraint(fields=["site", "invitation"], name="one_pilot_use"),
        ]


class PilotLabel(models.Model):
    event = models.OneToOneField(Event, related_name="pilot_label", on_delete=models.CASCADE)
    source = models.CharField(max_length=12)
    revision = models.PositiveIntegerField()
    updated = models.DateTimeField(auto_now=True)


class PilotEntry(models.Model):
    """Each site stores its own blind review list, including pending label deliveries."""

    eid = models.UUIDField(primary_key=True)
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE)
    at = models.DateTimeField()
    op = models.CharField(max_length=12)
    label = models.CharField(max_length=16, blank=True)
    source = models.CharField(max_length=12, blank=True)
    revision = models.PositiveIntegerField(default=0)
    pending = models.BooleanField(default=False, db_index=True)
    retry = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveIntegerField(default=0)


class PilotRemoval(models.Model):
    """Durable withdrawals on sites, outstanding deletion requests on the console."""

    site = models.CharField(max_length=16)
    subject = models.UUIDField()
    created = models.DateTimeField(auto_now_add=True)
    retry = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "subject"], name="one_pilot_removal"),
        ]
