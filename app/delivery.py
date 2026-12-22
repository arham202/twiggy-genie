"""Delivery time and order status. Plain calculations: no database, no clock of their own."""

from datetime import datetime
from math import asin, cos, radians, sin, sqrt

# City centres, used when a user has not shared an exact location.
CITIES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

ROAD_FACTOR = 1.3  # roads are longer than a straight line
SPEED_KMH = 25     # a scooter in city traffic

# Seconds after ordering at which each stage starts. Sped up so a demo takes minutes, but slow
# enough that a user has 2.5 minutes to cancel before the kitchen starts.
STAGES = [("PLACED", 0), ("ACCEPTED", 30), ("PREPARING", 150), ("OUT_FOR_DELIVERY", 270), ("DELIVERED", 390)]
CAN_CANCEL = ("PLACED", "ACCEPTED")


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance between two points on Earth (haversine formula)."""
    lat1, lng1, lat2, lng2 = map(radians, (lat1, lng1, lat2, lng2))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lng2 - lng1) / 2) ** 2
    return 2 * 6371 * asin(sqrt(h))


def eta_minutes(prep_minutes: int, km: float) -> int:
    return round(prep_minutes + km * ROAD_FACTOR / SPEED_KMH * 60)


def status_at(order: dict, now: datetime) -> str:
    """The order simulator. Status is worked out from the time since ordering, so there is no
    background job that could stop or fall behind."""
    if order["cancelled_at"]:
        return "CANCELLED"
    seconds = (now - order["placed_at"]).total_seconds()
    return [name for name, starts in STAGES if seconds >= starts or starts == 0][-1]
