from django.apps import AppConfig


class AdministrationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.administration"
    label = "administration"

    def ready(self):
        from apps.media import registry as media_registry
        from apps.media.bridges.schoollife import owner_kind_for_sync_entity
        from apps.schoollife.framework import SchoolLifeHandler
        from apps.sync import registry

        from .specs import DOCUMENT_RECORDS, INCIDENT_CASE, SPECS

        from .family_attendance import AttendanceEventHandler
        from .specs import ATTENDANCE_EVENTS

        for spec in SPECS:
            handler = AttendanceEventHandler if spec is ATTENDANCE_EVENTS else SchoolLifeHandler
            registry.register(handler(spec))

        from .staff_clock import PLACE_SPEC, ClockPlaceHandler, StaffClockHandler

        registry.register(StaffClockHandler())
        registry.register(ClockPlaceHandler(PLACE_SPEC))

        # A document record already tracked here (its own "document" field is a label a person types, per the
        # brief) can now reference a real uploaded file, without this record's own workflow changing: uploading a
        # file never sets its status by itself - see docs/MEDIA.md. A Principal-recorded incident case can now
        # reference real evidence photos the same way, without its own status or audit trail changing either -
        # evidence attaches to the case only, never to its own audit trail.
        for entity_type in (DOCUMENT_RECORDS.entity_type, INCIDENT_CASE.entity_type):
            media_registry.register(owner_kind_for_sync_entity(entity_type))
