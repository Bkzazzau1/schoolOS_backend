from django.contrib import admin

from .models import (
    PrintOrder, PrintPackage, PrintPackageItem, PrintPayment, PrintPriceBand, PrintProduct, PrintSchoolPackage,
    PrintSchoolSetting, PrintServiceSetting,
)


class PriceBandInline(admin.TabularInline):
    model = PrintPriceBand
    extra = 0
    fields = ("options_key", "min_quantity", "max_quantity", "unit_price_minor", "unit_cost_minor", "setup_minor",
              "delivery_minor", "rush_percent", "currency", "starts_on", "placeholder", "note")


@admin.register(PrintProduct)
class PrintProductAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "kind", "minimum_quantity", "is_active")
    inlines = [PriceBandInline]


class PackageItemInline(admin.TabularInline):
    model = PrintPackageItem
    extra = 0
    fields = ("product", "per_pupil")


@admin.register(PrintPackage)
class PrintPackageAdmin(admin.ModelAdmin):
    """SkulGen's packages and how many of each product they include for each pupil, each term. Turn `placeholder`
    off only once SkulGen has set its real quantities (print.md 13)."""

    list_display = ("name", "code", "placeholder", "is_active", "position")
    inlines = [PackageItemInline]


@admin.register(PrintSchoolPackage)
class PrintSchoolPackageAdmin(admin.ModelAdmin):
    """A school's package for a term is given and changed in the console (Print, Packages), which checks the term
    is the school's: read here, never changed."""

    list_display = ("school", "term_name", "session_name", "package", "pupils", "assigned_at")
    list_filter = ("package",)
    search_fields = ("school__name", "term_name")

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PrintServiceSetting)
class PrintServiceSettingAdmin(admin.ModelAdmin):
    """The order deadline and delivery days. Changed on the console's Print board."""

    list_display = ("__str__", "changed_at")

    def has_add_permission(self, request):
        return not PrintServiceSetting.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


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
