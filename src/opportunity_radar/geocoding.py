"""Opt-in geocoding through an operator-controlled Nominatim-compatible API."""
import math
import urllib.parse
import urllib.request

from .safe_network import fetch_json

PUBLIC_NOMINATIM = {"nominatim.openstreetmap.org"}


def validate_geocoder(config):
    endpoint = config.get("endpoint", "")
    if not endpoint:
        raise ValueError("This city has no saved coordinates. Enter latitude and longitude or configure a controlled geocoder.")
    parsed = urllib.parse.urlparse(endpoint)
    if (parsed.hostname or "").lower().rstrip(".") in PUBLIC_NOMINATIM:
        raise ValueError("Public Nominatim cannot be used as this app's generic geocoder")
    if not config.get("kind") == "controlled":
        raise ValueError("Geocoder must be declared controlled or contracted")
    return endpoint, parsed


def geocode_city(city, country, config):
    endpoint, parsed = validate_geocoder(config)
    if len(city) > 120 or not city.strip():
        raise ValueError("Enter a city name of at most 120 characters")
    url = endpoint + ("&" if parsed.query else "?") + urllib.parse.urlencode({
        "q": city.strip(), "countrycodes": country.lower(), "format": "jsonv2",
        "addressdetails": 1, "limit": 5,
    })
    request = urllib.request.Request(url, headers={"User-Agent": "GlobalOpportunityRadar/0.1 (controlled geocoding)",
                                                   "Accept": "application/json"})
    data = fetch_json(request, timeout=15, max_bytes=250_000)
    if not isinstance(data, list):
        raise ValueError("Geocoder returned an invalid result")
    for row in data:
        if not isinstance(row, dict) or not isinstance(row.get("address"), dict):
            continue
        if str(row["address"].get("country_code", "")).upper() != country:
            continue
        if row.get("addresstype") not in {"city", "town", "village", "municipality"}:
            continue
        names = [row.get("name"), *(row["address"].get(key) for key in ("city", "town", "village", "municipality"))]
        if city.strip().casefold() not in {str(name).strip().casefold() for name in names if name}:
            continue
        try:
            latitude, longitude = float(row["lat"]), float(row["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(latitude) and math.isfinite(longitude) and -90 <= latitude <= 90 and -180 <= longitude <= 180:
            return latitude, longitude, str(row.get("display_name", city))[:300]
    raise ValueError("No matching city found in the selected country")
