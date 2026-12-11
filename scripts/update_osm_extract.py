"""Refresh the Oberbayern OSM extract for offline Munich company scans."""
import argparse
import hashlib
import os
import re
from urllib.error import HTTPError
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from opportunity_radar.safe_network import fetch_bytes, fetch_to_file


EXTRACT_URL = "https://download.geofabrik.de/europe/germany/bayern/oberbayern/oberbayern-latest.osm.pbf"
DEFAULT_PATH = Path("data/osm/oberbayern-latest.osm.pbf")


def md5_file(path):
    # Geofabrik publishes MD5 for transfer integrity; HTTPS authenticates the source.
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1_048_576), b""):
            digest.update(chunk)
    return digest.hexdigest()


def update(target=DEFAULT_PATH):
    target = Path(target)
    checksum = fetch_bytes(EXTRACT_URL + ".md5", timeout=25,
        max_bytes=200, allowed_domains={"download.geofabrik.de"}).decode("ascii")
    match = re.fullmatch(r"([0-9a-fA-F]{32})\s+\*?oberbayern-latest\.osm\.pbf\s*", checksum)
    if not match:
        raise ValueError("Geofabrik checksum format changed")
    expected = match.group(1).lower()
    if target.is_file() and md5_file(target) == expected:
        return "unchanged"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    try:
        try:
            modified = fetch_to_file(EXTRACT_URL, temporary, timeout=180, max_bytes=600_000_000,
                allowed_domains={"download.geofabrik.de"})
        except HTTPError as exc:
            location = exc.headers.get("Location", "") if exc.headers else ""
            directory = EXTRACT_URL.rsplit("/", 1)[0]
            if exc.code != 307 or not re.fullmatch(
                    re.escape(directory) + r"/oberbayern-[0-9]{6}\.osm\.pbf", location):
                raise
            modified = fetch_to_file(location, temporary, timeout=180, max_bytes=600_000_000,
                allowed_domains={"download.geofabrik.de"})
        if md5_file(temporary) != expected:
            raise ValueError("Extract checksum mismatch; the previous file was kept")
        os.replace(temporary, target)
        if modified:
            timestamp = parsedate_to_datetime(modified).astimezone(timezone.utc).timestamp()
            os.utime(target, (timestamp, timestamp))
        return "updated"
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()
    print(f"Oberbayern extract {update(args.output)}: {args.output}")
