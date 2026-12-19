"""Where a school is: one of Nigeria's 36 states or the FCT, and its local
government area (LGA).

The state comes from this fixed list, so schools can be grouped by it reliably.
The LGA is typed by the owner, because Nigeria has 774 of them and their spellings
vary ("Ifako-Ijaiye", "Ifako Ijaiye"); grouping by LGA ignores case and spacing.
"""

import re

STATES: list[tuple[str, str]] = [
    ("abia", "Abia"),
    ("adamawa", "Adamawa"),
    ("akwa_ibom", "Akwa Ibom"),
    ("anambra", "Anambra"),
    ("bauchi", "Bauchi"),
    ("bayelsa", "Bayelsa"),
    ("benue", "Benue"),
    ("borno", "Borno"),
    ("cross_river", "Cross River"),
    ("delta", "Delta"),
    ("ebonyi", "Ebonyi"),
    ("edo", "Edo"),
    ("ekiti", "Ekiti"),
    ("enugu", "Enugu"),
    ("fct", "FCT Abuja"),
    ("gombe", "Gombe"),
    ("imo", "Imo"),
    ("jigawa", "Jigawa"),
    ("kaduna", "Kaduna"),
    ("kano", "Kano"),
    ("katsina", "Katsina"),
    ("kebbi", "Kebbi"),
    ("kogi", "Kogi"),
    ("kwara", "Kwara"),
    ("lagos", "Lagos"),
    ("nasarawa", "Nasarawa"),
    ("niger", "Niger"),
    ("ogun", "Ogun"),
    ("ondo", "Ondo"),
    ("osun", "Osun"),
    ("oyo", "Oyo"),
    ("plateau", "Plateau"),
    ("rivers", "Rivers"),
    ("sokoto", "Sokoto"),
    ("taraba", "Taraba"),
    ("yobe", "Yobe"),
    ("zamfara", "Zamfara"),
]

STATE_VALUES = frozenset(value for value, _ in STATES)
STATE_LABELS = dict(STATES)

LGA_MAX_LENGTH = 100

# Other ways people write a state in an address.
_ALIASES = {
    "abuja": "fct",
    "fct": "fct",
    "federal capital territory": "fct",
    "nassarawa": "nasarawa",
}


def clean_lga(value: str | None) -> str:
    """The LGA as typed, with spacing tidied: "  kaduna   north " -> "kaduna north"."""
    return " ".join((value or "").split())[:LGA_MAX_LENGTH]


def lga_key(value: str | None) -> str:
    """What two spellings of the same LGA have in common, for grouping them."""
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def set_place(school, *, state: str | None, lga: str | None) -> None:
    """Records which state and LGA a school is in. Raises ValueError for a state
    not on the list; an empty state or LGA clears it."""
    state = (state or "").strip()
    if state and state not in STATE_VALUES:
        raise ValueError("Choose the school's state from the list.")
    school.state = state
    school.lga = clean_lga(lga)
    school.save(update_fields=["state", "lga"])


def guess_state(text: str | None) -> str:
    """The state an address names, or "" when it names none or more than one.

    Used once, to fill in the state of schools created before the state was asked
    for, from the free-text location they were given. Never guesses between two.
    """
    words = " " + re.sub(r"[^a-z]+", " ", (text or "").lower()) + " "
    found = set()
    for value, label in STATES:
        if f" {label.lower()} " in words and value != "fct":
            found.add(value)
    for alias, value in _ALIASES.items():
        if f" {alias} " in words:
            found.add(value)
    return found.pop() if len(found) == 1 else ""
