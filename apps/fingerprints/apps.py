from django.apps import AppConfig


class FingerprintsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.fingerprints"
    label = "fingerprints"
    verbose_name = "Fingerprint readers"

    def ready(self):
        from apps.sync import registry

        from .handlers import HANDLERS

        for handler in HANDLERS:
            registry.register(handler)
