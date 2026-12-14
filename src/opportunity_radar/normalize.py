import hashlib
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def canonicalize_url(url):
    if not url:
        return ""
    parts = urlsplit(url.strip())
    scheme = parts.scheme or "https"
    host = (parts.hostname or "").lower()
    if not host:
        return url.strip().rstrip("/")
    port = f":{parts.port}" if parts.port and parts.port not in (80, 443) else ""
    path = re.sub(r"/+", "/", parts.path).rstrip("/")
    return urlunsplit((scheme.lower(), host + port, path, "", ""))


def stable_id(*parts):
    raw = "|".join(str(p or "").strip().casefold() for p in parts)
    return hashlib.sha256(raw.encode()).hexdigest()


def company_key(company):
    if company.website:
        return canonicalize_url(company.website)
    if company.source in {"openstreetmap_overpass", "openstreetmap_extract"} and company.source_id:
        return f"osm:{company.source_id}"
    if company.name and company.address:
        return stable_id(company.name, company.address)
    if company.source_id:
        return f"{company.source}:{company.source_id}"
    return stable_id(company.name, company.address)


def opportunity_key(item):
    canonical = canonicalize_url(item.canonical_url)
    if canonical:
        # Some listing endpoints carry their identity in the query, rather than
        # the path. Retain only known identifiers, never tracking/auth values.
        query = urlsplit(item.canonical_url).query
        identity_keys = {"id", "jobid", "job_id", "postingid", "posting_id", "projectid", "project_id", "jk", "jl"}
        identifiers = sorted((key.casefold(), value) for key, value in parse_qsl(query)
            if key.casefold() in identity_keys and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value))
        if identifiers:
            canonical += "?" + urlencode(identifiers)
        return canonical
    return stable_id(item.source, item.title, item.company, item.location)


def source_fingerprint(item):
    """Fingerprint provider facts without derived scoring or review state."""
    data = item.to_dict() if hasattr(item, "to_dict") else dict(item)
    data = dict(data)
    for key in ("score", "status", "id", "first_seen", "last_seen", "review_state",
                "screening_state", "screening_reason", "review_note", "verification", "verification_state",
                "verification_stale", "verification_stale_reason"):
        data.pop(key, None)
    metadata = data.get("metadata")
    if isinstance(metadata, dict):
        data["metadata"] = {key: value for key, value in metadata.items() if key != "screening"}
    return json.dumps(data, sort_keys=True, ensure_ascii=False)
