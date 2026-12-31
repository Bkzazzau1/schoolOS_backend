from django.contrib import admin

from .models import SchoolDesignVersion


@admin.register(SchoolDesignVersion)
class SchoolDesignVersionAdmin(admin.ModelAdmin):
    """Read only: a published version is never changed."""

    list_display = ("design_id", "number", "school", "published_at")
    list_filter = ("product",)
    search_fields = ("design_id", "school__name")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
