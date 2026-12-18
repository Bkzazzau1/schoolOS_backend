from datetime import timedelta

from django.db import models, transaction
from django.utils import timezone


class SignInLock(models.Model):
    """Wrong-password attempts against one sign-in name on the union sign-in
    page, and the lock they earn.

    Kept in the database, not the cache: the cache is per-process unless
    Redis is configured, and a lock that only one of several workers knows
    about is no lock.

    Keyed by the name that was typed - whether or not such an account exists -
    so the page behaves identically for a real administrator and a made-up
    address, and never tells a stranger which is which.
    """

    MAX_FAILURES = 5
    WINDOW = timedelta(minutes=15)
    LOCK_FOR = timedelta(minutes=15)

    name = models.CharField(max_length=254, unique=True)
    failures = models.PositiveSmallIntegerField(default=0)
    window_started_at = models.DateTimeField(null=True, blank=True)
    locked_until = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.name}: {self.failures} failed"

    @staticmethod
    def _key(name: str) -> str:
        return (name or "").strip().lower()[:254]

    @classmethod
    def minutes_locked(cls, name: str, *, now=None) -> int:
        """Whole minutes left on a lock for this name, 0 when it is free."""
        now = now or timezone.now()
        row = cls.objects.filter(name=cls._key(name)).first()
        if row is None or row.locked_until is None or row.locked_until <= now:
            return 0
        return max(1, -(-int((row.locked_until - now).total_seconds()) // 60))

    @classmethod
    @transaction.atomic
    def record_failure(cls, name: str, *, now=None) -> int:
        """Counts one wrong attempt. Returns the minutes locked for, or 0."""
        now = now or timezone.now()
        key = cls._key(name)
        if not key:
            return 0
        row, _ = cls.objects.select_for_update().get_or_create(name=key)
        if row.window_started_at is None or now - row.window_started_at > cls.WINDOW:
            row.window_started_at = now
            row.failures = 0
        row.failures += 1
        if row.failures >= cls.MAX_FAILURES:
            row.locked_until = now + cls.LOCK_FOR
            row.failures = 0
            row.window_started_at = None
        row.save()
        return cls.minutes_locked(key, now=now)

    @classmethod
    def clear(cls, name: str) -> None:
        cls.objects.filter(name=cls._key(name)).delete()
