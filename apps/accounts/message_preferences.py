"""GET/PUT me/messages/ - how SkulGen itself may reach the signed-in person.

    {"phone": "08031234567", "marketingEmails": true, "marketingSms": true,
     "email": "ada@example.com", "emailUsable": true}

``phone`` is the number they want SkulGen's texts on; empty means "the number my
school has for me". The two switches are SkulGen's own news and offers by email
and by SMS (apps.announcements campaigns marked as marketing). Messages from
their school, and service notices, are not affected by them.
"""

from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.identity import normalize_phone


def _answer(user) -> dict:
    email = user.email or ""
    return {
        "phone": user.phone,
        "marketingEmails": user.marketing_emails,
        "marketingSms": user.marketing_sms,
        "email": "" if email.endswith(".invalid") else email,
        "emailUsable": "@" in email and not email.endswith(".invalid"),
    }


class MessagePreferencesView(APIView):
    def get(self, request):
        return Response(_answer(request.user))

    def put(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        user = request.user
        changed = []
        if "phone" in data:
            raw = data.get("phone") or ""
            if not isinstance(raw, str):
                raise ValidationError({"message": "Enter your phone number as 11 digits, e.g. 08031234567."})
            phone = normalize_phone(raw) if raw.strip() else ""
            if phone is None:
                raise ValidationError({"message": "Enter your phone number as 11 digits, e.g. 08031234567."})
            user.phone = phone
            changed.append("phone")
        for key, field in (("marketingEmails", "marketing_emails"), ("marketingSms", "marketing_sms")):
            if key in data:
                if not isinstance(data[key], bool):
                    raise ValidationError({"message": f"{key} must be true or false."})
                setattr(user, field, data[key])
                changed.append(field)
        if changed:
            user.save(update_fields=changed)
        return Response(_answer(user))
