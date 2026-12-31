from django.contrib import admin

from .models import PrintOrder, PrintPayment, PrintPriceBand, PrintProduct, PrintSchoolSetting


class PriceBandInline(admin.TabularInline):
    model = PrintPriceBand
    extra = 0
    fields = ("options_key", "min_quantity", "max_quantity", "unit_price_minor", "unit_cost_minor", "setup_minor",
              "delivery_minor", "rush_percent", "currency", "starts_on", "placeholder", "note")


@admin.register(PrintProduct)
class PrintProductAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "kind", "minimum_quantity", "is_active")
    inlines = [PriceBandInline]


@admin.register(PrintSchoolSetting)
class PrintSchoolSettingAdmin(admin.ModelAdmin):
    list_display = ("school", "enabled", "changed_at")
    readonly_fields = ("next_number",)


@admin.register(PrintOrder)
class PrintOrderAdmin(admin.ModelAdmin):
    """Orders move only through their own rules (states.py), so here they are read, never changed."""

    list_display = ("reference", "school", "state", "quantity", "total_minor", "created_at")
    list_filter = ("state",)

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PrintPayment)
class PrintPaymentAdmin(admin.ModelAdmin):
    """Payments are counted only by their own rules (payments.py): read here, never changed. Transfers are accepted
    or refused with `manage.py print_payments` until the console has it."""

    list_display = ("reference", "order", "method", "part", "status", "amount_minor", "currency", "created_at")
    list_filter = ("method", "status")
    search_fields = ("reference", "order__reference")

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
