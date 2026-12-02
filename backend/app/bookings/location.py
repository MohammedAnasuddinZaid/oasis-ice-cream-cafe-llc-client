"""Honest serviceability checks for UAE addresses, map links and location pins."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

import httpx

from backend.app.bookings.parsing import parse_location_input

# Broad UAE bounding box. A pin outside this is not plausibly served by a UAE van.
UAE_BOUNDS = {"min_lat": 22.0, "max_lat": 26.6, "min_lng": 51.0, "max_lng": 56.9}

_OUTSIDE_WORDS = (
    "india", "hyderabad", "mumbai", "delhi", "bangalore", "bengaluru", "chennai", "kerala",
    "pakistan", "karachi", "lahore", "islamabad", "bangladesh", "dhaka", "sri lanka",
    "nepal", "philippines", "manila", "saudi", "riyadh", "jeddah", "qatar", "doha",
    "kuwait", "bahrain", "oman", "muscat", "jordan", "egypt", "cairo", "lebanon",
    "london", "uk", "usa", "united states", "canada", "australia", "germany", "france",
)

# Sentences that promise a location but do not contain one. They must never be
# echoed back as "we'll bring the van to: Here is my location pin."
_PLACEHOLDER_LOCATIONS = (
    "here is my location",
    "heres my location",
    "here's my location",
    "this is my location",
    "my location",
    "location pin",
    "share my location",
    "whatsapp location",
    "my address",
    "the address",
    "location",
    "pin",
    "google maps",
    "map link",
    "see below",
    "same as before",
    "as above",
)

_ADDRESS_TAILS = re.compile(
    r"\s+(?:please|thanks|thank you|ok(?:ay)?|right|correct|does that work|"
    r"is that ok(?:ay)?|works?|work|good|fine)\s*[?.!]*$",
    re.IGNORECASE,
)


def clean_address_text(text: str) -> str:
    """Remove conversational tails ("Al Falah works?") from a typed address."""
    cleaned = " ".join((text or "").split()).strip(" .,-")
    for _ in range(3):
        shorter = _ADDRESS_TAILS.sub("", cleaned).strip(" .,-")
        if shorter == cleaned:
            break
        cleaned = shorter
    return cleaned


def is_placeholder_location(text: str) -> bool:
    normalized = normalize(text)
    if not normalized:
        return True
    for phrase in _PLACEHOLDER_LOCATIONS:
        clean = normalize(phrase)
        if normalized == clean:
            return True
        if len(clean.split()) >= 3 and normalized.startswith(clean):
            return True
    return False


@dataclass(frozen=True)
class Serviceability:
    lat: float | None
    lng: float | None
    maps_url: str | None
    address_text: str
    area: str
    status: str  # SERVICEABLE | NEEDS_REVIEW | OUTSIDE_UAE | UNKNOWN
    source: str  # pin | maps | manual

    @property
    def is_serviceable(self) -> bool:
        return self.status == "SERVICEABLE"

    @property
    def is_outside_uae(self) -> bool:
        return self.status == "OUTSIDE_UAE"


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def inside_uae(lat: float, lng: float) -> bool:
    return (
        UAE_BOUNDS["min_lat"] <= lat <= UAE_BOUNDS["max_lat"]
        and UAE_BOUNDS["min_lng"] <= lng <= UAE_BOUNDS["max_lng"]
    )


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def _zone_terms(zone: dict[str, Any]) -> list[str]:
    terms = [str(zone.get("name", ""))] + [str(area) for area in zone.get("areas", [])]
    return [normalize(term) for term in terms if normalize(str(term))]


def match_address_to_zone(address: str, zones: list[dict[str, Any]]) -> dict[str, Any] | None:
    haystack = normalize(address)
    if not haystack:
        return None
    for zone in zones:
        if not zone.get("enabled", True):
            continue
        for term in _zone_terms(zone):
            if term and (term in haystack or haystack in term):
                return zone
    return None


def nearest_zone(
    lat: float, lng: float, zones: list[dict[str, Any]]
) -> tuple[dict[str, Any], float] | None:
    best: tuple[dict[str, Any], float] | None = None
    for zone in zones:
        if not zone.get("enabled", True):
            continue
        try:
            zone_lat = float(zone["lat"])
            zone_lng = float(zone["lng"])
        except (KeyError, TypeError, ValueError):
            continue
        distance = haversine_km(lat, lng, zone_lat, zone_lng)
        if best is None or distance < best[1]:
            best = (zone, distance)
    if best is None:
        return None
    radius = float(best[0].get("radius_km") or 12.0)
    return best if best[1] <= radius else None


def resolve_short_maps_url(url: str) -> tuple[float | None, float | None]:
    """Try to follow a shortened Maps link to coordinates.

    Failure is normal (offline demo, revoked link) and must never block the flow.
    """
    if not any(host in url.lower() for host in ("goo.gl/maps", "maps.app.goo.gl")):
        return None, None
    try:
        with httpx.Client(follow_redirects=True, timeout=4.0) as client:
            response = client.get(url)
        final_url = str(response.url)
        match = re.search(r"@(-?\d{1,3}\.\d+),(-?\d{1,3}\.\d+)", final_url)
        if not match:
            match = re.search(r"!3d(-?\d{1,3}\.\d+)!4d(-?\d{1,3}\.\d+)", final_url)
        if match:
            return float(match.group(1)), float(match.group(2))
    except (httpx.HTTPError, ValueError):
        return None, None
    return None, None


def assess_location(
    *,
    text: str,
    zones: list[dict[str, Any]],
    lat: float | None = None,
    lng: float | None = None,
    maps_url: str | None = None,
    allow_network: bool = True,
) -> Serviceability:
    parsed = parse_location_input(text or "")
    if lat is None or lng is None:
        lat, lng = parsed.lat, parsed.lng
    maps_url = maps_url or parsed.maps_url
    address = clean_address_text(parsed.text or (text or "").strip())
    placeholder = is_placeholder_location(address)
    if placeholder and lat is None:
        return Serviceability(
            lat=None, lng=None, maps_url=maps_url, address_text="",
            area="", status="UNKNOWN", source="manual",
        )
    if placeholder and lat is not None and lng is not None:
        # A real pin with a filler caption; keep the coordinates, honest label.
        address = "Shared location pin"
    source = "pin" if lat is not None and lng is not None and not maps_url else "manual"
    if maps_url:
        source = "maps"

    if (lat is None or lng is None) and maps_url and allow_network:
        lat, lng = resolve_short_maps_url(maps_url)

    if lat is not None and lng is not None:
        if not inside_uae(lat, lng):
            return Serviceability(
                lat=lat, lng=lng, maps_url=maps_url, address_text=address,
                area="", status="OUTSIDE_UAE", source=source,
            )
        by_text = match_address_to_zone(address, zones)
        if by_text:
            return Serviceability(
                lat=lat, lng=lng, maps_url=maps_url, address_text=address,
                area=str(by_text.get("name", "")), status="SERVICEABLE", source=source,
            )
        by_pin = nearest_zone(lat, lng, zones)
        if by_pin:
            zone, distance = by_pin
            return Serviceability(
                lat=lat, lng=lng, maps_url=maps_url, address_text=address,
                area=str(zone.get("name", "")), status="SERVICEABLE", source=source,
            )
        return Serviceability(
            lat=lat, lng=lng, maps_url=maps_url, address_text=address,
            area="", status="NEEDS_REVIEW", source=source,
        )

    normalized = normalize(address)
    by_text = match_address_to_zone(address, zones)
    if by_text:
        return Serviceability(
            lat=None, lng=None, maps_url=maps_url, address_text=address,
            area=str(by_text.get("name", "")), status="SERVICEABLE", source="manual",
        )
    if any(word in normalized.split() or word in normalized for word in _OUTSIDE_WORDS):
        return Serviceability(
            lat=None, lng=None, maps_url=maps_url, address_text=address,
            area="", status="OUTSIDE_UAE", source="manual",
        )
    if not address:
        return Serviceability(
            lat=None, lng=None, maps_url=maps_url, address_text="",
            area="", status="UNKNOWN", source=source,
        )
    return Serviceability(
        lat=None, lng=None, maps_url=maps_url, address_text=address,
        area="", status="NEEDS_REVIEW", source="manual",
    )


def maps_link(lat: float | None, lng: float | None) -> str | None:
    if lat is None or lng is None:
        return None
    return f"https://www.google.com/maps?q={lat:.6f},{lng:.6f}"
