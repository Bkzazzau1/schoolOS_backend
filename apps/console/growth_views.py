"""Console Marketing > Growth: how SkulGen is growing, month by month (see apps.console.growth)."""

from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render

from .growth import DEFAULT_WINDOW, growth_report


@staff_member_required
def growth(request):
    try:
        months = int(request.GET.get("months", DEFAULT_WINDOW))
    except (TypeError, ValueError):
        months = DEFAULT_WINDOW
    return render(request, "console/growth.html", {"tab": "growth", **growth_report(months=months)})
