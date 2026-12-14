import csv
import json
import math
import os
import sqlite3
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from .normalize import company_key, opportunity_key, source_fingerprint
from .countries import country_code


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def private_text_writer(path, newline=None):
    """Open a local export as owner-only, refusing a symlink destination."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink(): raise ValueError("Export destination may not be a symlink")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        return os.fdopen(fd, "w", encoding="utf-8", newline=newline)
    except BaseException:
        os.close(fd)
        raise


def verification_current(row, fingerprint):
    if not row or row["source_fingerprint"] != fingerprint:
        return False
    negative = row["posting_open"] == 0 or row["work_eligibility"] == "ineligible_from_germany" or \
        row["application_cost"] in {"paid", "credits", "subscription"}
    if negative:
        return True
    try:
        checked = datetime.fromisoformat(row["verified_at"])
        return checked <= datetime.now(timezone.utc) < checked + timedelta(days=7)
    except (TypeError, ValueError):
        return False


class Store:
    def __init__(self, path="data/opportunities.sqlite3"):
        self.path = Path(path)
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_symlink(): raise ValueError("Database path may not be a symlink")
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError("Database path must be a regular file")
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
        self.db = sqlite3.connect(self.path, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS companies (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL,
          canonical_url TEXT, payload TEXT NOT NULL, first_seen TEXT NOT NULL,
          last_seen TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active'
        );
        CREATE TABLE IF NOT EXISTS opportunities (
          id TEXT PRIMARY KEY, opportunity_type TEXT NOT NULL, source TEXT NOT NULL,
          canonical_url TEXT NOT NULL, payload TEXT NOT NULL, fingerprint TEXT NOT NULL,
          first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, status TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_opportunity_type ON opportunities(opportunity_type);
        CREATE TABLE IF NOT EXISTS opportunity_reviews (
          opportunity_id TEXT PRIMARY KEY REFERENCES opportunities(id),
          review_state TEXT NOT NULL DEFAULT 'new', updated_at TEXT NOT NULL,
          review_note TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS opportunity_verifications (
          opportunity_id TEXT PRIMARY KEY REFERENCES opportunities(id),
          source_fingerprint TEXT NOT NULL, evidence_url TEXT NOT NULL,
          work_eligibility TEXT NOT NULL, application_cost TEXT NOT NULL,
          posting_open INTEGER NOT NULL, verified_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS provider_runs (
          channel TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL,
          result_count INTEGER NOT NULL DEFAULT 0, last_attempt TEXT NOT NULL,
          last_success TEXT, error TEXT NOT NULL DEFAULT '',
          PRIMARY KEY(channel, source)
        );
        CREATE TABLE IF NOT EXISTS geocode_cache (
          city TEXT NOT NULL, country TEXT NOT NULL, latitude REAL NOT NULL,
          longitude REAL NOT NULL, display_name TEXT NOT NULL, source TEXT NOT NULL,
          fetched_at TEXT NOT NULL, PRIMARY KEY(city,country,source)
        );
        CREATE TABLE IF NOT EXISTS feed_cache (
          source TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS career_site_checks (
          company_id TEXT PRIMARY KEY, checked_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS saved_searches (
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
          payload TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS local_search_profile (
          id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL
        );
        """)
        self.db.commit()
        self._migrate_listing_keys()
        self._migrate_review_notes()

    def _migrate_review_notes(self):
        if self.db.execute("PRAGMA user_version").fetchone()[0] >= 2:
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("PRAGMA user_version").fetchone()[0] >= 2:
                return
            if "review_note" not in {row[1] for row in self.db.execute("PRAGMA table_info(opportunity_reviews)")}:
                self.db.execute("ALTER TABLE opportunity_reviews ADD COLUMN review_note TEXT NOT NULL DEFAULT ''")
            self.db.execute("PRAGMA user_version=2")

    def _migrate_listing_keys(self):
        if self.db.execute("PRAGMA user_version").fetchone()[0] >= 1:
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("PRAGMA user_version").fetchone()[0] >= 1:
                return
            rows = self.db.execute("SELECT id,canonical_url FROM opportunities WHERE instr(canonical_url,'?') > 0").fetchall()
            for row in rows:
                try:
                    identifier = opportunity_key(SimpleNamespace(canonical_url=row["canonical_url"]))
                except ValueError:
                    continue
                if identifier == row["id"] or self.db.execute("SELECT 1 FROM opportunities WHERE id=?", (identifier,)).fetchone():
                    continue
                self.db.execute("UPDATE opportunities SET id=? WHERE id=?", (identifier, row["id"]))
                self.db.execute("UPDATE opportunity_reviews SET opportunity_id=? WHERE opportunity_id=?", (identifier, row["id"]))
                self.db.execute("UPDATE opportunity_verifications SET opportunity_id=? WHERE opportunity_id=?", (identifier, row["id"]))
            self.db.execute("PRAGMA user_version=1")

    def backup(self, path):
        """Create a private SQLite snapshot without overwriting an existing file."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
        try:
            destination = sqlite3.connect(target)
            try:
                self.db.backup(destination)
            finally:
                destination.close()
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return target

    def clear_all(self):
        """Remove all local records, decisions, saved searches and caches."""
        self.db.execute("PRAGMA secure_delete=ON")
        with self.db:
            for statement in ("DELETE FROM opportunity_reviews", "DELETE FROM opportunity_verifications",
                              "DELETE FROM opportunities",
                              "DELETE FROM companies", "DELETE FROM provider_runs",
                              "DELETE FROM geocode_cache", "DELETE FROM feed_cache",
                              "DELETE FROM career_site_checks",
                              "DELETE FROM saved_searches", "DELETE FROM local_search_profile"):
                self.db.execute(statement)
        self.db.execute("VACUUM")

    def local_search_profile(self):
        row = self.db.execute("SELECT payload FROM local_search_profile WHERE id=1").fetchone()
        return json.loads(row["payload"]) if row else {}

    def save_local_search_profile(self, settings):
        self.db.execute("INSERT INTO local_search_profile VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                        (json.dumps(settings, ensure_ascii=False),))
        self.db.commit()

    def saved_searches(self):
        rows = self.db.execute("SELECT id,name,payload,updated_at FROM saved_searches ORDER BY name COLLATE NOCASE").fetchall()
        return [{"id": row["id"], "name": row["name"], "settings": json.loads(row["payload"]),
                 "updated_at": row["updated_at"]} for row in rows]

    def save_search(self, name, settings):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError("Search name must be 1 to 80 characters")
        if not isinstance(settings, dict) or settings.get("command") not in {"companies", "jobs", "freelance", "all"}:
            raise ValueError("Invalid scan type")
        location = settings.get("location", "")
        if not isinstance(location, str) or not 1 <= len(location.strip()) <= 120:
            raise ValueError("Location must be 1 to 120 characters")
        if not isinstance(settings.get("country"), str): raise ValueError("Invalid country")
        country = country_code(settings["country"])
        try:
            radius = float(settings.get("radius_km"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid radius") from exc
        if not math.isfinite(radius) or not 0 < radius <= 1000:
            raise ValueError("Radius must be between 0 and 1000 km")
        latitude, longitude = settings.get("latitude"), settings.get("longitude")
        if (latitude is None) != (longitude is None):
            raise ValueError("Enter both coordinates")
        normalized = {"command": settings["command"], "location": location.strip(),
                      "country": country, "radius_km": radius}
        if latitude is not None:
            try:
                latitude, longitude = float(latitude), float(longitude)
            except (TypeError, ValueError) as exc:
                raise ValueError("Invalid coordinates") from exc
            if not all(math.isfinite(x) for x in (latitude, longitude)) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
                raise ValueError("Invalid coordinates")
            normalized.update({"latitude": latitude, "longitude": longitude})
        if self.db.execute("SELECT COUNT(*) FROM saved_searches").fetchone()[0] >= 20 and not self.db.execute(
                "SELECT 1 FROM saved_searches WHERE name=?", (name.strip(),)).fetchone():
            raise ValueError("Saved search limit reached (20)")
        self.db.execute("""INSERT INTO saved_searches(name,payload,updated_at) VALUES(?,?,?)
          ON CONFLICT(name) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at""",
          (name.strip(), json.dumps(normalized, sort_keys=True), now()))
        self.db.commit()
        return self.db.execute("SELECT id FROM saved_searches WHERE name=?", (name.strip(),)).fetchone()[0]

    def delete_search(self, identifier):
        if not isinstance(identifier, int) or isinstance(identifier, bool):
            raise ValueError("Invalid saved search ID")
        self.db.execute("DELETE FROM saved_searches WHERE id=?", (identifier,))
        self.db.commit()

    def get_geocode(self, city, country, source):
        row = self.db.execute("""SELECT latitude,longitude,display_name FROM geocode_cache
          WHERE city=? AND country=? AND source=?""", (city.strip().casefold(), country, source)).fetchone()
        return (row["latitude"], row["longitude"], row["display_name"]) if row else None

    def put_geocode(self, city, country, source, latitude, longitude, display_name):
        self.db.execute("""INSERT INTO geocode_cache(city,country,latitude,longitude,display_name,source,fetched_at)
          VALUES(?,?,?,?,?,?,?) ON CONFLICT(city,country,source) DO UPDATE SET
          latitude=excluded.latitude,longitude=excluded.longitude,display_name=excluded.display_name,
          fetched_at=excluded.fetched_at""",
          (city.strip().casefold(), country, latitude, longitude, display_name, source, now()))
        self.db.commit()

    def get_feed_cache(self, source, max_age_hours=6):
        from datetime import timedelta
        row = self.db.execute("SELECT payload,fetched_at FROM feed_cache WHERE source=?", (source,)).fetchone()
        if not row or datetime.now(timezone.utc) - datetime.fromisoformat(row["fetched_at"]) >= timedelta(hours=max_age_hours):
            return None
        return json.loads(row["payload"])

    def put_feed_cache(self, source, records):
        self.db.execute("""INSERT INTO feed_cache(source,payload,fetched_at) VALUES(?,?,?)
          ON CONFLICT(source) DO UPDATE SET payload=excluded.payload,fetched_at=excluded.fetched_at""",
          (source, json.dumps(records, ensure_ascii=False), now()))
        self.db.commit()

    def upsert_company(self, company):
        key, timestamp = company_key(company), now()
        payload = json.dumps(company.to_dict(), sort_keys=True)
        old = self.db.execute("SELECT payload FROM companies WHERE id=?", (key,)).fetchone()
        changed = old is None or old["payload"] != payload
        self.db.execute("""INSERT INTO companies(id,name,source,canonical_url,payload,first_seen,last_seen,status)
          VALUES(?,?,?,?,?,?,?,'active') ON CONFLICT(id) DO UPDATE SET name=excluded.name,
          source=excluded.source,canonical_url=excluded.canonical_url,payload=excluded.payload,
          last_seen=excluded.last_seen,status='active'""",
          (key, company.name, company.source, company.website, payload, timestamp, timestamp))
        self.db.commit()
        return "new" if old is None else ("changed" if changed else "unchanged")

    def career_check_times(self):
        return {row["company_id"]: row["checked_at"] for row in
            self.db.execute("SELECT company_id, checked_at FROM career_site_checks")}

    def record_career_check(self, company):
        checked_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        self.db.execute("""INSERT INTO career_site_checks(company_id,checked_at) VALUES(?,?)
            ON CONFLICT(company_id) DO UPDATE SET checked_at=excluded.checked_at""",
            (company_key(company), checked_at))
        self.db.commit()

    def upsert_opportunity(self, item):
        key, timestamp = opportunity_key(item), now()
        payload = json.dumps(item.to_dict(), sort_keys=True)
        fingerprint = source_fingerprint(item)
        old = self.db.execute("SELECT fingerprint FROM opportunities WHERE id=?", (key,)).fetchone()
        state = "new" if old is None else ("changed" if old["fingerprint"] != fingerprint else "unchanged")
        self.db.execute("""INSERT INTO opportunities(id,opportunity_type,source,canonical_url,payload,fingerprint,first_seen,last_seen,status)
          VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET opportunity_type=excluded.opportunity_type,
          source=excluded.source,canonical_url=excluded.canonical_url,payload=excluded.payload,
          fingerprint=excluded.fingerprint,last_seen=excluded.last_seen,status=excluded.status""",
          (key, item.opportunity_type, item.source, item.canonical_url, payload, fingerprint,
           timestamp, timestamp, item.status))
        self.db.commit()
        return state

    def records(self, kind=None, states=None):
        table = "companies" if kind == "company" else "opportunities"
        if kind == "company":
            rows = self.db.execute("SELECT id,payload,first_seen,last_seen FROM companies ORDER BY first_seen DESC").fetchall()
        else:
            rows = self.db.execute("""SELECT o.id,o.payload,o.fingerprint,o.first_seen,o.last_seen,
                COALESCE(r.review_state,'new') AS review_state, COALESCE(r.review_note,'') AS review_note,
                v.source_fingerprint,v.evidence_url,v.work_eligibility,
                v.application_cost,v.posting_open,v.verified_at
                FROM opportunities o LEFT JOIN opportunity_reviews r ON r.opportunity_id=o.id
                LEFT JOIN opportunity_verifications v ON v.opportunity_id=o.id
                ORDER BY o.first_seen DESC""").fetchall()
        result = []
        for row in rows:
            item = json.loads(row["payload"])
            item.update({"id": row["id"], "first_seen": row["first_seen"], "last_seen": row["last_seen"]})
            if kind != "company":
                item["review_state"] = row["review_state"]
                item["review_note"] = row["review_note"]
                current = verification_current(row, row["fingerprint"])
                item["verification_stale"] = bool(row["source_fingerprint"] and not current)
                item["verification_stale_reason"] = ("source_changed" if row["source_fingerprint"] != row["fingerprint"]
                    else "check_expired") if item["verification_stale"] else ""
                item["verification"] = ({key: row[key] for key in ("evidence_url", "work_eligibility",
                    "application_cost", "posting_open", "verified_at")} if current else None)
                item["verification_state"] = "verified" if current and row["posting_open"] and \
                    row["work_eligibility"] == "eligible_from_germany" and row["application_cost"] == "free" \
                    else "unverified"
            result.append(item)
        return result

    def verification_for(self, item):
        row = self.db.execute("""SELECT source_fingerprint,evidence_url,work_eligibility,
            application_cost,posting_open,verified_at FROM opportunity_verifications
            WHERE opportunity_id=?""", (opportunity_key(item),)).fetchone()
        if not verification_current(row, source_fingerprint(item)):
            return None
        return {key: row[key] for key in ("evidence_url", "work_eligibility",
            "application_cost", "posting_open", "verified_at")}

    def set_verification(self, opportunity_id, work_eligibility=None, application_cost=None,
                         posting_open=None, clear=False):
        row = self.db.execute("SELECT payload,fingerprint FROM opportunities WHERE id=?",
                              (opportunity_id,)).fetchone()
        if not row: raise ValueError("Opportunity not found")
        if clear:
            self.db.execute("DELETE FROM opportunity_verifications WHERE opportunity_id=?", (opportunity_id,))
            self.db.commit()
            return
        if work_eligibility not in {"eligible_from_germany", "ineligible_from_germany", "unverified"}:
            raise ValueError("Choose a work eligibility result")
        if application_cost not in {"free", "paid", "credits", "subscription", "unverified"}:
            raise ValueError("Choose an application cost result")
        if not isinstance(posting_open, bool):
            raise ValueError("Confirm whether the listing is still open")
        item = json.loads(row["payload"])
        evidence = item.get("source_evidence_url") or item.get("canonical_url") or ""
        parsed = urlsplit(evidence)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("An HTTPS source link is required for verification")
        self.db.execute("""INSERT INTO opportunity_verifications(opportunity_id,source_fingerprint,
          evidence_url,work_eligibility,application_cost,posting_open,verified_at)
          VALUES(?,?,?,?,?,?,?) ON CONFLICT(opportunity_id) DO UPDATE SET
          source_fingerprint=excluded.source_fingerprint,evidence_url=excluded.evidence_url,
          work_eligibility=excluded.work_eligibility,application_cost=excluded.application_cost,
          posting_open=excluded.posting_open,verified_at=excluded.verified_at""",
          (opportunity_id, row["fingerprint"], evidence, work_eligibility,
           application_cost, int(posting_open), now()))
        self.db.commit()

    def set_review_state(self, opportunity_id, state):
        allowed = {"new", "saved", "dismissed", "proposed", "submitted", "blocked"}
        if state not in allowed: raise ValueError("Invalid review state")
        found = self.db.execute("SELECT 1 FROM opportunities WHERE id=?", (opportunity_id,)).fetchone()
        if not found: raise ValueError("Opportunity not found")
        self.db.execute("""INSERT INTO opportunity_reviews(opportunity_id,review_state,updated_at)
          VALUES(?,?,?) ON CONFLICT(opportunity_id) DO UPDATE SET
          review_state=excluded.review_state,updated_at=excluded.updated_at""",
          (opportunity_id, state, now()))
        self.db.commit()

    def set_review_note(self, opportunity_id, note):
        if not isinstance(note, str) or len(note) > 4000:
            raise ValueError("Review note must be at most 4,000 characters")
        if not self.db.execute("SELECT 1 FROM opportunities WHERE id=?", (opportunity_id,)).fetchone():
            raise ValueError("Opportunity not found")
        self.db.execute("""INSERT INTO opportunity_reviews(opportunity_id,review_note,updated_at)
          VALUES(?,?,?) ON CONFLICT(opportunity_id) DO UPDATE SET
          review_note=excluded.review_note,updated_at=excluded.updated_at""",
          (opportunity_id, note.strip(), now()))
        self.db.commit()

    def record_provider_run(self, channel, source, status, count=0, error=""):
        if status == "error" and getattr(error, "code", None) == 429:
            status = "rate_limited"
        if status not in {"ok", "empty", "error", "rate_limited", "not_configured"}:
            raise ValueError("Invalid provider status")
        timestamp = now()
        error_label = (f"{type(error).__name__} {getattr(error, 'code', '')}".strip()
                       if isinstance(error, BaseException) else str(error))
        self.db.execute("""INSERT INTO provider_runs(channel,source,status,result_count,last_attempt,last_success,error)
          VALUES(?,?,?,?,?,?,?) ON CONFLICT(channel,source) DO UPDATE SET
          status=excluded.status,result_count=excluded.result_count,last_attempt=excluded.last_attempt,
          last_success=CASE WHEN excluded.status IN ('ok','empty') THEN excluded.last_success
                            ELSE provider_runs.last_success END,error=excluded.error""",
          (channel, source, status, count, timestamp, timestamp if status in {"ok", "empty"} else None, error_label[:120]))
        self.db.commit()

    def provider_runs(self):
        rows = self.db.execute("""SELECT channel,source,status,result_count,last_attempt,last_success,error
            FROM provider_runs ORDER BY channel,source""").fetchall()
        return [dict(row) for row in rows]

    def export(self, path, kind=None):
        rows = self.records(kind)
        target = Path(path)
        if target.suffix.lower() == ".csv":
            fields = sorted({k for row in rows for k in row})
            from .shortlist import safe_cell
            with private_text_writer(target, newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows({key: safe_cell(value) for key, value in row.items()} for row in rows)
        else:
            with private_text_writer(target) as f:
                f.write(json.dumps(rows, indent=2, ensure_ascii=False))
        return target
