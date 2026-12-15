"""Small local dashboard server using Python's standard library."""
import argparse
import gzip
import hmac
import json
import math
import secrets
import socket
import threading
from ipaddress import ip_address
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .cli import load_config, scan_summary
from .controller import Radar
from .shortlist import shortlist_csv
from .scoring import KeywordScorer

ASSETS = Path(__file__).resolve().parent / "web"


def current_provider_runs(config, runs):
    """Show health for configured company routes, retaining history in SQLite."""
    companies = config.get("companies", {})
    defaults = companies.get("providers", ["openstreetmap_overpass"])
    names = set(defaults) | set(companies.get("china_providers", ["amap", "baidu", *defaults]))
    if names & {"openstreetmap", "osm"}:
        names.add("openstreetmap_overpass")
    return [run for run in runs if run["channel"] != "companies" or
            run["source"].partition(":")[0] in names]


def mark_latest_batch_visibility(opportunities, runs):
    latest = {(run["channel"], run["source"]): run["last_success"] for run in runs
              if run.get("last_success")}
    for item in opportunities:
        channel = "jobs" if item.get("opportunity_type") == "job" else "freelance"
        success = latest.get((channel, item.get("source")))
        item["seen_in_latest_scan"] = None if not success else item.get("last_seen", "") >= success
    return opportunities


class RadarHTTPServer(ThreadingHTTPServer):
    request_queue_size = 32


class IPv6ThreadingHTTPServer(RadarHTTPServer):
    address_family = socket.AF_INET6


def handler_factory(config_path, port=8765):
    session_token = secrets.token_urlsafe(32)
    scan_lock = threading.Lock()
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def handle(self):
            self._radars = []
            try:
                super().handle()
            finally:
                for radar in self._radars:
                    radar.store.db.close()

        def _radar(self):
            radar = Radar(load_config(config_path))
            if not hasattr(self, "_radars"):
                self._radars = []
            self._radars.append(radar)
            return radar

        def _local_request(self):
            return self.headers.get("Host", "") in allowed_hosts and ip_address(self.client_address[0]).is_loopback

        def send_json(self, data, code=200):
            body = json.dumps(data, ensure_ascii=False).encode()
            compressed = len(body) >= 16_384 and "gzip" in self.headers.get("Accept-Encoding", "").lower()
            if compressed:
                body = gzip.compress(body, compresslevel=6, mtime=0)
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Vary", "Accept-Encoding")
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._local_request(): return self.send_error(403)
            if self.path == "/api/session": return self.send_json({"token": session_token})
            if self.path == "/api/profile":
                if not hmac.compare_digest(self.headers.get("X-Radar-Token", ""), session_token):
                    return self.send_json({"error": "Missing or invalid session token"}, 403)
                radar = self._radar()
                return self.send_json({"settings": radar.search_profile(), "editable": radar.config.get("deployment_mode", "local") == "local"})
            if self.path == "/api/shortlist.csv":
                if not hmac.compare_digest(self.headers.get("X-Radar-Token", ""), session_token):
                    return self.send_json({"error": "Missing or invalid session token"}, 403)
                radar = self._radar()
                content = shortlist_csv(radar.store.records(), radar.screening_reason)
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="opportunity-shortlist.csv"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                return self.wfile.write(content)
            if self.path == "/api/records":
                radar = self._radar()
                opportunities = radar.store.records()
                companies = radar.store.records("company")
                provider_runs = radar.store.provider_runs()
                mark_latest_batch_visibility(opportunities, provider_runs)
                for company in companies:
                    reason = radar.company_screening_reason(company)
                    company["screening_state"] = "excluded" if reason else "eligible"
                    company["screening_reason"] = reason or ""
                scoring = radar.config.get("scoring", {})
                scorer = KeywordScorer(scoring.get("keywords", [])) if scoring.get("mode") == "keyword" else None
                for item in opportunities:
                    reason = radar.screening_reason(item)
                    item["screening_state"] = "excluded" if reason else "eligible" if item.get(
                        "verification_state") == "verified" else "needs_review"
                    item["screening_reason"] = reason or ""
                    item["score"] = None
                    item["fit_terms"] = []
                    item["fit_term_count"] = 0
                    if not reason and scorer:
                        item["fit_terms"] = scorer.matched_keywords(item)
                        item["fit_term_count"] = len(scorer.keywords)
                        item["score"] = scorer.score(item)
                return self.send_json({"companies": companies,
                                       "opportunities": opportunities,
                                       "providers": current_provider_runs(radar.config, provider_runs),
                                       "saved_searches": radar.store.saved_searches(),
                                       "demo_mode": bool(radar.config.get("demo_mode", False))})
            path = {"/": "index.html", "/app.css": "app.css", "/app.js": "app.js"}.get(self.path)
            if not path:
                return self.send_error(404)
            content = (ASSETS / path).read_bytes()
            mime = {"index.html": "text/html", "app.css": "text/css", "app.js": "application/javascript"}[path]
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_POST(self):
            if self.path not in {"/api/scan", "/api/review", "/api/verify", "/api/searches", "/api/manual-lead", "/api/project-alert", "/api/review-note", "/api/profile"}:
                return self.send_error(404)
            if not self._local_request(): return self.send_error(403)
            origin = self.headers.get("Origin", "")
            if origin and origin not in {f"http://{host}" for host in allowed_hosts}:
                return self.send_json({"error": "Untrusted origin"}, 403)
            if not hmac.compare_digest(self.headers.get("X-Radar-Token", ""), session_token):
                return self.send_json({"error": "Missing or invalid session token"}, 403)
            if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
                return self.send_json({"error": "JSON request required"}, 415)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 16384:
                    return self.send_json({"error": "Request too large"}, 413)
                data = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(data, dict): raise ValueError("JSON object required")
                if self.path == "/api/profile":
                    return self.send_json({"settings": self._radar().save_search_profile(data)})
                if self.path == "/api/manual-lead":
                    return self.send_json(self._radar().add_manual_lead(data))
                if self.path == "/api/project-alert":
                    from .providers.freelance import parse_project_alert
                    leads = parse_project_alert(data.get("text"))
                    radar = self._radar()
                    results = [radar.add_manual_lead(lead) for lead in leads]
                    return self.send_json({"saved": sum(not row["already_exists"] for row in results),
                                           "duplicates": sum(row["already_exists"] for row in results)})
                if self.path == "/api/review":
                    identifier = data.get("id", "")
                    if not isinstance(identifier, str) or len(identifier) > 2048:
                        raise ValueError("Invalid opportunity ID")
                    radar = self._radar()
                    radar.store.set_review_state(identifier, data.get("state"))
                    return self.send_json({"id": identifier, "review_state": data["state"]})
                if self.path == "/api/review-note":
                    identifier = data.get("id", "")
                    if not isinstance(identifier, str) or len(identifier) > 2048:
                        raise ValueError("Invalid opportunity ID")
                    self._radar().store.set_review_note(identifier, data.get("note"))
                    return self.send_json({"id": identifier, "updated": True})
                if self.path == "/api/verify":
                    identifier = data.get("id", "")
                    if not isinstance(identifier, str) or len(identifier) > 2048:
                        raise ValueError("Invalid opportunity ID")
                    radar = self._radar()
                    radar.store.set_verification(identifier, data.get("work_eligibility"),
                        data.get("application_cost"), data.get("posting_open"),
                        clear=data.get("clear") is True)
                    return self.send_json({"id": identifier, "updated": True})
                if self.path == "/api/searches":
                    radar = self._radar()
                    if data.get("action") == "save":
                        identifier = radar.store.save_search(data.get("name"), data.get("settings"))
                        return self.send_json({"id": identifier, "saved_searches": radar.store.saved_searches()})
                    if data.get("action") == "delete":
                        radar.store.delete_search(data.get("id"))
                        return self.send_json({"saved_searches": radar.store.saved_searches()})
                    raise ValueError("Invalid search action")
            except (ValueError, KeyError, OSError) as exc:
                return self.send_json({"error": str(exc)}, 400)
            if not scan_lock.acquire(blocking=False):
                return self.send_json({"error": "A scan is already running"}, 409)
            try:
                command = data.get("command", "all")
                radius = float(data.get("radius_km", 50))
                if not math.isfinite(radius) or not 0 < radius <= 1000: raise ValueError("Radius must be between 0 and 1000 km")
                if len(str(data.get("location", "Munich"))) > 120: raise ValueError("Location is too long")
                latitude = data.get("latitude")
                longitude = data.get("longitude")
                if (latitude is None) != (longitude is None): raise ValueError("Enter both latitude and longitude")
                if latitude is not None:
                    latitude, longitude = float(latitude), float(longitude)
                radar = self._radar()
                if command == "companies":
                    result = radar.scan_companies(data.get("location", "Munich"), radius,
                        latitude=latitude, longitude=longitude, country=data.get("country"))
                elif command == "jobs": result = radar.scan_jobs()
                elif command == "freelance": result = radar.scan_freelance()
                elif command == "all":
                    result = radar.scan_all(data.get("location", "Munich"), radius,
                        latitude=latitude, longitude=longitude, country=data.get("country"))
                else: return self.send_json({"error": "Unknown command"}, 400)
                return self.send_json(scan_summary(result))
            except (ValueError, KeyError, OSError) as exc:
                return self.send_json({"error": str(exc)}, 400)
            finally:
                scan_lock.release()

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config/munich.json")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.host not in {"localhost", "127.0.0.1", "::1"}:
        parser.error("The local dashboard must bind to a loopback address; hosted deployment needs an authenticated server")
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    display_host = f"[{args.host}]" if args.host == "::1" else args.host
    print(f"Open http://{display_host}:{args.port}")
    server_class = IPv6ThreadingHTTPServer if args.host == "::1" else RadarHTTPServer
    with server_class((args.host, args.port), handler_factory(args.config, args.port)) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Stopped local dashboard")


if __name__ == "__main__": main()
