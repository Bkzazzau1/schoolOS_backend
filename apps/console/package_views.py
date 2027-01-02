"""Packages and prices in the console (docs/contracts/feature-packages.md): what each package includes, its price per
student per term, and the sales brochure made from them.

A price is never edited: setting one closes the one in effect, so every bill can still say what it charged. A price
stays a placeholder (shown, never payable) until it is ticked as final.
"""

import base64
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.db.models import Max
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from apps.billing import features as catalog
from apps.billing import packages
from apps.billing.models import EnterpriseAgreement, FeaturePackage, PricingAuditEvent, PricingBracket
from apps.billing.pricing import ANNUAL_DISCOUNT_DENOMINATOR, ANNUAL_DISCOUNT_NUMERATOR

from .views import _minor_from_naira_input

#: School sizes the page prices every package for, so a change can be judged at a glance.
EXAMPLE_SIZES = (30, 100, 300, 600, 1000, 2000)


def _audit(request, action: str, package: FeaturePackage, **detail) -> None:
    PricingAuditEvent.objects.create(actor=request.user, action=action, target_type="feature_package",
                                     target_id=str(package.id), detail={"package": package.code, **detail})


def _whole_number(raw, what: str) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError(f"Enter {what} as a whole number.") from None
    if value < 1:
        raise ValueError(f"{what[0].upper()}{what[1:]} must be at least 1.")
    return value


def _set_price(request, package):
    per_student = _minor_from_naira_input(request.POST.get("per_student_naira", ""))
    minimum = _whole_number(request.POST.get("min_students", ""), "the fewest students charged for")
    approved = request.POST.get("approved") == "on"
    price = packages.set_price(package, per_student_minor=per_student, min_students=minimum, approved=approved,
                               actor=request.user)
    _audit(request, "package_price_set", package, perStudentMinor=per_student, minStudents=minimum,
           approved=approved, priceId=str(price.id))
    return f"{package.name}: new price in effect from now{'' if approved else ' (a placeholder: nobody can pay it)'}."


def _set_features(request):
    allowed = catalog.sellable_codes()
    changed = []
    with transaction.atomic():
        for package in FeaturePackage.objects.select_for_update().filter(is_active=True):
            chosen = sorted(set(request.POST.getlist(f"features-{package.id}")) & allowed)
            if chosen != sorted(set(package.features or []) & allowed):
                _audit(request, "package_features_set", package, before=sorted(package.features or []), after=chosen)
                package.features = chosen
                package.save(update_fields=["features", "updated_at"])
                changed.append(package.name)
    return f"Saved what {', '.join(changed)} include." if changed else "Nothing changed."


def _set_details(request, package):
    name = request.POST.get("name", "").strip()
    if not name or len(name) > 60:
        raise ValueError("A package needs a name of at most 60 letters.")
    summary = request.POST.get("summary", "").strip()[:240]
    position = _whole_number(request.POST.get("position", package.position or 1), "its place in the list")
    _audit(request, "package_details_set", package, name=name, summary=summary, position=position)
    package.name, package.summary, package.position = name, summary, position
    package.save(update_fields=["name", "summary", "position", "updated_at"])
    return f"Saved {name}."


def _new_package(request):
    name = request.POST.get("name", "").strip()
    code = slugify(request.POST.get("code", "") or name)[:32]
    if not name or not code:
        raise ValueError("A new package needs a name.")
    if FeaturePackage.objects.filter(code=code).exists():
        raise ValueError(f"There is already a package called {code}.")
    position = (FeaturePackage.objects.aggregate(top=Max("position"))["top"] or 0) + 1
    package = FeaturePackage.objects.create(code=code, name=name[:60], position=position)
    _audit(request, "package_created", package, name=package.name)
    return f"Added {package.name}. Give it a price and tick what it includes."


def _retire(request, package, active: bool):
    package.is_active = active
    package.save(update_fields=["is_active", "updated_at"])
    _audit(request, "package_restored" if active else "package_retired", package)
    return (f"{package.name} can be chosen again." if active else
            f"{package.name} can no longer be chosen. Schools that paid for it keep it until their paid time ends.")


@staff_member_required
def packages_page(request):
    if request.method == "POST":
        action = request.POST.get("action")
        package = (get_object_or_404(FeaturePackage, id=request.POST.get("package_id"))
                   if action in ("price", "details", "retire", "restore") else None)
        try:
            if action == "price":
                note = _set_price(request, package)
            elif action == "features":
                note = _set_features(request)
            elif action == "details":
                note = _set_details(request, package)
            elif action == "new":
                note = _new_package(request)
            elif action in ("retire", "restore"):
                note = _retire(request, package, active=action == "restore")
            else:
                raise ValueError("Unknown action.")
            messages.success(request, note)
        except (ValueError, packages.PackageProblem) as problem:
            messages.error(request, getattr(problem, "message", str(problem)))
        return redirect(reverse("console:pricing"))
    return render(request, "console/packages.html", _context())


def _context() -> dict:
    now = timezone.now()
    rows = []
    for package in FeaturePackage.objects.order_by("-is_active", "position", "name"):
        price = packages.current_price(package, now)
        rows.append({
            "package": package,
            "price": price,
            "history": list(package.prices.order_by("-effective_from")[:8]),
            "examples": _examples(price),
            "includes": packages.package_features(package),
        })
    active = [row for row in rows if row["package"].is_active]
    groups = []
    for group in catalog.GROUPS:
        items = [f for f in catalog.FEATURES if f.group == group]
        if items:
            groups.append({"name": group, "features": [
                {"feature": f, "cells": [
                    {"package_id": row["package"].id, "name": row["package"].name,
                     "on": f.core or f.code in row["includes"]} for row in active]} for f in items]})
    return {
        "rows": rows,
        "active": active,
        "groups": groups,
        "core": [f for f in catalog.FEATURES if f.core],
        "add_ons": [f for f in catalog.FEATURES if f.add_on],
        "example_sizes": EXAMPLE_SIZES,
        "old_bands": PricingBracket.objects.order_by("min_students", "-effective_from")[:40],
        "agreements": EnterpriseAgreement.objects.select_related("school", "school__organization")
        .order_by("-effective_from")[:30],
        "audit_events": PricingAuditEvent.objects.all()[:30],
        "now": now,
    }


def _examples(price) -> list[dict]:
    if price is None:
        return []
    result = []
    for size in EXAMPLE_SIZES:
        term = price.per_student_minor * max(size, price.min_students)
        year = term * 3 * ANNUAL_DISCOUNT_NUMERATOR // ANNUAL_DISCOUNT_DENOMINATOR
        result.append({"students": size, "term": term, "year": year})
    return result


@staff_member_required
def brochure(request):
    """The sales brochure: every feature, the packages and (only final) prices, as a PDF to print or send."""
    from apps.designs.pdf import RendererUnavailable, html_to_pdf

    html = render_to_string("console/brochure.html", brochure_context())
    if request.GET.get("format") == "html":
        return HttpResponse(html)
    try:
        pdf = html_to_pdf(html)
    except RendererUnavailable:
        return HttpResponse("This server cannot make PDFs. Open ?format=html and print it instead.", status=503,
                            content_type="text/plain")
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="SkulGen features and packages.pdf"'
    return response


def naira(minor: int) -> str:
    whole, kobo = divmod(int(minor), 100)
    return f"₦{whole:,}" if not kobo else f"₦{whole:,}.{kobo:02d}"


def _logo() -> str:
    """The SkulGen logo as a data: address (a PDF here may load nothing from outside itself)."""
    path = Path(settings.BASE_DIR) / "website" / "assets" / "logo-horizontal.png"
    try:
        return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
    except OSError:
        return ""


def brochure_context() -> dict:
    rows = []
    for package, price in packages.choosable():
        final = price if price.approved else None
        rows.append({"package": package, "price": final, "price_text": naira(final.per_student_minor) if final else "",
                     "includes": packages.package_features(package)})
    groups = []
    for group in catalog.GROUPS:
        items = [f for f in catalog.FEATURES if f.group == group and not f.add_on]
        if items:
            groups.append({"name": group, "features": [
                {"feature": f, "cells": [f.core or f.code in row["includes"] for row in rows]} for f in items]})
    return {"rows": rows, "groups": groups, "add_ons": [f for f in catalog.FEATURES if f.add_on],
            "today": timezone.localdate(), "logo": _logo()}
