"""Pure domain rules for dietary classification, allergen safety, and untrusted text tagging."""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.constants import SUPPORTED_DIETS, normalize_allergens
from app.errors import DomainValidationError

ALLOWED_VEG_TYPES: frozenset[str] = frozenset({"veg", "egg", "nonveg"})


@dataclass(frozen=True)
class DishSafetyResult:
    """Result of evaluating a dish against user diet, allergens, and restaurant openness."""

    is_safe: bool
    blocked_reasons: list[str]
    blocked_allergens: list[str]


def validate_diet(diet: str) -> str:
    """Validate profile diet strictly without silent reinterpretation."""
    if diet not in SUPPORTED_DIETS:
        raise DomainValidationError(
            f"Unsupported diet '{diet}'. Allowed values: {sorted(SUPPORTED_DIETS)}.",
            code="INVALID_DIET",
            details={"diet": diet, "allowed": sorted(SUPPORTED_DIETS)},
        )
    return diet


def is_diet_compatible(diet: str, veg_type: str | None, jain_friendly: bool | None) -> bool:
    """Check whether a dish satisfies the user's dietary classification.

    Never infers Jain friendliness from dish names; relies strictly on ``jain_friendly``
    and ``veg_type`` fields.
    """
    validate_diet(diet)
    if veg_type not in ALLOWED_VEG_TYPES:
        return False

    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and jain_friendly is True
    if diet == "eggetarian":
        return veg_type in {"veg", "egg"}
    # diet == "nonveg"
    return True


def find_blocked_allergens(
    user_allergens: list[str],
    dish_allergens: list[str] | None,
) -> tuple[list[str], bool]:
    """Return ``(matched_allergens, metadata_missing)``.

    Never assumes ``dish_allergens is None`` (missing allergen metadata) is safe.
    """
    if dish_allergens is None:
        return [], True

    user_set = set(normalize_allergens(user_allergens))
    dish_set = set(normalize_allergens(dish_allergens))
    matched = sorted(user_set & dish_set)
    return matched, False


def evaluate_dish_safety(
    *,
    diet: str,
    user_allergens: list[str],
    veg_type: str | None,
    jain_friendly: bool | None,
    dish_allergens: list[str] | None,
    is_open: bool = True,
) -> DishSafetyResult:
    """Evaluate full backend safety for a dish independently of discovery filters."""
    reasons: list[str] = []

    if not is_open:
        reasons.append("RESTAURANT_CLOSED")

    if not is_diet_compatible(diet, veg_type, jain_friendly):
        if diet == "jain" and veg_type == "veg" and jain_friendly is not True:
            reasons.append("DIET_VIOLATION:jain_requires_jain_friendly")
        else:
            reasons.append(f"DIET_VIOLATION:{diet}_excludes_{veg_type or 'unknown'}")

    matched_allergens, metadata_missing = find_blocked_allergens(user_allergens, dish_allergens)
    if metadata_missing:
        reasons.append("ALLERGEN_DATA_MISSING")
    for allergen in matched_allergens:
        reasons.append(f"ALLERGEN_VIOLATION:{allergen}")

    return DishSafetyResult(
        is_safe=len(reasons) == 0,
        blocked_reasons=reasons,
        blocked_allergens=matched_allergens,
    )


def tag_untrusted_catalog_text(label: str, text: str) -> str:
    """Wrap untrusted catalog text in explicit XML-style data delimiters for prompt safety."""
    escaped = text.replace("</untrusted_catalog_data>", "")
    return f'<untrusted_catalog_data field="{label}">{escaped}</untrusted_catalog_data>'
