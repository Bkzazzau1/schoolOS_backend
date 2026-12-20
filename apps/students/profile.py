"""A student's full details beyond their name and class: where they come from,
their health, their other parent and who to call in an emergency.

The school office fills these in on the student's registration (the
`student_registration` sync record), and they are copied onto the canonical
Student when it is activated and on every later edit. Every one is optional:
a school can register a child today and fill in the rest when the family
brings it.

The same keys and choices are in the app (student_profile_options.dart).
"""

from typing import Any

from apps.core.errors import Rejected
from apps.core.identity import normalize_nin, normalize_phone
from apps.schools.places import LGA_MAX_LENGTH, STATE_LABELS, STATE_VALUES, clean_lga

RELIGIONS = ("Islam", "Christianity", "Other")
BLOOD_GROUPS = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")
GENOTYPES = ("AA", "AS", "AC", "SS", "SC", "CC")

#: (payload key, model field, longest it may be). Kept in the order the app
#: shows them.
TEXT_FIELDS = (
    ("nationality", "nationality", 60),
    ("allergies", "allergies", 500),
    ("medicalConditions", "medical_conditions", 1000),
    ("otherParentName", "other_parent_name", 200),
    ("otherParentRelationship", "other_parent_relationship", 60),
    ("otherParentOccupation", "other_parent_occupation", 120),
    ("emergencyName", "emergency_name", 200),
    ("emergencyRelationship", "emergency_relationship", 60),
)
CHOICE_FIELDS = (
    ("religion", "religion", RELIGIONS),
    ("bloodGroup", "blood_group", BLOOD_GROUPS),
    ("genotype", "genotype", GENOTYPES),
)
PHONE_FIELDS = (
    ("otherParentPhone", "other_parent_phone", "the other parent's phone"),
    ("emergencyPhone", "emergency_phone", "the emergency phone"),
)

#: Payload key -> model field, for everything on both StudentRegistration and
#: Student.
FIELD_NAMES = {
    **{key: field for key, field, _ in TEXT_FIELDS},
    **{key: field for key, field, _ in CHOICE_FIELDS},
    **{key: field for key, field, _ in PHONE_FIELDS},
    "stateOfOrigin": "state_of_origin",
    "lgaOfOrigin": "lga_of_origin",
    "nin": "nin",
}

#: The primary guardian's work. On the registration, then on their GuardianLink.
GUARDIAN_OCCUPATION_KEY = "guardianOccupation"
GUARDIAN_OCCUPATION_MAX = 120

ALL_KEYS = (*FIELD_NAMES, GUARDIAN_OCCUPATION_KEY)


def _given(payload: dict, existing: dict | None, key: str) -> str:
    """What the device sent for this key, or - when it sent nothing at all for
    it (an app from before these details existed) - what is already stored, so
    an older app editing a name never wipes a genotype it cannot see."""
    if key in payload:
        value = payload.get(key)
    else:
        value = (existing or {}).get(key, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise Rejected(f"{key} must be text.")
    return value.strip()


def clean(payload: dict, existing: dict | None) -> dict[str, Any]:
    """The student's details from a registration payload, checked. Raises
    Rejected with words for the school office when one is not valid."""
    cleaned: dict[str, Any] = {}
    for key, _field, longest in TEXT_FIELDS:
        value = _given(payload, existing, key)
        if len(value) > longest:
            raise Rejected(f"{key} is too long.")
        cleaned[key] = value
    for key, _field, choices in CHOICE_FIELDS:
        value = _given(payload, existing, key)
        if value and value not in choices:
            raise Rejected(f"{key} must be one of: {', '.join(choices)}.")
        cleaned[key] = value

    state = _given(payload, existing, "stateOfOrigin")
    if state and state not in STATE_VALUES:
        raise Rejected("Choose the state of origin from the list.")
    cleaned["stateOfOrigin"] = state
    lga = " ".join(_given(payload, existing, "lgaOfOrigin").split())
    if len(lga) > LGA_MAX_LENGTH:
        raise Rejected("lgaOfOrigin is too long.")
    cleaned["lgaOfOrigin"] = clean_lga(lga)

    nin = _given(payload, existing, "nin")
    if nin:
        nin = normalize_nin(nin)
        if nin is None:
            raise Rejected("The NIN must be exactly 11 digits.")
    cleaned["nin"] = nin

    for key, _field, words in PHONE_FIELDS:
        phone = _given(payload, existing, key)
        if phone:
            phone = normalize_phone(phone)
            if phone is None:
                raise Rejected(f"Enter {words} as an 11-digit Nigerian number, e.g. 08031234567.")
        cleaned[key] = phone

    occupation = _given(payload, existing, GUARDIAN_OCCUPATION_KEY)
    if len(occupation) > GUARDIAN_OCCUPATION_MAX:
        raise Rejected(f"{GUARDIAN_OCCUPATION_KEY} is too long.")
    cleaned[GUARDIAN_OCCUPATION_KEY] = occupation
    return cleaned


def model_values(payload: dict) -> dict[str, str]:
    """The model fields for StudentRegistration or Student, from a cleaned payload."""
    return {field: payload.get(key, "") or "" for key, field in FIELD_NAMES.items()}


def copy_onto(target, source) -> list[str]:
    """Copies every detail from one model instance to another (a registration
    onto its Student). Returns the field names, for update_fields."""
    for field in FIELD_NAMES.values():
        setattr(target, field, getattr(source, field))
    return list(FIELD_NAMES.values())


def serialize(student) -> dict[str, Any]:
    """The details of a canonical Student, as the API shows them."""
    shown = {key: getattr(student, field) for key, field in FIELD_NAMES.items()}
    shown["stateOfOriginLabel"] = STATE_LABELS.get(student.state_of_origin, "")
    return shown
