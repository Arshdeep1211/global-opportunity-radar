import argparse
import json
from pathlib import Path

from .controller import Radar
from .digest import build_digest
from .storage import Store, private_text_writer


def load_config(path):
    with open(path, encoding="utf-8") as f: return json.load(f)


def scan_summary(value):
    """Keep large record arrays in exports and SQLite, not scan responses."""
    if not isinstance(value, dict): return value
    return {key: (scan_summary(item) if isinstance(item, dict) else item)
            for key, item in value.items() if not (key in {"companies", "items"} and isinstance(item, list))}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="opportunity-radar")
    parser.add_argument("--config", default="config/munich.json")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("companies", "jobs", "freelance", "all"):
        p = sub.add_parser(cmd)
        p.add_argument("--full-results", action="store_true", help="Print every record as JSON instead of a short scan summary")
        if cmd in ("companies", "all"):
            p.add_argument("--location", default="Munich")
            p.add_argument("--radius-km", type=float, default=50)
            p.add_argument("--latitude", type=float)
            p.add_argument("--longitude", type=float)
            p.add_argument("--country", help="Country name or ISO code; defaults to the location's configured country")
    digest = sub.add_parser("digest", help="Write a local Markdown summary of current leads")
    digest.add_argument("--days", type=int, default=7)
    digest.add_argument("--output", default="outputs/weekly-digest.md")
    data = sub.add_parser("data", help="Back up or clear the local database")
    data_sub = data.add_subparsers(dest="data_command", required=True)
    backup = data_sub.add_parser("backup")
    backup.add_argument("--output", required=True)
    clear = data_sub.add_parser("clear")
    clear.add_argument("--confirm", required=True, choices=["DELETE"])
    args = parser.parse_args(argv)
    config = load_config(args.config)
    if args.command == "data":
        store = Store(config.get("database", "data/opportunities.sqlite3"))
        if args.data_command == "backup":
            print(store.backup(args.output))
        else:
            store.clear_all()
            print("Local database cleared")
        return
    radar = Radar(config)
    if args.command == "digest":
        report = build_digest(radar.store.records(), radar.store.provider_runs(), radar.screening_reason, args.days)
        target = Path(args.output)
        with private_text_writer(target) as f:
            f.write(report)
        print(str(target))
        return
    if args.command == "companies": result = radar.scan_companies(args.location, args.radius_km,
      args.latitude, args.longitude, args.country)
    elif args.command == "jobs": result = radar.scan_jobs()
    elif args.command == "freelance": result = radar.scan_freelance()
    else: result = radar.scan_all(args.location, args.radius_km, latitude=args.latitude,
      longitude=args.longitude, country=args.country)
    print(json.dumps(result if args.full_results else scan_summary(result), indent=2, ensure_ascii=False))


if __name__ == "__main__": main()
