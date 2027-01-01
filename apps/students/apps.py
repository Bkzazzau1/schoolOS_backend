from django.apps import AppConfig


class StudentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.students"
    label = "students"
    verbose_name = "SkulGen Students"

    def ready(self):
        from apps.media import registry as media_registry
        from apps.media.bridges.schoollife import owner_kind_for_sync_entity
        from apps.sync import registry

        from .handlers import HANDLERS, REGISTRATION_ENTITY
        from .parent_sync import HANDLER as PARENT_FAMILY_LINK_HANDLER
        from .student_sync import HANDLER as STUDENT_CLASS_LINK_HANDLER

        for handler in [
            *HANDLERS,
            PARENT_FAMILY_LINK_HANDLER,
            STUDENT_CLASS_LINK_HANDLER,
        ]:
            registry.register(handler)

        # A student's passport photograph belongs to their registration: the
        # office may add one as soon as the registration exists, before the
        # student is activated, and whoever may see the registration may see it.
        media_registry.register(owner_kind_for_sync_entity(REGISTRATION_ENTITY))

        # Register cross-domain hooks only after Django has loaded every app.
        from . import signals  # noqa: F401

        # SkulGen Print reads what a pupil's ID card shows through this (apps/designs/sources.py).
        from apps.designs.sources import register_id_card_reader

        from .print_source import id_card_holders, id_card_pupils

        register_id_card_reader(id_card_pupils, holders=id_card_holders)
