"""Pure domain calculations for Haversine distance and delivery ETA."""

from __future__ import annotations

import math
from collections.abc import Sequence

from app.domain.constants import CITY_CENTROIDS
from app.errors import DomainValidationError

EARTH_RADIUS_KM = 6371.0
DEFAULT_SPEED_KMH = 25.0
DEFAULT_BUFFER_MINUTES = 5.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate great-circle Haversine distance in kilometers."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)

    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return EARTH_RADIUS_KM * c


def compute_travel_minutes(
    distance_km: float,
    *,
    speed_kmh: float = DEFAULT_SPEED_KMH,
    buffer_minutes: float = DEFAULT_BUFFER_MINUTES,
) -> float:
    """Compute unrounded travel minutes at 25 km/h plus 5-minute buffer."""
    if speed_kmh <= 0:
        raise ValueError("speed_kmh must be positive.")
    return (distance_km / speed_kmh) * 60.0 + buffer_minutes


def resolve_eta_coordinates(
    *,
    city: str,
    delivery_lat: float | None,
    delivery_lng: float | None,
) -> tuple[float, float, bool]:
    """Return ``(lat, lng, used_city_centroid_fallback)`` for ETA calculation."""
    if delivery_lat is not None and delivery_lng is not None:
        return delivery_lat, delivery_lng, False

    centroid = CITY_CENTROIDS.get(city)
    if centroid is not None:
        return centroid[0], centroid[1], True

    raise DomainValidationError(
        f"No delivery coordinates or documented centroid available for city '{city}'.",
        code="MISSING_DELIVERY_COORDINATES",
        details={"city": city},
    )


def compute_delivery_eta_minutes(
    *,
    prep_minutes: int | Sequence[int],
    restaurant_lat: float,
    restaurant_lng: float,
    delivery_lat: float,
    delivery_lng: float,
    speed_kmh: float = DEFAULT_SPEED_KMH,
    buffer_minutes: float = DEFAULT_BUFFER_MINUTES,
) -> int:
    """Compute delivery ETA rounded up (ceil) to the next whole minute.

    Uses ``max(prep_minutes)`` across cart items (concurrent kitchen prep assumption).
    """
    if isinstance(prep_minutes, int):
        effective_prep = prep_minutes
    else:
        if not prep_minutes:
            raise ValueError("prep_minutes sequence cannot be empty.")
        effective_prep = max(prep_minutes)

    if effective_prep <= 0:
        raise ValueError("prep_minutes must be positive.")

    distance = haversine_km(restaurant_lat, restaurant_lng, delivery_lat, delivery_lng)
    travel = compute_travel_minutes(
        distance,
        speed_kmh=speed_kmh,
        buffer_minutes=buffer_minutes,
    )
    return math.ceil(effective_prep + travel)
