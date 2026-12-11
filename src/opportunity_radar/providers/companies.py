import csv
import math
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from ..geo import within_radius
from ..models import Company
from ..safe_network import fetch_json
from .base import CompanyProvider


class OverpassProvider(CompanyProvider):
    """OpenStreetMap Overpass API adapter; requires explicit center coordinates."""
    name = "openstreetmap_overpass"
    def __init__(self, endpoint="https://overpass-api.de/api/interpreter"):
        self.endpoint = endpoint

    def search(self, query):
        lat, lon = float(query["latitude"]), float(query["longitude"])
        radius = int(float(query["radius_km"]) * 1000)
        ql = f'''[out:json][timeout:25];(node["name"]["office"](around:{radius},{lat},{lon});way["name"]["office"](around:{radius},{lat},{lon});relation["name"]["office"](around:{radius},{lat},{lon});node["name"]["company"](around:{radius},{lat},{lon});way["name"]["company"](around:{radius},{lat},{lon}););out center tags;'''
        data = urllib.parse.urlencode({"data": ql}).encode()
        req = urllib.request.Request(self.endpoint, data=data, headers={"User-Agent": "GlobalOpportunityRadar/0.1 (local research tool)"})
        payload = fetch_json(req, timeout=query.get("timeout", 45), max_bytes=10_000_000)
        if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list) or any(
            not isinstance(row, dict) for row in payload["elements"]):
            raise ValueError("Overpass response has invalid elements")
        rows = payload["elements"]
        result = []
        for row in rows:
            tags = row.get("tags", {})
            point = row.get("center", row)
            if not isinstance(tags, dict) or not isinstance(point, dict):
                raise ValueError("Overpass element has invalid fields")
            result.append(Company(name=tags.get("name", "Unknown"), source=self.name,
              source_id=f"{row.get('type')}:{row.get('id')}", website=tags.get("website", ""),
              category=tags.get("office", tags.get("company", "")),
              address=", ".join(filter(None, [tags.get("addr:street"), tags.get("addr:city"), tags.get("addr:postcode")])),
              latitude=_float(point.get("lat")), longitude=_float(point.get("lon")),
              country=tags.get("addr:country", ""), metadata=tags))
        return result


class LicensedCsvProvider(CompanyProvider):
    """Import operator-supplied, geocoded company data with recorded provenance."""
    name = "licensed_csv"

    def __init__(self, path, license_name, attribution):
        self.path = Path(path)
        self.license_name = str(license_name or "").strip()
        self.attribution = str(attribution or "").strip()

    def search(self, query):
        if not self.license_name or not self.attribution:
            raise ValueError("Licensed CSV requires license and attribution")
        if not self.path.is_file() or self.path.stat().st_size > 10_000_000:
            raise ValueError("Licensed CSV is missing or larger than 10 MB")
        result = []
        with self.path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            required = {"name", "latitude", "longitude"}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise ValueError("Licensed CSV needs name, latitude, longitude columns")
            for index, row in enumerate(reader, 1):
                if index > 50_000:
                    raise ValueError("Licensed CSV exceeds 50,000 rows")
                name = (row.get("name") or "").strip()
                lat, lon = _float(row.get("latitude")), _float(row.get("longitude"))
                if not name or lat is None or lon is None or not (
                    math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                    continue
                result.append(Company(name=name, source=self.name,
                    source_id=(row.get("source_id") or f"{name.casefold()}:{lat:.6f}:{lon:.6f}").strip(),
                    website=(row.get("website") or "").strip(),
                    category=(row.get("category") or "").strip(),
                    address=(row.get("address") or "").strip(),
                    latitude=lat, longitude=lon, country=(row.get("country") or "").strip(),
                    careers_url=(row.get("careers_url") or "").strip(),
                    metadata={"license": self.license_name, "attribution": self.attribution}))
        return result


class OsmExtractProvider(CompanyProvider):
    """Stream an operator-supplied OSM PBF/XML extract without a public API."""
    name = "openstreetmap_extract"

    def __init__(self, path):
        self.path = Path(path)

    def search(self, query):
        if self.path.suffix not in {".pbf", ".osm"} or not self.path.is_file():
            raise ValueError("OSM extract must be an existing .osm or .pbf file")
        if self.path.stat().st_size > 5_000_000_000:
            raise ValueError("OSM extract exceeds 5 GB; use a regional extract")
        try:
            import osmium
        except ImportError as exc:
            raise NotImplementedError("Install the osm optional dependency to read OSM extracts") from exc

        center = (float(query["latitude"]), float(query["longitude"]), float(query["radius_km"]))
        modified = datetime.fromtimestamp(self.path.stat().st_mtime, timezone.utc).isoformat()
        results = []

        class Handler(osmium.SimpleHandler):
            def add(self, obj, kind, latitude, longitude):
                tags = obj.tags
                name = tags.get("name")
                category = tags.get("office") or tags.get("company")
                if not name or not category:
                    return
                company = Company(name=name, source="openstreetmap_extract",
                    source_id=f"{kind}:{obj.id}", website=tags.get("website", ""),
                    category=category,
                    address=", ".join(filter(None, (tags.get("addr:street"),
                        tags.get("addr:city"), tags.get("addr:postcode")))),
                    latitude=latitude, longitude=longitude, country=tags.get("addr:country", ""),
                    metadata={"attribution": "© OpenStreetMap contributors",
                        "license": "ODbL 1.0", "source_file_modified": modified,
                        "country_evidence": "addr:country" if tags.get("addr:country") else "",
                        "osm_url": f"https://www.openstreetmap.org/{kind}/{obj.id}"})
                if within_radius(company, *center):
                    if len(results) >= 50_000:
                        raise ValueError("OSM extract has over 50,000 nearby companies; narrow the radius")
                    results.append(company)

            def node(self, obj):
                if obj.location.valid():
                    self.add(obj, "node", obj.location.lat, obj.location.lon)

            def way(self, obj):
                points = []
                for node in obj.nodes:
                    if node.location.valid():
                        points.append((node.location.lat, node.location.lon))
                if points:
                    self.add(obj, "way", sum(p[0] for p in points) / len(points),
                        sum(p[1] for p in points) / len(points))

        Handler().apply_file(str(self.path), locations=True)
        return results


class AmapProvider(CompanyProvider):
    name = "amap"
    def search(self, query):
        raise NotImplementedError("Amap requires a licensed API key and GCJ-02 coordinate conversion.")


class BaiduProvider(CompanyProvider):
    name = "baidu"
    def search(self, query):
        raise NotImplementedError("Baidu Maps requires a licensed API key and BD-09 coordinate conversion.")


def _float(value):
    try: return float(value)
    except (TypeError, ValueError): return None
