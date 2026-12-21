from django import template
from django.utils import timezone
from django.utils.timesince import timesince

from apps.core.money import format_money

register = template.Library()


@register.filter
def money(amount_minor, currency="NGN"):
    if amount_minor is None:
        return "-"
    return format_money(amount_minor, currency)


_STATUS_TONE = {
    "trial": "tone-info",
    "active": "tone-good",
    "past_due": "tone-warn",
    "grace": "tone-warn",
    "restricted": "tone-serious",
    "suspended": "tone-critical",
    "cancelled": "tone-muted",
    "open": "tone-info",
    "frozen": "tone-good",
    "needs_review": "tone-warn",
    "corrected": "tone-muted",
}


@register.filter
def status_tone(status):
    return _STATUS_TONE.get(status, "tone-muted")


@register.simple_tag(takes_context=True)
def nav_active(context, *url_names):
    """"active" when the current view's URL name is one of url_names - lets the
    nav bar show which section an operator is in, including a detail page
    (e.g. a school's discount page) nested under a top-level tab."""
    match = context.get("request") and context["request"].resolver_match
    return "active" if match and match.url_name in url_names else ""


@register.filter
def ago(moment, never="never"):
    """"3 days ago" (one unit only), "just now", or ``never`` for no time at all."""
    if not moment:
        return never
    if (timezone.now() - moment).total_seconds() < 60:
        return "just now"
    return f"{timesince(moment, depth=1)} ago"


@register.filter
def label(value):
    """A stored code such as "past_due" or "pendingActivation" as plain words."""
    text = str(value or "")
    spaced = "".join(f" {ch.lower()}" if ch.isupper() else ch for ch in text).replace("_", " ").strip()
    return spaced[:1].upper() + spaced[1:]


def _detail(event) -> dict:
    return event.detail if isinstance(getattr(event, "detail", None), dict) else {}


@register.filter
def event_note(event):
    """The one line worth showing about an account history event."""
    detail = _detail(event)
    return detail.get("reason") or detail.get("name") or detail.get("schoolName") or ""


@register.filter
def event_by(event):
    actor = getattr(event, "actor", None)
    return getattr(actor, "email", "") or _detail(event).get("by") or "-"
