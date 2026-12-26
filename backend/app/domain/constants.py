"""Shared pure domain constants for diets and documented city centroids."""

from typing import Literal

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]

SUPPORTED_DIETS: frozenset[str] = frozenset({"veg", "jain", "eggetarian", "nonveg"})

# Empirical mean coordinates from data/restaurants.json (PRD §7 / ARCHITECTURE §3).
CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.96801, 77.58710),
    "Chennai": (13.06893, 80.27467),
    "Delhi": (28.62248, 77.21457),
    "Hyderabad": (17.38923, 78.48036),
    "Mumbai": (19.05897, 72.87822),
    "Pune": (18.51159, 73.87447),
}


def normalize_allergens(allergens: list[str]) -> list[str]:
    """Return sorted deduplicated lowercase allergen tokens."""
    cleaned = {item.strip().lower() for item in allergens if item.strip()}
    return sorted(cleaned)
