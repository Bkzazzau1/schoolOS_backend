from django.apps import AppConfig


class PapersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.papers"
    label = "papers"

    def ready(self):
        from apps.media import registry as media_registry

        from .media_owner import owner_kind

        media_registry.register(owner_kind)
