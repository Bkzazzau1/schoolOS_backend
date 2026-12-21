from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from django.contrib.auth.models import update_last_login
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework_simplejwt.tokens import RefreshToken

from .identity import resolve_login_user


class SchoolOSTokenSerializer(serializers.Serializer):
    """Authenticate email, student admission ID, or parent phone number."""

    identifier = serializers.CharField(required=False, allow_blank=False, write_only=True)
    # Backward compatibility for app versions that still send {email, password}.
    email = serializers.CharField(required=False, allow_blank=False, write_only=True)
    password = serializers.CharField(trim_whitespace=False, write_only=True)

    def validate(self, attrs):
        identifier = attrs.get("identifier") or attrs.get("email")
        if not identifier:
            raise AuthenticationFailed("Enter your SkulGen login ID.")
        user = resolve_login_user(identifier)
        if user is None or not user.is_active or not user.check_password(attrs["password"]):
            raise AuthenticationFailed("The login ID or password is not correct.")

        # Imported here: apps.organizations.closure reaches apps.billing, which this
        # module must not load at import time.
        from apps.organizations.closure import closed_access_message

        # Right password, but everything this person belonged to was closed by
        # SkulGen: say so (a 403 - the app shows its words; a 401 would read as a
        # wrong password) rather than sign them in to an empty account.
        closed = closed_access_message(user)
        if closed:
            raise PermissionDenied(closed)
        update_last_login(None, user)

        refresh = RefreshToken.for_user(user)
        refresh["cv"] = user.credential_version
        return {
            "access": str(refresh.access_token),
            "refresh": str(refresh),
        }


def complete_initial_password(user, new_password) -> None:
    if not user.must_change_password:
        return
    if not isinstance(new_password, str) or not new_password:
        raise ValidationError({"newPassword": "Enter a new password."})
    if user.check_password(new_password):
        raise ValidationError(
            {"newPassword": "Choose a password different from your temporary password."}
        )
    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        raise ValidationError({"newPassword": list(exc.messages)}) from exc

    user.set_password(new_password)
    user.must_change_password = False
    user.save(update_fields=["password", "must_change_password"])
