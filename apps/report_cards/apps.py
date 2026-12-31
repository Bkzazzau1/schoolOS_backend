from django.apps import AppConfig


class ReportCardsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.report_cards"
    label = "report_cards"
    verbose_name = "Report Cards"

    def ready(self):
        from apps.sync import registry

        from .handlers import HANDLERS

        for handler in HANDLERS:
            registry.register(handler)

        from . import signals  # noqa: F401

        # SkulGen Print reads report cards through this, never computing a result itself.
        from apps.designs.sources import register_report_card_reader

        from .print_source import read_for_print

        register_report_card_reader(read_for_print)
