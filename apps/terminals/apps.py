from django.apps import AppConfig


class TerminalsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.terminals"

    def ready(self):
        from django.db.models.signals import post_save

        from apps.schools.models import Membership
        from apps.sync import registry

        from .entities import GateDayHandler, GateNumbersHandler, GateOrderHandler, GateStatusHandler, GateTerminalHandler
        from .numbers import staff_changed

        for handler in (GateTerminalHandler(), GateOrderHandler(), GateNumbersHandler(), GateDayHandler(), GateStatusHandler()):
            registry.register(handler)
        post_save.connect(staff_changed, sender=Membership, dispatch_uid="terminals_staff_changed")
