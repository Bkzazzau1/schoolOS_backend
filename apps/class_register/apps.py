from django.apps import AppConfig


class ClassRegisterConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.class_register"
    label = "class_register"
    verbose_name = "Class register"

    def ready(self):
        from apps.sync import registry

        from .handlers import HANDLERS

        for handler in HANDLERS:
            registry.register(handler)
