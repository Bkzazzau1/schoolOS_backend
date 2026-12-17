"""The web page for deleting a SkulGen account without the app.

  /account/delete/   sign in with the login ID and password, confirm, done

Google Play requires a way to delete an account that works without installing
the app; this is it. It runs the very same function the app's own "Delete
account" button calls (apps/accounts/deletion.py), so the rules are identical.
"""

import hashlib

from django.core.cache import cache
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from rest_framework.exceptions import APIException, ValidationError

from .deletion import SUPPORT_EMAIL, delete_account
from .identity import resolve_login_user

MAX_ATTEMPTS = 10          # per address and login ID
ATTEMPT_WINDOW = 15 * 60   # seconds
WRONG = "The login ID or password is not correct."


def _too_many_attempts(request, identifier: str) -> bool:
    digest = hashlib.sha256(identifier.strip().casefold().encode("utf-8")).hexdigest()[:16]
    key = f"account-delete-web:{request.META.get('REMOTE_ADDR', '')}:{digest}"
    cache.add(key, 0, ATTEMPT_WINDOW)
    try:
        return cache.incr(key) > MAX_ATTEMPTS
    except ValueError:
        return False


def _message(error: APIException) -> str:
    detail = error.detail
    if isinstance(detail, dict):
        parts = []
        for value in detail.values():
            parts.extend(value if isinstance(value, list) else [value])
        return " ".join(str(part) for part in parts)
    return str(detail)


@never_cache
def delete_account_page(request):
    context = {"error": "", "identifier": "", "support_email": SUPPORT_EMAIL}
    if request.method != "POST":
        return render(request, "accounts/delete.html", context)

    identifier = request.POST.get("identifier", "")
    password = request.POST.get("password", "")
    context["identifier"] = identifier
    if _too_many_attempts(request, identifier):
        context["error"] = "Too many attempts. Please wait a while and try again."
        return render(request, "accounts/delete.html", context, status=429)
    if request.POST.get("confirm") != "yes":
        context["error"] = "Tick the box to confirm that you want to delete your account."
        return render(request, "accounts/delete.html", context, status=400)

    user = resolve_login_user(identifier)
    if user is None or not user.is_active or not user.check_password(password):
        context["error"] = WRONG
        return render(request, "accounts/delete.html", context, status=400)
    try:
        delete_account(user, password)
    except ValidationError:
        context["error"] = WRONG
        return render(request, "accounts/delete.html", context, status=400)
    except APIException as error:
        context["error"] = _message(error)
        return render(request, "accounts/delete.html", context, status=error.status_code)
    return render(request, "accounts/delete_done.html", context)
