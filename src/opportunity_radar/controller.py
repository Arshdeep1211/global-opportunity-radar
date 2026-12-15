import json
import math
import os
import defusedxml.ElementTree as ET
from dataclasses import fields
from pathlib import Path
from urllib.parse import urlparse
from datetime import date, datetime, timezone

from .geo import within_radius
from .geocoding import geocode_city, validate_geocoder
from .countries import country_code
from .normalize import company_key
from .models import Company
from .providers.base import NotConfiguredProvider
from .providers.companies import AmapProvider, BaiduProvider, OverpassProvider, LicensedCsvProvider, OsmExtractProvider
from .providers.freelance import FreelancerProvider, JsonFeedProvider, HackerNewsProvider, TenderFeedProvider, TedProvider, WorldBankProvider
from .providers.jobs import CareerDiscovery, GenericCareerProvider, GreenhouseProvider, LeverProvider, AshbyProvider, SmartRecruitersProvider, PersonioProvider, RemotiveProvider, ArbeitnowProvider
from .scoring import KeywordScorer
from .storage import Store


def _provider_error(source, exc):
    code = getattr(exc, "code", None)
    return f"{source}: {type(exc).__name__}" + (f" {code}" if code is not None else "")


class Radar:
    """Single deterministic controller. Providers are called in configured order."""
    def __init__(self, config):
        self.config = dict(config)
        mode = config.get("deployment_mode", "local")
        if mode not in {"local", "hosted"}:
            raise ValueError("deployment_mode must be local or hosted")
        if mode == "hosted":
            gated = (set(config.get("jobs", {}).get("providers", [])) - {"workday"}) | \
                (set(config.get("freelance", {}).get("providers", [])) - {"sample_import"})
            agreements = config.get("source_agreements", {})
            missing = sorted(name for name in gated if not isinstance(agreements.get(name), dict) or
                agreements[name].get("approved_use") != "hosted" or
                not str(agreements[name].get("reference", "")).strip())
            if missing:
                raise ValueError("Hosted use requires documented source agreements for: " + ", ".join(missing))
            companies = config.get("companies", {})
            default_names = companies.get("providers", ["openstreetmap_overpass"])
            names = set(default_names) | set(companies.get("china_providers", ["amap", "baidu", *default_names]))
            if "licensed_csv" in names and not (companies.get("csv_file") and companies.get("csv_license") and companies.get("csv_attribution")):
                raise ValueError("Hosted licensed CSV requires file, license and attribution")
            if "licensed_csv" in names and not Path(companies["csv_file"]).is_file():
                raise ValueError("Hosted licensed CSV file is missing")
            if "openstreetmap_extract" in names:
                extracts = companies.get("osm_extract_files")
                if extracts is not None:
                    if not isinstance(extracts, dict) or not extracts:
                        raise ValueError("Hosted OSM extract routes must be a nonempty country mapping")
                    for route_country, path in extracts.items():
                        country_code(route_country)
                        if not Path(path).is_file():
                            raise ValueError("Hosted OSM extract file is missing")
                elif not Path(companies.get("osm_extract_file", "")).is_file():
                    raise ValueError("Hosted OSM extract file is missing")
            if names.isdisjoint({"openstreetmap", "openstreetmap_overpass", "osm"}):
                if names.isdisjoint({"licensed_csv", "openstreetmap_extract"}):
                    raise ValueError("Hosted mode requires a controlled or contracted company source")
            else:
                endpoint = companies.get("overpass_endpoint", "")
                public_hosts = {"overpass-api.de", "overpass.kumi.systems", "overpass.nchc.org.tw", "overpass.private.coffee"}
                endpoints = companies.get("overpass_endpoints", [endpoint])
                if not endpoints or any(not urlparse(value).hostname or (urlparse(value).hostname or "").lower() in public_hosts for value in endpoints) or companies.get("overpass_kind") != "controlled":
                    raise ValueError("Hosted mode requires a controlled or contracted Overpass endpoint")
        self.store = Store(config.get("database", "data/opportunities.sqlite3"))
        if mode == "local":
            self.config["filters"] = {**config.get("filters", {}), **self.store.local_search_profile()}

    PROFILE_LISTS = ("include_keywords", "include_job_title_keywords", "excluded_title_keywords",
                     "excluded_seniorities", "exclude_keywords", "include_tender_title_keywords",
                     "excluded_tender_title_keywords")
    PROFILE_FLAGS = ("free_application_only", "require_germany_eligibility")

    def search_profile(self):
        filters = self.config.get("filters", {})
        return {**{key: filters.get(key, []) for key in self.PROFILE_LISTS},
                **{key: bool(filters.get(key, False)) for key in self.PROFILE_FLAGS},
                "max_age_days": filters.get("max_age_days")}

    def save_search_profile(self, data):
        if self.config.get("deployment_mode", "local") != "local":
            raise ValueError("Local profile editing is disabled for hosted configurations")
        if set(data) != {*self.PROFILE_LISTS, *self.PROFILE_FLAGS, "max_age_days"}:
            raise ValueError("Invalid profile fields")
        settings = {}
        for key in self.PROFILE_LISTS:
            values = data[key]
            if not isinstance(values, list) or len(values) > 100 or any(not isinstance(v, str) or len(v) > 120 for v in values):
                raise ValueError("Each keyword list accepts up to 100 short terms")
            settings[key] = list(dict.fromkeys(v.strip() for v in values if v.strip()))
        for key in self.PROFILE_FLAGS:
            if not isinstance(data[key], bool):
                raise ValueError("Invalid profile checkbox")
            settings[key] = data[key]
        age = data["max_age_days"]
        if age is not None and (type(age) is not int or not 1 <= age <= 90):
            raise ValueError("Posting age must be 1–90 days or blank")
        settings["max_age_days"] = age
        self.store.save_local_search_profile(settings)
        self.config["filters"].update(settings)
        return self.search_profile()

    def _company_providers(self, country):
        cfg = self.config.get("companies", {})
        normalized_country = country_code(country)
        providers = []
        default_names = cfg.get("providers", ["openstreetmap_overpass"])
        names = cfg.get("china_providers", ["amap", "baidu", *default_names]) if country.upper() in {"CN", "CHN", "CHINA"} else default_names
        for name in names:
            if name in ("openstreetmap", "openstreetmap_overpass", "osm"):
                endpoints = cfg.get("overpass_endpoints") or [cfg.get("overpass_endpoint", "https://overpass-api.de/api/interpreter")]
                providers.extend(OverpassProvider(endpoint) for endpoint in endpoints)
            elif name == "amap": providers.append(AmapProvider())
            elif name == "baidu": providers.append(BaiduProvider())
            elif name == "licensed_csv": providers.append(LicensedCsvProvider(
                cfg.get("csv_file", ""), cfg.get("csv_license", ""), cfg.get("csv_attribution", "")))
            elif name == "openstreetmap_extract":
                routes = cfg.get("osm_extract_files")
                if routes is not None:
                    if not isinstance(routes, dict): raise ValueError("OSM extract routes must be a country mapping")
                    mapped = {country_code(key): value for key, value in routes.items()}
                    path = mapped.get(normalized_country)
                else:
                    path = cfg.get("osm_extract_file", "")
                if path: providers.append(OsmExtractProvider(path))
        return providers

    def scan_companies(self, location, radius_km, latitude=None, longitude=None, country=None, query_text=None):
        cfg = self.config.get("locations", {}).get(location, {})
        center_source = "manual" if latitude is not None and longitude is not None else "config"
        center_label = location
        latitude = latitude if latitude is not None else cfg.get("latitude")
        longitude = longitude if longitude is not None else cfg.get("longitude")
        country = country_code(country or cfg.get("country", ""))
        if latitude is None or longitude is None:
            geocoder = self.config.get("geocoding", {})
            endpoint = geocoder.get("endpoint", "")
            if not endpoint:
                raise ValueError("This city has no saved coordinates. Enter its latitude and longitude, or add it to the config.")
            validate_geocoder(geocoder)
            cached = self.store.get_geocode(location, country, endpoint)
            if cached is None:
                cached = geocode_city(location, country, geocoder)
                self.store.put_geocode(location, country, endpoint, *cached)
            latitude, longitude = cached[:2]
            center_label = cached[2]
            center_source = "controlled_geocoder"
        latitude, longitude = float(latitude), float(longitude)
        if not (math.isfinite(latitude) and math.isfinite(longitude) and -90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("Latitude must be -90 to 90 and longitude -180 to 180")
        radius_km = float(radius_km)
        if not math.isfinite(radius_km) or not 0 < radius_km <= 1000:
            raise ValueError("Radius must be between 0 and 1000 km")
        query = {"text": query_text or f"companies near {location}", "latitude": latitude,
          "longitude": longitude, "radius_km": radius_km}
        found, errors = [], []
        for provider in self._company_providers(country):
            source = provider.name + (":" + (urlparse(provider.endpoint).hostname or "") if hasattr(provider, "endpoint") else "")
            try:
                results = provider.search(query)
                self.store.record_provider_run("companies", source, "ok" if results else "empty", len(results))
                if results:
                    found.extend(results)
                    if any(within_radius(item, latitude, longitude, radius_km) for item in results):
                        break
            except (NotImplementedError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                errors.append(_provider_error(source, exc))
                self.store.record_provider_run("companies", source, "not_configured" if isinstance(exc, NotImplementedError) else "error", error=exc)
        accepted, seen = [], set()
        excluded_categories = {value.casefold() for value in self.config.get("companies", {}).get("exclude_categories", [])}
        for company in found:
            if company.category.casefold() in excluded_categories:
                continue
            if within_radius(company, latitude, longitude, radius_km):
                key = company_key(company)
                if key not in seen:
                    seen.add(key)
                    if not isinstance(company.metadata, dict):
                        company.metadata = {}
                    if company.country:
                        try:
                            company.country = country_code(company.country)
                        except ValueError:
                            company.metadata["unrecognized_source_country"] = company.country
                            company.country = ""
                    if not company.country:
                        company.metadata["search_center_country"] = country
                    self.store.upsert_company(company); accepted.append(company)
        self._export(accepted, "companies", self.config.get("companies", {}))
        return {"count": len(accepted), "companies": [x.to_dict() for x in accepted], "provider_errors": errors,
                "center": {"latitude": latitude, "longitude": longitude, "country": country,
                           "label": center_label, "source": center_source}}

    def scan_jobs(self):
        cfg = self.config.get("jobs", {})
        rows, errors = [], []
        ats_totals = {"greenhouse": 0, "lever": 0, "ashby": 0, "smartrecruiters": 0, "personio": 0, "generic": 0}
        ats_attempts = dict.fromkeys(ats_totals, 0)
        # Company records are enriched through predictable career URL and ATS detection.
        allowed_domains = None
        if self.config.get("deployment_mode", "local") != "local":
            allowed_domains = cfg.get("career_site_allowed_domains")
            if not isinstance(allowed_domains, list) or not allowed_domains or any(
                    not isinstance(domain, str) or not domain or urlparse("https://" + domain).hostname != domain
                    or "." not in domain for domain in allowed_domains):
                raise ValueError("Hosted career scans require approved career_site_allowed_domains")
            allowed_domains = set(allowed_domains)
        discovery = CareerDiscovery(allowed_domains)
        companies = [Company(**{field.name: row.get(field.name) for field in fields(Company)})
                     for row in self.store.records("company")]
        checks = max(0, min(int(cfg.get("career_site_checks", 15)), 100))
        checked = self.store.career_check_times()
        preferred = {str(value).casefold() for value in cfg.get("career_priority_categories", ["it", "consulting", "research", "engineer"])}
        candidates = [company for company in companies if company.website and not (
            company.careers_url and discovery.detector.detect(company.careers_url) != "generic")]
        candidates.sort(key=lambda company: (company_key(company) in checked,
            checked.get(company_key(company), ""), company.category.casefold() not in preferred,
            company.distance_km if company.distance_km is not None else float("inf"), company.name.casefold()))
        selected = {company_key(company) for company in candidates[:checks]}
        for company in companies:
            fetch = company_key(company) in selected
            discovery.discover(company, fetch=fetch)
            if fetch: self.store.record_career_check(company)
            self.store.upsert_company(company)
            if company.ats == "greenhouse":
                ats_attempts["greenhouse"] += 1
                token = cfg.get("greenhouse_tokens", {}).get(company.name) or urlparse(company.careers_url).path.strip("/").split("/")[0]
                try:
                    found = GreenhouseProvider().search({"board_token": token, "company": company.name})
                    rows.extend(found); ats_totals["greenhouse"] += len(found)
                except (OSError, ValueError, TypeError, AttributeError) as exc: errors.append(_provider_error("greenhouse/" + company.name, exc))
            elif company.ats == "lever":
                ats_attempts["lever"] += 1
                career = urlparse(company.careers_url)
                site = cfg.get("lever_sites", {}).get(company.name) or career.path.strip("/").split("/")[0]
                region = "eu" if career.hostname == "jobs.eu.lever.co" else "global"
                try:
                    found = LeverProvider().search({"site": site, "company": company.name, "region": region})
                    rows.extend(found); ats_totals["lever"] += len(found)
                except (OSError, ValueError, TypeError, AttributeError) as exc: errors.append(_provider_error("lever/" + company.name, exc))
            elif company.ats in {"ashby", "smartrecruiters"}:
                name = company.ats
                ats_attempts[name] += 1
                site = urlparse(company.careers_url).path.strip("/").split("/")[0]
                provider = AshbyProvider() if name == "ashby" else SmartRecruitersProvider()
                try:
                    found = provider.search({"board": site, "company_id": site, "company": company.name})
                    rows.extend(found); ats_totals[name] += len(found)
                except (OSError, ValueError, TypeError, AttributeError) as exc: errors.append(_provider_error(name + "/" + company.name, exc))
            elif company.ats == "personio":
                host = urlparse(company.careers_url).hostname or ""
                tenant = host.removesuffix(".jobs.personio.de") if host.endswith(".jobs.personio.de") else ""
                if not tenant: continue
                ats_attempts["personio"] += 1
                try:
                    found = PersonioProvider().search({"tenant": tenant, "company": company.name})
                    rows.extend(found); ats_totals["personio"] += len(found)
                except (OSError, ValueError, TypeError, AttributeError, ET.ParseError) as exc: errors.append(_provider_error("personio/" + company.name, exc))
            elif company.ats == "generic" and fetch and company.metadata.get("career_url_confirmed") and "generic" in cfg.get("providers", []):
                ats_attempts["generic"] += 1
                try:
                    found = GenericCareerProvider().search({"url": company.careers_url, "company": company.name,
                        "allowed_domains": allowed_domains})
                    rows.extend(found); ats_totals["generic"] += len(found)
                except (OSError, ValueError, TypeError, AttributeError) as exc:
                    errors.append(_provider_error("generic/" + company.name, exc))
        for name, count in ats_totals.items():
            self.store.record_provider_run("jobs", name, "error" if any(x.startswith(name + "/") for x in errors) else "not_configured" if not ats_attempts[name] else "ok" if count else "empty", count,
                                           "; ".join(x for x in errors if x.startswith(name + "/")))
        for name in cfg.get("providers", []):
            if name == "workday":
                self.store.record_provider_run("jobs", name, "not_configured")
            elif name == "generic":
                continue
            elif name in {"remotive", "arbeitnow"}:
                try:
                    settings = {"pages": max(1, min(int(cfg.get("arbeitnow_pages", 1)), 3))} if name == "arbeitnow" else {}
                    cache_key = name + ":pages=" + str(settings["pages"]) if settings else name
                    cached = self.store.get_feed_cache(cache_key, max_age_hours=6)
                    if cached is None:
                        found = (RemotiveProvider() if name == "remotive" else ArbeitnowProvider()).search(settings)
                        self.store.put_feed_cache(cache_key, [item.to_dict() for item in found])
                    else:
                        from .models import Opportunity
                        found = [Opportunity(**item) for item in cached]
                    rows.extend(found)
                    self.store.record_provider_run("jobs", name, "ok" if found else "empty", len(found))
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    self.store.record_provider_run("jobs", name, "error", error=exc)
                    errors.append(_provider_error(name, exc))
            elif name in {"freehire", "jobspy"}:
                if name == "freehire" and not cfg.get("freehire_file"):
                    self.store.record_provider_run("jobs", name, "not_configured")
                    continue
                try:
                    found = self._optional_job_source(name, cfg)
                    rows.extend(found)
                    self.store.record_provider_run("jobs", name, "ok" if found else "empty", len(found))
                except ImportError as exc:
                    self.store.record_provider_run("jobs", name, "not_configured", error=exc)
                    errors.append(_provider_error(name, exc))
                except Exception as exc:  # Third-party adapters must not abort the whole scan.
                    self.store.record_provider_run("jobs", name, "error", error=exc)
                    errors.append(_provider_error(name, exc))
        result = self._save(rows, "jobs", cfg)
        result["provider_errors"] = errors
        return result

    def _optional_job_source(self, name, cfg):
        if name == "freehire":
            path = Path(cfg["freehire_file"])
            if path.stat().st_size > 5_000_000: raise ValueError("freehire import is too large")
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, (list, dict)):
                raise ValueError("freehire import must be a list or object")
            if isinstance(data, dict) and "jobs" not in data:
                raise ValueError("freehire import is missing its jobs array")
            values = data if isinstance(data, list) else data["jobs"]
            if not isinstance(values, list) or any(not isinstance(value, dict) for value in values):
                raise ValueError("freehire import must contain a jobs array of objects")
            from .models import Opportunity
            return [Opportunity(title=x.get("title", ""), opportunity_type="job", source="freehire",
              canonical_url=x.get("url", ""), description=x.get("description", ""), company=x.get("company", ""),
              location=x.get("location", ""), posted_at=x.get("posted_at", ""), source_evidence_url=x.get("url", ""), metadata=x) for x in values]
        if name == "jobspy":
            from jobspy import scrape_jobs
            frame = scrape_jobs(site_name=cfg.get("jobspy_sites", ["indeed"]), search_term=cfg.get("search_term", ""),
                location=cfg.get("location", ""), results_wanted=int(cfg.get("results_wanted", 20)))
            from .models import Opportunity
            return [Opportunity(title=str(x.get("title", "")), opportunity_type="job", source="jobspy",
                  canonical_url=str(x.get("job_url", "")), description=str(x.get("description", "")),
                  company=str(x.get("company", "")), location=str(x.get("location", "")),
                  posted_at=str(x.get("date_posted", "") or ""),
                  work_type=str(x.get("job_type", "") or ""),
                  source_evidence_url=str(x.get("job_url", "")),
                  metadata={"site": str(x.get("site", "")), "remote": x.get("is_remote"),
                            "job_type": str(x.get("job_type", "") or "")})
              for _, x in frame.iterrows()]
        return []  # provider-specific APIs are intentionally opt-in adapters

    def scan_freelance(self):
        cfg = self.config.get("freelance", {})
        rows, errors = [], []
        providers = cfg.get("providers", [])
        for name in providers:
            try:
                before = len(rows)
                if name == "freelancer":
                    settings = cfg.get("freelancer", {})
                    if not os.environ.get(settings.get("token_env", "FREELANCER_API_TOKEN")):
                        self.store.record_provider_run("freelance", name, "not_configured"); continue
                    rows.extend(FreelancerProvider().search(settings))
                elif name in {"malt", "peopleperhour", "workana", "linkedin_signals", "sample_import"}:
                    path = cfg.get("ingestion_files", {}).get(name, f"data/inbox/{name}.json")
                    if not Path(path).is_file():
                        self.store.record_provider_run("freelance", name, "not_configured"); continue
                    rows.extend(JsonFeedProvider(name, path).search({}))
                elif name == "hacker_news":
                    path = cfg.get("ingestion_files", {}).get(name, "data/inbox/hacker_news.json")
                    if Path(path).is_file():
                        rows.extend(JsonFeedProvider(name, path).search({}))
                    else:
                        cached = self.store.get_feed_cache(name, max_age_hours=6)
                        if cached is None:
                            found = HackerNewsProvider().search(cfg.get("hacker_news", {}))
                            self.store.put_feed_cache(name, [item.to_dict() for item in found])
                        else:
                            from .models import Opportunity
                            found = [Opportunity(**item) for item in cached]
                        rows.extend(found)
                elif name == "ted":
                    settings = cfg.get("tender_feeds", {}).get("ted", {})
                    if not settings.get("query"):
                        self.store.record_provider_run("freelance", name, "not_configured"); continue
                    rows.extend(TedProvider().search(settings))
                elif name == "world_bank": rows.extend(WorldBankProvider().search(cfg.get("tender_feeds", {}).get("world_bank", {})))
                elif name == "ungm":
                    settings = cfg.get("tender_feeds", {}).get(name, {})
                    if not settings.get("url"):
                        self.store.record_provider_run("freelance", name, "not_configured"); continue
                    rows.extend(TenderFeedProvider(name).search(settings))
                else:
                    self.store.record_provider_run("freelance", name, "not_configured"); continue
                count = len(rows) - before
                self.store.record_provider_run("freelance", name, "ok" if count else "empty", count)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                errors.append(_provider_error(name, exc))
                self.store.record_provider_run("freelance", name, "error", error=exc)
        result = self._save(rows, "freelance", cfg)
        result["provider_errors"] = errors
        return result

    def scan_all(self, location, radius_km, **kwargs):
        return {"companies": self.scan_companies(location, radius_km, **kwargs),
          "jobs": self.scan_jobs(), "freelance": self.scan_freelance()}

    def _save(self, rows, kind, cfg):
        # Deterministic hard filters run before optional scoring.
        kept, states = [], {"new": 0, "changed": 0, "unchanged": 0, "filtered": 0}
        filter_reasons = {}
        dedup = set()
        from .normalize import opportunity_key
        for item in rows:
            verification = self.store.verification_for(item)
            reason = self.screening_reason(item, verification)
            if reason:
                states["filtered"] += 1
                filter_reasons[reason] = filter_reasons.get(reason, 0) + 1
                item.status = "rejected"
                self.store.upsert_opportunity(item)
                continue
            item.status = "open"
            item.metadata.setdefault("screening", {})
            item.metadata["screening"].update({
                "work_eligibility": (verification or {}).get("work_eligibility") if (verification or {}).get("work_eligibility") not in (None, "unverified") else item.metadata.get("work_eligibility", "unverified"),
                "application_cost": (verification or {}).get("application_cost") if (verification or {}).get("application_cost") not in (None, "unverified") else item.application_cost or item.metadata.get("application_cost", "unverified"),
                "posted_date_verified": _posted_date(item.posted_at) is not None,
            })
            key = opportunity_key(item)
            if key in dedup: continue
            dedup.add(key)
            item.score = self._score(item)
            state = self.store.upsert_opportunity(item)
            states[state] += 1
            if state != "unchanged": kept.append(item.to_dict())
        self._export([type("Record", (), {"to_dict": lambda self, row=row: row})() for row in kept], kind, cfg)
        return {"counts": states, "filter_reasons": filter_reasons, "items": kept}

    def add_manual_lead(self, data):
        """Save a person-supplied lead without fetching its URL or inventing facts."""
        from .models import Opportunity
        from .normalize import opportunity_key
        limits = {"title": 250, "url": 2048, "opportunity_type": 20, "company": 250,
                  "location": 250, "posted_at": 10, "description": 4000}
        fields = {}
        for name, limit in limits.items():
            value = data.get(name, "")
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f"Invalid {name}")
            fields[name] = value.strip()
        if not fields["title"] or fields["opportunity_type"] not in {"job", "freelance", "tender"}:
            raise ValueError("Enter a title and choose a lead type")
        url = fields.pop("url")
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or any(ch.isspace() for ch in url):
            raise ValueError("Enter a public HTTPS listing URL without credentials")
        if fields["posted_at"] and _posted_date(fields["posted_at"]) is None:
            raise ValueError("Enter a valid posting date or leave it blank")
        item = Opportunity(**fields, source="manual", canonical_url=url, source_evidence_url=url)
        identifier = opportunity_key(item)
        existing = self.store.db.execute("SELECT 1 FROM opportunities WHERE id=?", (identifier,)).fetchone()
        if existing:
            return {"id": identifier, "already_exists": True}
        result = self._save([item], "manual", {})
        self.store.set_review_state(identifier, "saved")
        return {"id": identifier, "already_exists": False, "filter_reasons": result["filter_reasons"]}

    def screening_reason(self, item, verification=None):
        """Return the current profile's rejection reason for an opportunity."""
        field = item.get if isinstance(item, dict) else lambda key, default=None: getattr(item, key, default)
        hard = self.config.get("filters", {})
        metadata = field("metadata", {}) or {}
        verification = verification if verification is not None else field("verification", None)
        verification = verification or {}
        if verification.get("posting_open") == 0:
            return "Source listing closed"
        deadline = _posted_date(field("deadline", ""))
        if deadline is not None and deadline < date.today():
            return "Application deadline passed"
        allowed_countries = hard.get("allowed_countries") or []
        if allowed_countries and field("country"):
            targets = {country_code(value) for value in allowed_countries}
            try:
                source_country = country_code(field("country"))
            except ValueError:
                source_country = ""
            if source_country and source_country not in targets:
                return "Outside target countries"
        for field_name, rule_name, reason in (
            ("work_type", "allowed_work_types", "Outside target work types"),
            ("language", "allowed_languages", "Outside target languages")):
            wanted = [str(value).strip().casefold() for value in hard.get(rule_name, []) if str(value).strip()]
            actual = str(field(field_name, "") or "").casefold()
            if wanted and actual and not any(value in actual for value in wanted):
                return reason
        seniority = str(field("seniority", "") or "").casefold()
        excluded_seniorities = [str(value).strip().casefold() for value in hard.get("excluded_seniorities", []) if str(value).strip()]
        if seniority and any(value in seniority for value in excluded_seniorities):
            return "Excluded seniority"
        title = str(field("title", "") or "").casefold()
        excluded_titles = [str(value).strip().casefold() for value in hard.get("excluded_title_keywords", []) if str(value).strip()]
        if any(value in title for value in excluded_titles):
            return "Excluded title"
        text = " ".join(str(field(key, "") or "") for key in ("title", "description", "company")).casefold()
        exclusion_text = " ".join((text, *(str(field(key, "") or "").casefold()
            for key in ("work_type", "seniority", "rate"))))
        excluded = [str(word).strip().casefold() for word in hard.get("exclude_keywords", []) if str(word).strip()]
        if any(word in exclusion_text for word in excluded):
            return "Excluded keyword"
        include = [str(word).strip().casefold() for word in hard.get("include_keywords", []) if str(word).strip()]
        if include and not any(word in text for word in include):
            return "Outside target roles"
        title_terms = hard.get("include_job_title_keywords", [])
        if field("opportunity_type") == "job" and title_terms:
            if not any(term.casefold() in title for term in title_terms):
                return "Outside target job titles"
        if field("opportunity_type") == "tender":
            excluded_tender = [str(term).strip().casefold() for term in hard.get("excluded_tender_title_keywords", []) if str(term).strip()]
            included_tender = [str(term).strip().casefold() for term in hard.get("include_tender_title_keywords", []) if str(term).strip()]
            if any(term in title for term in excluded_tender):
                return "Excluded tender title"
            if included_tender and not any(term in title for term in included_tender):
                return "Outside target tender titles"
        if hard.get("max_age_days") is not None:
            posted = _posted_date(field("posted_at", ""))
            if posted is None: return "Posting date unavailable"
            age = (date.today() - posted).days
            if age < 0: return "Posting date is in the future"
            normal = int(hard["max_age_days"])
            exception = int(hard.get("freshness_exception_days", normal))
            if age > normal and not (metadata.get("active_recent") and age <= exception):
                return "Outside freshness window"
        cost = verification.get("application_cost")
        if cost in (None, "unverified"):
            cost = field("application_cost", "") or metadata.get("application_cost")
        eligibility = verification.get("work_eligibility")
        if eligibility in (None, "unverified"):
            eligibility = field("remote_eligibility", "") or metadata.get("work_eligibility")
        if hard.get("free_application_only") and cost in {"paid", "credits", "subscription"}:
            return "Paid application route"
        if hard.get("require_germany_eligibility") and eligibility == "ineligible_from_germany":
            return "Not eligible from Germany"
        return None

    def company_screening_reason(self, item):
        source = item.get("source", "")
        metadata = item.get("metadata") or {}
        allowed = {provider.name for provider in self._company_providers(
            item.get("country") or metadata.get("search_center_country") or "DE")}
        if source not in allowed:
            return "Source is not enabled in the current configuration"
        excluded = {value.casefold() for value in self.config.get("companies", {}).get("exclude_categories", [])}
        if str(item.get("category", "")).casefold() in excluded:
            return "Excluded company category"
        return None

    def _score(self, item):
        scorer = self.config.get("scoring", {}).get("mode", "none")
        if scorer == "keyword":
            return KeywordScorer(self.config.get("scoring", {}).get("keywords", [])).score(item)
        return None

    def _export(self, rows, kind, cfg):
        for path in cfg.get("exports", []):
            ext = Path(path).suffix.lower()
            if ext not in {".csv", ".json"}: continue
            from .storage import private_text_writer
            # Scan output exports are current scan results, rather than the whole database.
            import csv
            records = [r.to_dict() for r in rows]
            target = Path(path)
            if ext == ".json":
                with private_text_writer(target) as f:
                    f.write(json.dumps(records, indent=2, ensure_ascii=False))
            else:
                fields = sorted({k for r in records for k in r})
                with private_text_writer(target, newline="") as f:
                    from .shortlist import safe_cell
                    writer = csv.DictWriter(f, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows({key: safe_cell(value) for key, value in record.items()} for record in records)


def _posted_date(value):
    """Parse the source posting date without guessing when a provider gives no date."""
    if value is None or value == "": return None
    if isinstance(value, (int, float)):
        try: return datetime.fromtimestamp(value / 1000 if value > 10**11 else value, timezone.utc).date()
        except (OverflowError, OSError, ValueError): return None
    raw = str(value).strip()
    if raw.isdigit():
        try: return datetime.fromtimestamp(int(raw) / (1000 if len(raw) > 11 else 1), timezone.utc).date()
        except (OverflowError, OSError, ValueError): return None
    for candidate in (raw, raw[:10]):
        try: return datetime.fromisoformat(candidate.replace("Z", "+00:00")).date()
        except ValueError: pass
    for fmt in ("%d-%b-%Y", "%d %b %Y", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try: return datetime.strptime(raw[:20], fmt).date()
        except ValueError: pass
    return None
