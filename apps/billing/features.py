"""Every feature SkulGen gives a school, as it is sold and listed (docs/contracts/feature-packages.md).

This is the one list behind the app's Subscription page, the console's packages, the website's features page and the
sales brochure. A feature is what a school owner would recognise ("Report cards", "Payroll"), not a screen: each one
names the app screens it covers (apps.access.catalog keys), the kinds of saved work it covers (sync entity types),
and the locks it carries (apps.billing.premium_access codes).

- `core` features are in every package and never hidden: a school keeps its own records whatever it pays.
- `add_on` features are sold separately (ordered from SkulGen) and never part of a package.
- Only what works for a real school is listed. A screen that belongs to no feature here is never hidden.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Feature:
    code: str
    name: str
    #: One plain sentence for a school owner.
    summary: str
    group: str
    activities: tuple[str, ...] = ()
    entity_types: tuple[str, ...] = ()
    locks: tuple[str, ...] = ()
    core: bool = False
    add_on: bool = False


# The list itself, kept apart so it reads as one table (it needs Feature, defined above).
from .features_list import FEATURES, GROUPS  # noqa: E402

BY_CODE: dict[str, "Feature"] = {}
_BY_ACTIVITY: dict[str, "Feature"] = {}
_BY_ENTITY: dict[str, "Feature"] = {}
_BY_LOCK: dict[str, "Feature"] = {}


def _index() -> None:
    for feature in FEATURES:
        if feature.code in BY_CODE:
            raise ValueError(f"Duplicate feature code: {feature.code}")
        if feature.group not in GROUPS:
            raise ValueError(f"{feature.code}: unknown group {feature.group!r}")
        BY_CODE[feature.code] = feature
        for index, keys in ((_BY_ACTIVITY, feature.activities), (_BY_ENTITY, feature.entity_types),
                            (_BY_LOCK, feature.locks)):
            for key in keys:
                if key in index:
                    raise ValueError(f"{key} is in both {index[key].code} and {feature.code}")
                index[key] = feature


def core_codes() -> frozenset[str]:
    return frozenset(f.code for f in FEATURES if f.core)


def sellable_codes() -> frozenset[str]:
    """What a package may include: everything that is neither in every package already nor sold separately."""
    return frozenset(f.code for f in FEATURES if not f.core and not f.add_on)


def feature_for_activity(key: str) -> "Feature | None":
    return _BY_ACTIVITY.get(key)


def feature_for_entity(entity_type: str) -> "Feature | None":
    return _BY_ENTITY.get(entity_type)


def feature_for_lock(code: str) -> "Feature | None":
    return _BY_LOCK.get(code)


def activities_outside(usable: frozenset[str]) -> set[str]:
    """The screens of the packaged features not in `usable`. Add-ons are decided elsewhere (ordered and switched on by
    SkulGen), so they are never hidden here."""
    return {key for key, feature in _BY_ACTIVITY.items()
            if not feature.core and not feature.add_on and feature.code not in usable}


_index()
