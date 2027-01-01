"""A fault in the server's own handler code refuses that one change instead of answering 500: the app treats a
500 as "offline" and would hold every later change from the phone behind it for ever."""

from unittest import mock

from django.contrib.auth import get_user_model
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APITestCase

from apps.schools.models import Membership, Role, School
from apps.sync import registry
from apps.sync.models import MutationLog, SyncRecord

User = get_user_model()
PUSH = "/api/v1/sync/push/"


class _Broken(registry.EntityHandler):
    entity_type = "broken_thing"
    roles = frozenset({Role.PROPRIETOR})

    def after_write(self, ctx, stored):
        raise ValueError("a bug")


class _Forbidding(registry.EntityHandler):
    entity_type = "forbidding_thing"
    roles = frozenset({Role.PROPRIETOR})

    def authorize(self, ctx):
        raise PermissionDenied("Not for you.")


class PushFaultTests(APITestCase):
    def setUp(self):
        self.school = School.objects.create(name="A", slug="a-faults")
        self.user = User.objects.create_user("owner@faults.ng", "a-long-test-password-1")
        self.owner = Membership.objects.create(user=self.user, school=self.school, role=Role.PROPRIETOR)
        self.client.force_authenticate(self.user)

    def push(self, entity_type, mutation_id, entity_id="e1"):
        return self.client.post(PUSH, {
            "id": mutation_id, "tenantId": str(self.school.id), "membershipId": str(self.owner.id),
            "entityType": entity_type, "entityId": entity_id, "operation": "create", "payload": {"title": "x"},
        }, format="json")

    def test_a_handler_fault_refuses_that_change_and_keeps_nothing(self):
        real_get = registry.get
        with mock.patch.object(registry, "get", lambda t: _Broken() if t == "broken_thing" else real_get(t)), \
                self.assertLogs("apps.sync.services", level="ERROR"):
            refused = self.push("broken_thing", "m1")
        self.assertEqual(refused.status_code, 422)
        self.assertEqual(refused.json()["disposition"], "rejected")
        self.assertIn("could not save this change", refused.json()["message"])
        # Nothing half-written, and not remembered: the same change is judged afresh once the fault is fixed.
        self.assertFalse(SyncRecord.objects.filter(entity_type="broken_thing").exists())
        self.assertFalse(MutationLog.objects.filter(mutation_id="m1").exists())

    def test_the_next_change_from_the_phone_still_goes_through(self):
        real_get = registry.get
        with mock.patch.object(registry, "get", lambda t: _Broken() if t == "broken_thing" else real_get(t)), \
                self.assertLogs("apps.sync.services", level="ERROR"):
            self.push("broken_thing", "m1")
        with self.settings(SYNC_ALLOW_UNLISTED_ENTITY_TYPES=True):
            self.assertEqual(self.push("some_future_thing", "m2").status_code, 200)

    def test_a_deliberate_refusal_from_a_handler_is_still_a_403(self):
        real_get = registry.get
        with mock.patch.object(registry, "get", lambda t: _Forbidding() if t == "forbidding_thing" else real_get(t)):
            self.assertEqual(self.push("forbidding_thing", "m3").status_code, 403)
