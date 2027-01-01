from django.apps import AppConfig


class PrintingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.printing"
    label = "printing"
    verbose_name = "SkulGen Print orders"

    def ready(self):
        from apps.billing import payment_routes
        from apps.media import registry

        from . import media_owner, payments
        from .constants import PAYSTACK_PREFIX

        # Paystack tells SkulGen of a print payment on the subscription webhook: our own prefix sends it here only.
        payment_routes.register(PAYSTACK_PREFIX, payments.settle_paystack)
        registry.register(media_owner.owner_kind)
        registry.register(media_owner.problem_owner_kind)
