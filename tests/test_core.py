import tempfile
import csv
import gzip
import io
import importlib.util
import json
import hashlib
import os
import runpy
import stat
import socket
import unittest
import urllib.error
from datetime import date, timedelta
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from opportunity_radar.controller import Radar
from opportunity_radar.cli import scan_summary
from opportunity_radar.countries import country_code, country_name
from opportunity_radar.geo import within_radius
from opportunity_radar.models import Company, Opportunity
from opportunity_radar.normalize import canonicalize_url, company_key, opportunity_key
from opportunity_radar.providers.jobs import CareerPageDetector, CareerDiscovery, GenericCareerProvider, GreenhouseProvider, AshbyProvider, SmartRecruitersProvider, PersonioProvider, RemotiveProvider, ArbeitnowProvider, LeverProvider
from opportunity_radar.storage import Store
from opportunity_radar.shortlist import shortlist_csv
from opportunity_radar.providers.freelance import FreelancerProvider, JsonFeedProvider, HackerNewsProvider, TedProvider, WorldBankProvider
from opportunity_radar.providers.companies import OverpassProvider
from opportunity_radar.geocoding import geocode_city
from opportunity_radar.safe_network import _PinnedHTTPSConnection, _validate, _open_with_retry, fetch_to_file
from opportunity_radar.web import handler_factory, RadarHTTPServer, IPv6ThreadingHTTPServer, current_provider_runs, mark_latest_batch_visibility
from opportunity_radar.digest import build_digest


class CoreTests(unittest.TestCase):
    def test_generic_career_reads_jobposting_structured_data(self):
        markup = b'''<script type="application/ld+json">{"@graph":[
          {"@type":"Organization","name":"Acme"},
          {"@type":"JobPosting","title":"Business Analyst","url":"/careers/analyst",
           "description":"<p>Map processes</p>","datePosted":"2026-12-09",
           "validThrough":"2026-12-20","employmentType":"CONTRACTOR",
           "hiringOrganization":{"name":"Acme"},"jobLocation":{"address":
           {"addressLocality":"Munich","addressCountry":"DE"}}}]}</script>'''
        with patch("opportunity_radar.providers.jobs.fetch_bytes", return_value=markup):
            found = GenericCareerProvider().search({"url": "https://acme.example/careers", "company": "Acme"})
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].canonical_url, "https://acme.example/careers/analyst")
        self.assertEqual((found[0].posted_at, found[0].deadline, found[0].country),
                         ("2026-12-09", "2026-12-20", "DE"))
        self.assertEqual(found[0].description, "Map processes")

    def test_generic_career_skips_ambiguous_or_insecure_links(self):
        markup = b'''<script type="application/ld+json">[
          {"@type":"JobPosting","title":"A"},
          {"@type":"JobPosting","title":"B","url":"http://other.example/job"}]</script>'''
        with patch("opportunity_radar.providers.jobs.fetch_bytes", return_value=markup):
            self.assertEqual(GenericCareerProvider().search({"url": "https://acme.example/careers"}), [])

    def test_job_scan_routes_checked_generic_career_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"), "jobs": {
                "providers": ["generic"], "career_site_checks": 1}})
            radar.store.upsert_company(Company("Acme", "test", website="https://acme.example",
                careers_url="https://acme.example/careers", ats="generic", category="it",
                metadata={"career_url_confirmed": True}))
            item = Opportunity("Business Analyst", "job", "generic", "https://acme.example/careers/analyst")
            with patch("opportunity_radar.controller.CareerDiscovery.discover", side_effect=lambda company, fetch: company), \
                 patch("opportunity_radar.controller.GenericCareerProvider.search", return_value=[item]) as search:
                result = radar.scan_jobs()
            self.assertEqual(result["counts"]["new"], 1)
            self.assertEqual(search.call_args.args[0]["url"], "https://acme.example/careers")
            run = next(run for run in radar.store.provider_runs() if run["source"] == "generic")
            self.assertEqual((run["status"], run["result_count"]), ("ok", 1))

    def test_generic_career_skips_unconfirmed_guessed_path(self):
        company = Company("Acme", "test", website="https://acme.example")
        with patch("opportunity_radar.providers.jobs.fetch_bytes", return_value=b"<html>No career links</html>"):
            CareerDiscovery().discover(company, fetch=True)
        self.assertEqual(company.careers_url, "https://acme.example/careers")
        self.assertNotIn("career_url_confirmed", company.metadata)
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"), "jobs": {
                "providers": ["generic"], "career_site_checks": 1}})
            radar.store.upsert_company(company)
            with patch("opportunity_radar.controller.CareerDiscovery.discover", side_effect=lambda item, fetch: item), \
                 patch("opportunity_radar.controller.GenericCareerProvider.search") as search:
                radar.scan_jobs()
            search.assert_not_called()

    def test_seniority_filter_checks_title_and_structured_field(self):
        radar = Radar({"database": ":memory:", "filters": {
            "include_keywords": ["business analyst"],
            "excluded_title_keywords": ["senior", "principal", "director"],
            "excluded_seniorities": ["senior", "principal", "director"]}})
        role = Opportunity("Business Analyst", "job", "test", "https://example.com/job",
                           description="Collaborate with senior leaders")
        self.assertIsNone(radar.screening_reason(role))
        role.title = "Senior Business Analyst"
        self.assertEqual(radar.screening_reason(role), "Excluded title")
        role.title = "Business Analyst"
        role.seniority = "principal"
        self.assertEqual(radar.screening_reason(role), "Excluded seniority")

    def test_hacker_news_public_signals_are_bounded_and_deduplicated(self):
        hit = {"objectID": "123", "title": "Looking for a freelance engineer",
               "story_text": "Short consulting project", "created_at": "2026-12-09T08:00:00Z"}
        with patch("opportunity_radar.providers.freelance.fetch_json", return_value={"hits": [hit]}) as fetch:
            found = HackerNewsProvider().search({"queries": ["freelance", "consultant"], "limit": 2})
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].canonical_url, "https://news.ycombinator.com/item?id=123")
        self.assertEqual(found[0].source_evidence_url, found[0].canonical_url)
        with self.assertRaisesRegex(ValueError, "short search phrases"):
            HackerNewsProvider().search({"queries": ["x"]})

    def test_hacker_news_excludes_freelancers_advertising_themselves(self):
        rows = {"hits": [
            {"objectID": "1", "title": "Ask HN: Freelancer? Seeking freelancer? (December 2026)"},
            {"objectID": "2", "title": "Freelancer available for React work"},
            {"objectID": "3", "title": "Looking for a freelance consultant"}]}
        with patch("opportunity_radar.providers.freelance.fetch_json", return_value=rows):
            found = HackerNewsProvider().search({"queries": ["looking for freelancer"]})
        self.assertEqual([item.canonical_url for item in found],
                         ["https://news.ycombinator.com/item?id=3"])
        comments = {"hits": [
            {"objectID": "4", "comment_text": "SEEKING WORK | Remote"},
            {"objectID": "5", "comment_text": "SEEKING FREELANCER | Python API project"}]}
        with patch("opportunity_radar.providers.freelance.fetch_json", return_value=comments):
            found = HackerNewsProvider().search({"queries": ["SEEKING FREELANCER"]})
        self.assertEqual([item.canonical_url for item in found],
                         ["https://news.ycombinator.com/item?id=5"])

    def test_hacker_news_live_results_are_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                           "freelance": {"providers": ["hacker_news"],
                                         "ingestion_files": {"hacker_news": str(Path(tmp) / "missing.json")}}})
            item = Opportunity("Looking for a consultant", "freelance", "hacker_news",
                               "https://news.ycombinator.com/item?id=123")
            with patch("opportunity_radar.controller.HackerNewsProvider.search", return_value=[item]) as fetch:
                radar.scan_freelance()
                radar.scan_freelance()
            self.assertEqual(fetch.call_count, 1)

    def test_hosted_hacker_news_requires_source_rights(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {"database": str(Path(tmp) / "db.sqlite"), "deployment_mode": "hosted",
                      "freelance": {"providers": ["hacker_news"]}}
            with self.assertRaisesRegex(ValueError, "hacker_news"):
                Radar(config)

    def test_hosted_career_fetch_requires_approved_domains(self):
        with tempfile.TemporaryDirectory() as tmp:
            extract = Path(tmp) / "source.pbf"
            extract.touch()
            config = {"database": str(Path(tmp) / "db.sqlite"), "deployment_mode": "hosted",
                "companies": {"providers": ["openstreetmap_extract"], "osm_extract_file": str(extract)},
                "jobs": {"providers": [], "career_site_checks": 0}}
            radar = Radar(config)
            with self.assertRaisesRegex(ValueError, "approved career_site_allowed_domains"):
                radar.scan_jobs()
            config["jobs"]["career_site_allowed_domains"] = ["acme.example"]
            self.assertEqual(radar.scan_jobs()["provider_errors"], [])
            with patch("opportunity_radar.providers.jobs.fetch_bytes", return_value=b"<html></html>") as fetch:
                CareerDiscovery({"acme.example"})._links("https://acme.example")
                self.assertEqual(fetch.call_args.kwargs["allowed_domains"], {"acme.example"})
                GenericCareerProvider().search({"url": "https://acme.example/careers",
                    "allowed_domains": {"acme.example"}})
                self.assertEqual(fetch.call_args.kwargs["allowed_domains"], {"acme.example"})

    def test_notification_ingestion_rejects_oversized_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "malt.json"
            path.write_bytes(b" " * 5_000_001)
            with self.assertRaisesRegex(ValueError, "too large"):
                JsonFeedProvider("malt", path).search({})

    def test_dashboard_closes_database_after_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"database": str(Path(tmp) / "db.sqlite")}), encoding="utf-8")
            handler = object.__new__(handler_factory(str(config)))
            with patch("opportunity_radar.web.BaseHTTPRequestHandler.handle",
                       side_effect=lambda: handler._radar()):
                handler.handle()
            with self.assertRaisesRegex(Exception, "closed database"):
                handler._radars[0].store.db.execute("SELECT 1")

    def test_dashboard_compresses_large_record_responses(self):
        handler = object.__new__(handler_factory("config/demo.json"))
        handler.headers = {"Accept-Encoding": "gzip, deflate"}
        headers = {}
        handler.send_response = lambda code: None
        handler.send_header = lambda key, value: headers.__setitem__(key, value)
        handler.end_headers = lambda: None
        handler.wfile = io.BytesIO()
        handler.send_json({"records": ["long description " * 2000]})
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertIn("long description", gzip.decompress(handler.wfile.getvalue()).decode())
        self.assertGreaterEqual(RadarHTTPServer.request_queue_size, 16)

    def test_sqlite_allows_a_reader_while_another_connection_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db.sqlite"
            reader = Store(path)
            writer = Store(path)
            self.assertEqual(reader.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            writer.db.execute("BEGIN IMMEDIATE")
            writer.db.execute("INSERT INTO companies(id,name,source,canonical_url,payload,first_seen,last_seen,status) "
                              "VALUES('one','One','test','','{}','now','now','active')")
            self.assertEqual(reader.db.execute("SELECT COUNT(*) FROM companies").fetchone()[0], 0)
            writer.db.commit()
            self.assertEqual(reader.db.execute("SELECT COUNT(*) FROM companies").fetchone()[0], 1)
            reader.db.close()
            writer.db.close()

    def test_career_checks_rotate_across_companies(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                "jobs": {"providers": [], "career_site_checks": 1}})
            radar.store.upsert_company(Company("A", "test", website="https://a.example", category="it"))
            radar.store.upsert_company(Company("B", "test", website="https://b.example", category="it"))
            with patch("opportunity_radar.controller.CareerDiscovery.discover", side_effect=lambda company, fetch: company) as discover:
                radar.scan_jobs()
                first = [call.args[0].name for call in discover.call_args_list if call.kwargs.get("fetch")]
                discover.reset_mock()
                radar.scan_jobs()
                second = [call.args[0].name for call in discover.call_args_list if call.kwargs.get("fetch")]
            self.assertEqual(len(first), 1)
            self.assertEqual(len(second), 1)
            self.assertNotEqual(first, second)
            self.assertEqual(len(radar.store.career_check_times()), 2)

    def test_career_discovery_prefers_ats_and_checks_linked_career_page(self):
        company = Company("Acme", "test", website="https://acme.example")
        pages = [b'<a href="/careers">Careers</a><a href="https://boards.greenhouse.io/acme">Open roles</a>']
        with patch("opportunity_radar.providers.jobs.fetch_bytes", side_effect=pages) as fetch:
            CareerDiscovery().discover(company, fetch=True)
        self.assertEqual((company.ats, company.careers_url),
            ("greenhouse", "https://boards.greenhouse.io/acme"))
        self.assertEqual(fetch.call_count, 1)
        company = Company("Acme", "test", website="https://acme.example")
        pages = [b'<a href="/careers">Careers</a>',
                 b'<a href="https://jobs.eu.lever.co/acme">See open roles</a>']
        with patch("opportunity_radar.providers.jobs.fetch_bytes", side_effect=pages) as fetch:
            CareerDiscovery().discover(company, fetch=True)
        self.assertEqual((company.ats, company.careers_url),
            ("lever", "https://jobs.eu.lever.co/acme"))
        self.assertEqual(fetch.call_count, 2)

    def test_hosted_public_feeds_require_documented_agreements(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = {"database": str(Path(tmp) / "db.sqlite"), "deployment_mode": "hosted",
                "companies": {"providers": ["licensed_csv"], "csv_file": str(Path(tmp) / "companies.csv"),
                    "csv_license": "licensed", "csv_attribution": "owner"},
                "jobs": {"providers": ["remotive", "arbeitnow"]},
                "freelance": {"providers": ["world_bank"]}}
            with self.assertRaisesRegex(ValueError, "arbeitnow, remotive, world_bank"):
                Radar(base)
            base["source_agreements"] = {name: {"approved_use": "hosted", "reference": "contract-1"}
                for name in ("arbeitnow", "remotive", "world_bank")}
            Path(base["companies"]["csv_file"]).write_text("name,latitude,longitude\nAcme,48.1,11.5\n")
            Radar(base)

    def test_hosted_optional_and_imported_sources_require_rights(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "companies.csv"
            path.write_text("name,latitude,longitude\nAcme,48.1,11.5\n", encoding="utf-8")
            base = {"database": str(Path(tmp) / "db.sqlite"), "deployment_mode": "hosted",
                "companies": {"providers": ["licensed_csv"], "csv_file": str(path),
                    "csv_license": "licensed", "csv_attribution": "owner"},
                "jobs": {"providers": ["jobspy", "freehire"]},
                "freelance": {"providers": ["malt", "freelancer", "ted", "ungm"]}}
            with self.assertRaisesRegex(ValueError, "freehire, freelancer, jobspy, malt, ted, ungm"):
                Radar(base)
            base["source_agreements"] = {name: {"approved_use": "hosted", "reference": "license-review-1"}
                for name in ("freelancer", "freehire", "jobspy", "malt", "ted", "ungm")}
            Radar(base)
            with self.assertRaisesRegex(ValueError, "deployment_mode"):
                Radar({**base, "deployment_mode": "public"})

    def test_exclusion_checks_structured_rate_and_work_type(self):
        radar = Radar.__new__(Radar)
        radar.config = {"filters": {"exclude_keywords": ["", "unpaid", "internship"]}}
        item = Opportunity("Business Analyst", "freelance", "test", "https://example.org/lead")
        self.assertIsNone(radar.screening_reason(item))
        item.rate = "Unpaid"
        self.assertEqual(radar.screening_reason(item), "Excluded keyword")
        item.rate = ""
        item.work_type = "Internship"
        self.assertEqual(radar.screening_reason(item), "Excluded keyword")

    def test_optional_structured_filters_keep_unknown_facts_for_review(self):
        radar = Radar.__new__(Radar)
        radar.config = {"filters": {"allowed_countries": ["Germany"],
            "allowed_work_types": ["freelance", "contract"], "allowed_languages": ["English"],
            "excluded_seniorities": ["senior"]}}
        item = Opportunity("Analyst", "job", "test", "https://example.org/job")
        self.assertIsNone(radar.screening_reason(item))
        item.country = "France"
        self.assertEqual(radar.screening_reason(item), "Outside target countries")
        item.country = "DE"
        item.work_type = "Full-time"
        self.assertEqual(radar.screening_reason(item), "Outside target work types")
        item.work_type = "Freelance contract"
        item.language = "German"
        self.assertEqual(radar.screening_reason(item), "Outside target languages")
        item.language = "English and German"
        item.seniority = "Senior Analyst"
        self.assertEqual(radar.screening_reason(item), "Excluded seniority")
        item.seniority = "Associate"
        self.assertIsNone(radar.screening_reason(item))

    def test_expired_deadline_is_hard_filtered_before_score(self):
        radar = Radar.__new__(Radar)
        radar.config = {"filters": {"max_age_days": 7, "include_keywords": ["analyst"]}}
        item = Opportunity("Business Analyst", "tender", "test", "https://example.org/tender",
            posted_at=date.today().isoformat(), deadline=(date.today() - timedelta(days=1)).isoformat())
        self.assertEqual(radar.screening_reason(item), "Application deadline passed")
        item.deadline = date.today().isoformat()
        self.assertIsNone(radar.screening_reason(item))
        item.deadline = "unavailable"
        self.assertIsNone(radar.screening_reason(item))

    def test_latest_successful_batch_marks_unseen_leads_without_declaring_closed(self):
        records = [{"opportunity_type": "job", "source": "feed", "last_seen": "2026-12-01T10:00:00+00:00"},
            {"opportunity_type": "job", "source": "feed", "last_seen": "2026-12-02T10:00:00+00:00"},
            {"opportunity_type": "tender", "source": "other", "last_seen": "2026-12-01T10:00:00+00:00"}]
        runs = [{"channel": "jobs", "source": "feed", "last_success": "2026-12-02T10:00:00+00:00",
            "status": "error"}]
        mark_latest_batch_visibility(records, runs)
        self.assertEqual([x["seen_in_latest_scan"] for x in records], [False, True, None])

    def test_lever_normalizes_timestamp_country_and_work_type(self):
        payload = [{"id": "123", "text": "Business Analyst", "hostedUrl": "https://jobs.lever.co/acme/123",
            "descriptionPlain": "Transformation", "createdAt": 1733011200000,
            "country": "DE", "categories": {"location": "Munich", "commitment": "Full-time"},
            "workplaceType": "hybrid"}]
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value=payload) as fetch:
            item = LeverProvider().search({"site": "acme", "company": "Acme"})[0]
            self.assertEqual(fetch.call_args.args[0], "https://api.lever.co/v0/postings/acme?mode=json")
        self.assertEqual(item.posted_at, "2024-12-01T00:00:00+00:00")
        self.assertEqual((item.country, item.work_type, item.location), ("DE", "Full-time", "Munich"))
        self.assertEqual(item.metadata["workplace_type"], "hybrid")
        with self.assertRaisesRegex(ValueError, "Invalid Lever site"):
            LeverProvider().search({"site": "../other"})
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value=[] ) as fetch:
            LeverProvider().search({"site": "acme", "region": "eu"})
            self.assertEqual(fetch.call_args.args[0], "https://api.eu.lever.co/v0/postings/acme?mode=json")
        with self.assertRaisesRegex(ValueError, "Invalid Lever region"):
            LeverProvider().search({"site": "acme", "region": "other"})

    def test_job_controller_routes_eu_lever_career_board(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                "jobs": {"providers": [], "career_site_checks": 0}})
            radar.store.upsert_company(Company("Acme", "test",
                careers_url="https://jobs.eu.lever.co/acme"))
            with patch("opportunity_radar.controller.LeverProvider.search", return_value=[]) as search:
                radar.scan_jobs()
            self.assertEqual(search.call_args.args[0]["region"], "eu")

    def test_scan_summary_keeps_counts_and_errors_without_record_arrays(self):
        result = {"companies": {"count": 2, "companies": [{"name": "A"}], "provider_errors": []},
            "jobs": {"counts": {"new": 1}, "items": [{"title": "B"}], "provider_errors": ["bad feed"]}}
        self.assertEqual(scan_summary(result), {"companies": {"count": 2, "provider_errors": []},
            "jobs": {"counts": {"new": 1}, "provider_errors": ["bad feed"]}})

    def test_dashboard_health_excludes_retired_company_sources(self):
        runs = [{"channel": "companies", "source": "openstreetmap_overpass:overpass-api.de"},
            {"channel": "companies", "source": "openstreetmap_extract"},
            {"channel": "jobs", "source": "arbeitnow"}]
        shown = current_provider_runs({"companies": {"providers": ["openstreetmap_extract"],
            "china_providers": ["amap", "baidu", "openstreetmap_extract"]}}, runs)
        self.assertEqual([run["source"] for run in shown], ["openstreetmap_extract", "arbeitnow"])

    def test_freelancer_official_api_mapping_and_token_boundary(self):
        provider = FreelancerProvider()
        payload = {"status": "success", "result": {"projects": [{"title": "Data pipeline",
            "seo_url": "data-pipeline-123", "preview_description": "Build ETL", "submitdate": 1733011200}]}}
        with patch.dict(os.environ, {"FREELANCER_API_TOKEN": "test-secret"}), \
             patch("opportunity_radar.providers.freelance.fetch_json", return_value=payload) as fetch:
            rows = provider.search({"params": {"query": "python", "limit": 10}})
            request = fetch.call_args.args[0]
            self.assertEqual(request.get_header("Freelancer-oauth-v1"), "test-secret")
            self.assertTrue(request.full_url.startswith(provider.endpoint + "?"))
            self.assertEqual(fetch.call_args.kwargs["allowed_domains"], {"www.freelancer.com"})
            self.assertEqual(rows[0].canonical_url, "https://www.freelancer.com/projects/data-pipeline-123")
            self.assertEqual(rows[0].posted_at, "2024-12-01")
            with self.assertRaisesRegex(ValueError, "official active-project"):
                provider.search({"endpoint": "https://attacker.freelancer.com/api/projects/0.1/projects/active/"})
            self.assertEqual(fetch.call_count, 1)
        with patch.dict(os.environ, {"FREELANCER_API_TOKEN": "test-secret"}), \
             patch("opportunity_radar.providers.freelance.fetch_json", return_value={"projects": []}):
            with self.assertRaisesRegex(ValueError, "malformed"):
                provider.search({})

    def test_project_alert_import_extracts_only_listing_links(self):
        from opportunity_radar.providers.freelance import parse_project_alert
        alert = """Hallo,
Business Analyst Test
Erstellt: 10.12.2026 um 15:56 Uhr
Von: Example GmbH
Ort: Berlin
Remote: 80 %
https://www.freelancermap.de/nproj/123.html?agent=123&token=test
-----------------------------
https://www.freelancermap.de/projektagent-konfigurieren.html?id=123
--------------------  --------------------
Requirements Analyst
ab Januar 2027
D-Hannover
https://www.freelance.de/projekte/projekt-456-Requirements-Analyst?utm_source=email
-------------------------------------------
https://www.freelance.de/search/ajax.php?action=deactivate
"""
        rows = parse_project_alert(alert)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["posted_at"], "2026-12-10")
        self.assertEqual(rows[0]["url"], "https://www.freelancermap.de/nproj/123.html")
        self.assertEqual(rows[1]["posted_at"], "")
        self.assertEqual(rows[1]["url"], "https://www.freelance.de/projekte/projekt-456-Requirements-Analyst")

    def test_manual_lead_retains_unknown_facts_and_existing_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"), "filters": {"max_age_days": 7}})
            data = {"title": "Data project", "opportunity_type": "freelance", "url": "https://example.org/projects/1"}
            result = radar.add_manual_lead(data)
            self.assertEqual(result["filter_reasons"], {"Posting date unavailable": 1})
            row = radar.store.records()[0]
            self.assertEqual(row["review_state"], "saved")
            self.assertEqual(row["verification_state"], "unverified")
            self.assertEqual(row["posted_at"], "")
            radar.store.set_review_state(result["id"], "submitted")
            self.assertTrue(radar.add_manual_lead({**data, "title": "Other title"})["already_exists"])
            self.assertEqual(radar.store.records()[0]["review_state"], "submitted")
            self.assertEqual(radar.store.records()[0]["title"], "Data project")
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                radar.add_manual_lead({**data, "url": "javascript:alert(1)"})

    def test_local_verification_api_requires_session_and_updates_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            database = Path(tmp) / "db.sqlite"
            config_path.write_text(json.dumps({"database": str(database)}), encoding="utf-8")
            Store(database).upsert_opportunity(Opportunity("Analyst", "job", "test",
                "https://example.com/job", source_evidence_url="https://example.com/job"))
            handler = object.__new__(handler_factory(str(config_path), 8765))
            handler.client_address = ("127.0.0.1", 12345)
            handler.path = "/api/session"
            handler.headers = {"Host": "127.0.0.1:8765"}
            replies = []
            handler.send_json = lambda payload, code=200: replies.append((code, payload))
            handler.do_GET()
            token = replies[-1][1]["token"]
            payload = json.dumps({"id": "https://example.com/job", "work_eligibility": "eligible_from_germany",
                "application_cost": "free", "posting_open": True}).encode()
            handler.path = "/api/verify"
            handler.headers = {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765",
                "Content-Type": "application/json", "Content-Length": str(len(payload))}
            handler.rfile = io.BytesIO(payload)
            handler.do_POST()
            self.assertEqual(replies[-1][0], 403)
            handler.headers["X-Radar-Token"] = token
            handler.rfile = io.BytesIO(payload)
            handler.do_POST()
            self.assertEqual(replies[-1][0], 200)
            handler.path = "/api/records"
            handler.do_GET()
            row = replies[-1][1]["opportunities"][0]
            self.assertEqual(row["verification_state"], "verified")
            self.assertEqual(row["screening_state"], "eligible")

    def test_source_verification_persists_and_expires_on_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                "filters": {"free_application_only": True, "require_germany_eligibility": True},
                "scoring": {"mode": "keyword", "keywords": ["analyst"]}})
            lead = Opportunity("Business Analyst", "job", "test", "https://example.com/job",
                description="Original description", source_evidence_url="https://example.com/job")
            self.assertEqual(radar._save([lead], "jobs", {})["counts"]["new"], 1)
            identifier = "https://example.com/job"
            radar.store.set_review_state(identifier, "saved")
            radar.store.set_verification(identifier, "eligible_from_germany", "free", True)
            self.assertEqual(radar.store.records()[0]["verification_state"], "verified")
            self.assertEqual(radar._save([lead], "jobs", {})["counts"]["unchanged"], 1)
            self.assertEqual(radar.store.records()[0]["review_state"], "saved")
            expired = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
            radar.store.db.execute("UPDATE opportunity_verifications SET verified_at=? WHERE opportunity_id=?",
                (expired, identifier))
            radar.store.db.commit()
            self.assertEqual(radar.store.records()[0]["verification_state"], "unverified")
            self.assertTrue(radar.store.records()[0]["verification_stale"])
            self.assertEqual(radar.store.records()[0]["verification_stale_reason"], "check_expired")
            self.assertIsNone(radar.store.verification_for(lead))
            radar.store.set_verification(identifier, "ineligible_from_germany", "free", True)
            radar.store.db.execute("UPDATE opportunity_verifications SET verified_at=? WHERE opportunity_id=?",
                (expired, identifier))
            radar.store.db.commit()
            radar._score = lambda _item: self.fail("Rejected lead reached scoring")
            blocked = radar._save([lead], "jobs", {})
            self.assertEqual(blocked["filter_reasons"], {"Not eligible from Germany": 1})
            lead.description = "Source changed the description"
            radar._score = lambda _item: 0
            radar._save([lead], "jobs", {})
            saved = radar.store.records()[0]
            self.assertEqual(saved["verification_state"], "unverified")
            self.assertTrue(saved["verification_stale"])
            self.assertEqual(saved["verification_stale_reason"], "source_changed")
            self.assertEqual(saved["review_state"], "saved")
            radar.store.set_verification(identifier, clear=True)
            self.assertFalse(radar.store.records()[0]["verification_stale"])
            without_source = Opportunity("No source", "job", "test", "")
            radar.store.upsert_opportunity(without_source)
            with self.assertRaisesRegex(ValueError, "HTTPS source link"):
                radar.store.set_verification(opportunity_key(without_source),
                    "eligible_from_germany", "free", True)

    def test_munich_offline_route_has_no_public_overpass(self):
        root = Path(__file__).resolve().parents[1]
        config = json.loads((root / "config/munich-offline.json").read_text(encoding="utf-8"))
        default = json.loads((root / "config/munich.json").read_text(encoding="utf-8"))
        self.assertEqual(default["companies"]["providers"], ["openstreetmap_extract"])
        self.assertEqual(default["companies"]["osm_extract_file"], config["companies"]["osm_extract_file"])
        self.assertNotIn("openstreetmap_overpass", default["companies"]["china_providers"])
        radar = Radar.__new__(Radar)
        radar.config = config
        self.assertEqual([source.name for source in radar._company_providers("DE")],
            ["openstreetmap_extract"])
        self.assertEqual([source.name for source in radar._company_providers("CN")],
            ["amap", "baidu"])

    def test_streamed_download_enforces_size_before_writing(self):
        class Response(io.BytesIO):
            headers = {"Content-Length": "5", "Last-Modified": "Thu, 03 Dec 2026 12:00:00 GMT"}
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "download.bin"
            with patch("opportunity_radar.safe_network._validate", return_value="93.184.216.34"), \
                 patch("opportunity_radar.safe_network.urllib.request.build_opener") as opener:
                opener.return_value.open.return_value = Response(b"hello")
                with self.assertRaisesRegex(ValueError, "too large"):
                    fetch_to_file("https://example.com/data", target, max_bytes=4)
                self.assertFalse(target.exists())
                opener.return_value.open.return_value = Response(b"hello")
                self.assertEqual(fetch_to_file("https://example.com/data", target, max_bytes=5),
                    "Thu, 03 Dec 2026 12:00:00 GMT")
                self.assertEqual(target.read_bytes(), b"hello")

    def test_osm_refresh_keeps_valid_previous_file_on_checksum_failure(self):
        path = Path(__file__).resolve().parents[1] / "scripts/update_osm_extract.py"
        spec = importlib.util.spec_from_file_location("update_osm_extract", path)
        updater = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(updater)
        valid = b"valid regional extract"
        checksum = hashlib.md5(valid, usedforsecurity=False).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "region.osm.pbf"
            target.write_bytes(b"old extract")
            def download(_url, destination, **_kwargs):
                Path(destination).write_bytes(valid)
                return "Thu, 03 Dec 2026 12:00:00 GMT"
            with patch.object(updater, "fetch_bytes", return_value=f"{checksum}  oberbayern-latest.osm.pbf\n".encode()), \
                 patch.object(updater, "fetch_to_file", side_effect=download) as fetch:
                self.assertEqual(updater.update(target), "updated")
                self.assertEqual(updater.update(target), "unchanged")
                self.assertEqual(fetch.call_count, 1)
            self.assertEqual(target.read_bytes(), valid)
            with patch.object(updater, "fetch_bytes", return_value=b"0" * 32 + b"  oberbayern-latest.osm.pbf\n"), \
                 patch.object(updater, "fetch_to_file", side_effect=download):
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    updater.update(target)
            self.assertEqual(target.read_bytes(), valid)
            self.assertFalse(target.with_name(target.name + ".part").exists())

    def test_osm_refresh_accepts_only_dated_geofabrik_redirect(self):
        path = Path(__file__).resolve().parents[1] / "scripts/update_osm_extract.py"
        spec = importlib.util.spec_from_file_location("update_osm_extract", path)
        updater = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(updater)
        valid = b"regional extract"
        checksum = hashlib.md5(valid, usedforsecurity=False).hexdigest()
        def redirected(location):
            return urllib.error.HTTPError(updater.EXTRACT_URL, 307, "redirect",
                {"Location": location}, None)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "region.osm.pbf"
            def download(url, destination, **_kwargs):
                if url == updater.EXTRACT_URL:
                    raise redirected(updater.EXTRACT_URL.rsplit("/", 1)[0] + "/oberbayern-261208.osm.pbf")
                Path(destination).write_bytes(valid)
                return ""
            with patch.object(updater, "fetch_bytes", return_value=f"{checksum}  oberbayern-latest.osm.pbf\n".encode()), \
                 patch.object(updater, "fetch_to_file", side_effect=download) as fetch:
                self.assertEqual(updater.update(target), "updated")
                self.assertEqual(fetch.call_count, 2)
            self.assertEqual(target.read_bytes(), valid)
            target.unlink()
            with patch.object(updater, "fetch_bytes", return_value=f"{checksum}  oberbayern-latest.osm.pbf\n".encode()), \
                 patch.object(updater, "fetch_to_file", side_effect=redirected(
                     "https://evil.example/oberbayern-261208.osm.pbf")) as fetch:
                with self.assertRaises(urllib.error.HTTPError):
                    updater.update(target)
                self.assertEqual(fetch.call_count, 1)

    def test_synthetic_demo_scans_without_network_and_detects_repeat(self):
        root = Path(__file__).resolve().parents[1]
        config = json.loads((root / "config/demo.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            config["database"] = str(Path(tmp) / "demo.sqlite3")
            config["companies"]["csv_file"] = str(root / "samples/companies.csv")
            config["companies"]["exports"] = []
            config["freelance"]["ingestion_files"]["sample_import"] = str(root / "samples/opportunities.json")
            config["freelance"]["exports"] = []
            radar = Radar(config)
            first = radar.scan_all("Munich", 50)
            self.assertEqual(first["companies"]["count"], 2)
            self.assertEqual(first["freelance"]["counts"]["new"], 1)
            self.assertEqual(first["freelance"]["counts"]["filtered"], 1)
            self.assertEqual(first["jobs"]["provider_errors"], [])
            second = radar.scan_all("Munich", 50)
            self.assertEqual(second["freelance"]["counts"]["unchanged"], 1)
            self.assertEqual(second["freelance"]["counts"]["new"], 0)
            self.assertEqual(second["freelance"]["items"], [])

    def test_local_dashboard_rejects_untrusted_hosts_and_clients(self):
        handler = object.__new__(handler_factory("config/munich.json"))
        handler.headers = {"Host": "127.0.0.1:8765"}
        handler.client_address = ("127.0.0.1", 12345)
        self.assertTrue(handler._local_request())
        handler.headers = {"Host": "attacker.example:8765"}
        self.assertFalse(handler._local_request())
        handler.headers = {"Host": "localhost:8765"}
        handler.client_address = ("8.8.8.8", 12345)
        self.assertFalse(handler._local_request())
        self.assertEqual(IPv6ThreadingHTTPServer.address_family, socket.AF_INET6)

    def test_private_backup_and_explicit_clear_cover_all_local_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "radar.sqlite3")
            store.upsert_company(Company("Acme", "test", website="https://acme.example"))
            store.record_career_check(Company("Acme", "test", website="https://acme.example"))
            lead = Opportunity("Business Analyst", "job", "test", "https://acme.example/job")
            store.upsert_opportunity(lead)
            store.set_review_state("https://acme.example/job", "saved")
            store.set_verification("https://acme.example/job", "eligible_from_germany", "free", True)
            store.record_provider_run("jobs", "test", "ok", 1)
            store.put_feed_cache("test", [lead.to_dict()])
            store.put_geocode("Munich", "DE", "test", 48.13, 11.57, "Munich")
            store.save_search("Munich jobs", {"command": "jobs", "location": "Munich",
                "country": "DE", "radius_km": 50})
            backup = Path(tmp) / "private-backup.sqlite3"
            store.backup(backup)
            self.assertEqual(stat.S_IMODE(os.stat(backup).st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                store.backup(backup)
            tables = ("companies", "opportunities", "opportunity_reviews", "opportunity_verifications", "provider_runs",
                      "feed_cache", "geocode_cache", "saved_searches", "career_site_checks")
            store.clear_all()
            self.assertTrue(all(store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0 for table in tables))
            saved = Store(backup)
            self.assertTrue(all(saved.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1 for table in tables))

    def test_malformed_tender_feed_is_reported_without_stopping_world_bank(self):
        with patch("opportunity_radar.providers.freelance.fetch_json", return_value={"notices": ["bad"]}):
            with self.assertRaisesRegex(ValueError, "array of objects"):
                TedProvider().search({"query": "software"})
        with patch("opportunity_radar.providers.freelance.fetch_json", return_value={"procnotices": {"1": "bad"}}):
            with self.assertRaisesRegex(ValueError, "array of objects"):
                WorldBankProvider().search({})
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                "freelance": {"providers": ["ted", "world_bank"],
                              "tender_feeds": {"ted": {"query": "software"}}}})
            valid = Opportunity("Business analysis project", "tender", "world_bank",
                                "https://projects.worldbank.org/en/projects-operations/procurement-detail/1",
                                posted_at=date.today().isoformat())
            with patch.object(TedProvider, "search", side_effect=ValueError("Malformed feed")), \
                 patch.object(WorldBankProvider, "search", return_value=[valid]):
                result = radar.scan_freelance()
            self.assertEqual(result["counts"]["new"], 1)
            self.assertTrue(any(error.startswith("ted:") for error in result["provider_errors"]))

    def test_overpass_rejects_malformed_elements(self):
        with patch("opportunity_radar.providers.companies.fetch_json", return_value={"elements": ["bad"]}):
            with self.assertRaisesRegex(ValueError, "invalid elements"):
                OverpassProvider().search({"latitude": 48.13, "longitude": 11.57, "radius_km": 5})

    def test_arbeitnow_pagination_is_bounded_and_keeps_official_endpoint(self):
        row = {"title": "Business Analyst", "url": "https://www.arbeitnow.com/jobs/acme/1"}
        pages = [{"data": [row], "links": {"next": "https://other.example/redirect"}},
                 {"data": [{**row, "url": "https://www.arbeitnow.com/jobs/acme/2"}], "links": {"next": None}}]
        with patch("opportunity_radar.providers.jobs.fetch_json", side_effect=pages) as fetch:
            self.assertEqual(len(ArbeitnowProvider().search({"pages": 3})), 2)
            self.assertEqual([call.args[0].full_url for call in fetch.call_args_list], [
                "https://www.arbeitnow.com/api/job-board-api?page=1", "https://www.arbeitnow.com/api/job-board-api?page=2"])

    def test_arbeitnow_source_preserves_link_and_does_not_infer_eligibility(self):
        feed = {"data": [{"title": "Business Analyst", "url": "https://www.arbeitnow.com/jobs/acme/ba",
                 "company_name": "Acme", "description": "<p>Requirements</p>", "created_at": 1795219200,
                 "remote": True, "job_types": ["full_time"]},
                {"title": "UK analyst", "url": "https://www.arbeitnow.co.uk/jobs/uk-analyst"},
                {"title": "Bad", "url": "https://other.example/jobs/1"}]}
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value=feed):
            rows = ArbeitnowProvider().search({})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].source_evidence_url, rows[0].canonical_url)
        self.assertEqual(rows[0].remote_eligibility, "unverified")
        self.assertEqual(rows[0].description, "Requirements")
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value={"data": ["malformed"]}):
            with self.assertRaisesRegex(ValueError, "invalid records array"):
                ArbeitnowProvider().search({})

    def test_bad_job_source_does_not_stop_other_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                           "jobs": {"providers": ["arbeitnow", "remotive"], "career_site_checks": 0}})
            valid = Opportunity("Business Analyst", "job", "remotive", "https://remotive.com/job/1",
                                posted_at=date.today().isoformat())
            with patch.object(ArbeitnowProvider, "search", side_effect=ValueError("Bad source")), \
                 patch.object(RemotiveProvider, "search", return_value=[valid]):
                result = radar.scan_jobs()
            self.assertEqual(result["counts"]["new"], 1)
            self.assertTrue(any(error.startswith("arbeitnow:") for error in result["provider_errors"]))
            self.assertEqual(next(row for row in radar.store.provider_runs() if row["source"] == "arbeitnow")["status"], "error")

    def test_digest_respects_review_and_screening_and_escapes_source_text(self):
        now = datetime(2026, 11, 21, tzinfo=timezone.utc)
        base = {"title": "Useful <role>", "source": "feed", "canonical_url": "https://example.org/job/1",
                "first_seen": "2026-11-20T00:00:00+00:00", "review_state": "saved"}
        rows = [base, dict(base, title="Dismissed", review_state="dismissed"),
                dict(base, title="Submitted lead", review_state="submitted"),
                dict(base, title="Blocked lead", review_state="blocked"),
                dict(base, title="Filtered", reject=True),
                dict(base, title="Old", first_seen="2026-10-01T00:00:00+00:00", review_state="new")]
        result = build_digest(rows, [{"channel": "jobs", "source": "feed", "status": "error", "error": "Timeout"}],
                              lambda item: "excluded" if item.get("reject") else None, now=now)
        self.assertIn("New screening-pass leads in the last 7 days: 1", result)
        self.assertIn("**Useful &lt;role&gt;**", result)
        self.assertNotIn("Dismissed", result)
        self.assertNotIn("Submitted lead", result)
        self.assertNotIn("Blocked lead", result)
        self.assertNotIn("Filtered", result)
        self.assertIn("Sources needing attention: 1", result)

    def test_saved_search_persists_validated_settings_and_can_be_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "db.sqlite")
            store = Store(path)
            identifier = store.save_search("Berlin jobs", {"command": "jobs", "location": "Berlin",
                "country": "Germany", "radius_km": 35, "latitude": 52.52, "longitude": 13.405})
            saved = Store(path).saved_searches()
            self.assertEqual(saved[0]["id"], identifier)
            self.assertEqual(saved[0]["settings"]["country"], "DE")
            store.save_search("berlin jobs", {"command": "all", "location": "Berlin",
                "country": "DE", "radius_km": 20})
            self.assertEqual(len(store.saved_searches()), 1)
            with self.assertRaises(ValueError):
                store.save_search("Bad", {"command": "all", "location": "Berlin", "country": "DE",
                                          "radius_km": float("nan")})
            store.delete_search(identifier)
            self.assertEqual(store.saved_searches(), [])

    def test_freehire_is_local_json_import_and_never_runs_configured_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "freehire.json"
            path.write_text('{"jobs":[{"title":"Analyst","url":"https://example.org/job/1"}]}', encoding="utf-8")
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                           "jobs": {"providers": ["freehire"], "freehire_file": str(path),
                                    "freehire_command": ["sh", "-c", "exit 1"], "career_site_checks": 0}})
            self.assertEqual(radar.scan_jobs()["counts"]["new"], 1)
            path.write_text('{"jobs":["invalid"]}', encoding="utf-8")
            self.assertTrue(radar.scan_jobs()["provider_errors"])

    def test_release_manifest_excludes_private_config_and_data(self):
        release = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "build_release.py"))
        release_files = release["release_files"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in release["FILES"]:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("sample", encoding="utf-8")
            (root / "config" / "private.json").write_text("secret", encoding="utf-8")
            (root / "data").mkdir()
            (root / "data" / "records.sqlite3").write_text("private", encoding="utf-8")
            (root / "samples" / ".env").write_text("token=private", encoding="utf-8")
            (root / "src" / "opportunity_radar" / "local.json").write_text("private", encoding="utf-8")
            with patch.dict(release_files.__globals__, {"ROOT": root}):
                names = {str(path.relative_to(root)) for path in release_files()}
            self.assertIn("config/munich.json", names)
            self.assertNotIn("config/private.json", names)
            self.assertNotIn("data/records.sqlite3", names)
            self.assertNotIn("samples/.env", names)
            self.assertNotIn("src/opportunity_radar/local.json", names)
            (root / "samples" / "companies.csv").unlink()
            (root / "samples" / "companies.csv").symlink_to(root / "data" / "records.sqlite3")
            with patch.dict(release_files.__globals__, {"ROOT": root}):
                with self.assertRaisesRegex(ValueError, "symlink"):
                    list(release_files())

    def test_release_hash_is_independent_of_checkout_name(self):
        release = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "build_release.py"))
        build = release["build"]
        with tempfile.TemporaryDirectory() as tmp:
            hashes = []
            for name in ("original", "renamed-checkout"):
                root = Path(tmp) / name
                for filename in release["FILES"]:
                    path = root / filename
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("same source", encoding="utf-8")
                with patch.dict(build.__globals__, {"ROOT": root}):
                    hashes.append(build(Path(tmp) / (name + ".zip")))
            self.assertEqual(hashes[0], hashes[1])

    def test_release_manifest_detects_tracked_omissions(self):
        release = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "build_release.py"))
        verify = release["verify_tracked_files"]
        with patch.dict(verify.__globals__, {"FILES": {"README.md"}}), \
             patch("subprocess.run") as run:
            run.return_value.stdout = b"README.md\0src/new_provider.py\0"
            with self.assertRaisesRegex(ValueError, "src/new_provider.py"):
                verify()

    def test_job_scan_reuses_cached_remotive_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                           "jobs": {"providers": ["remotive"], "career_site_checks": 0}})
            item = Opportunity("Analyst", "job", "remotive", "https://remotive.com/remote-jobs/analyst",
                               posted_at="2026-11-20")
            with patch("opportunity_radar.controller.RemotiveProvider.search", return_value=[item]) as fetch:
                first = radar.scan_jobs()
                second = radar.scan_jobs()
                self.assertEqual(fetch.call_count, 1)
            self.assertEqual(first["counts"]["new"], 1)
            self.assertEqual(second["counts"]["unchanged"], 1)

    def test_remotive_attribution_url_description_and_cache(self):
        payload = {"jobs": [{"title": "Analyst", "url": "https://remotive.com/remote-jobs/analyst",
                             "company_name": "Acme", "publication_date": "2026-11-18T09:00:00",
                             "description": "<p>Data work</p><script>bad()</script>"},
                            {"title": "Wrong link", "url": "https://example.org/job"}]}
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value=payload):
            rows = RemotiveProvider().search({})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].description, "Data work")
        self.assertEqual(rows[0].source_evidence_url, "https://remotive.com/remote-jobs/analyst")
        self.assertEqual(rows[0].remote_eligibility, "unverified")
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db.sqlite"))
            self.assertIsNone(store.get_feed_cache("remotive"))
            store.put_feed_cache("remotive", [row.to_dict() for row in rows])
            self.assertEqual(store.get_feed_cache("remotive")[0]["title"], "Analyst")

    def test_company_feed_applies_current_source_and_category_rules(self):
        radar = Radar.__new__(Radar)
        radar.config = {"companies": {"providers": ["openstreetmap_overpass"],
                                       "exclude_categories": ["government"]}}
        self.assertEqual(radar.company_screening_reason({"source": "google_maps_scraper", "country": "DE"}),
                         "Source is not enabled in the current configuration")
        self.assertEqual(radar.company_screening_reason({"source": "openstreetmap_overpass",
                                                         "country": "DE", "category": "government"}),
                         "Excluded company category")
        self.assertIsNone(radar.company_screening_reason({"source": "openstreetmap_overpass",
                                                           "country": "DE", "category": "it"}))

    def test_personio_xml_maps_public_position_and_rejects_doctype(self):
        xml = b"""<jobs><position><id>4103</id><name>Analyst</name><office>Munich</office>
        <employmentType>permanent</employmentType><createdAt>2026-11-18T12:00:00+0200</createdAt>
        <jobDescriptions><jobDescription><value>Process improvement</value></jobDescription></jobDescriptions>
        </position></jobs>"""
        with patch("opportunity_radar.providers.jobs.fetch_bytes", return_value=xml):
            rows = PersonioProvider().search({"tenant": "acme", "company": "Acme"})
        self.assertEqual(rows[0].canonical_url, "https://acme.jobs.personio.de/job/4103")
        self.assertEqual(rows[0].posted_at, "2026-11-18T12:00:00+0200")
        self.assertEqual(rows[0].description, "Process improvement")
        with patch("opportunity_radar.providers.jobs.fetch_bytes", return_value=b'<!DOCTYPE jobs><jobs/>'):
            with self.assertRaisesRegex(ValueError, "declarations"):
                PersonioProvider().search({"tenant": "acme"})

    def test_ashby_only_includes_listed_public_jobs(self):
        payload = {"jobs": [
            {"title": "Visible", "isListed": True, "jobUrl": "https://jobs.ashbyhq.com/acme/1",
             "publishedAt": "2026-11-18T00:00:00Z", "location": "Berlin"},
            {"title": "Unlisted", "isListed": False, "jobUrl": "https://jobs.ashbyhq.com/acme/2"}]}
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value=payload):
            jobs = AshbyProvider().search({"board": "acme", "company": "Acme"})
        self.assertEqual([job.title for job in jobs], ["Visible"])
        self.assertEqual(jobs[0].posted_at, "2026-11-18T00:00:00Z")

    def test_smartrecruiters_normalizes_public_posting(self):
        payload = {"content": [{"id": "123", "name": "Analyst", "releasedDate": "2026-11-18T00:00:00Z",
                              "location": {"city": "Munich", "country": "DE"}}]}
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value=payload):
            jobs = SmartRecruitersProvider().search({"company_id": "acme", "company": "Acme"})
        self.assertEqual(jobs[0].canonical_url, "https://jobs.smartrecruiters.com/acme/123")
        self.assertEqual(jobs[0].country, "DE")

    def test_ats_adapters_reject_malformed_nested_fields(self):
        cases = (
            (GreenhouseProvider(), {"board_token": "acme"}, {"jobs": [{"location": "wrong"}]}, "location"),
            (AshbyProvider(), {"board": "acme"}, {"jobs": [{"isListed": True,
                "jobUrl": "https://jobs.ashbyhq.com/acme/1", "address": "wrong"}]}, "address"),
            (SmartRecruitersProvider(), {"company_id": "acme"},
                {"content": [{"id": "1", "location": "wrong"}]}, "location"),
        )
        for provider, query, payload, field in cases:
            with self.subTest(provider=provider.name), patch(
                    "opportunity_radar.providers.jobs.fetch_json", return_value=payload):
                with self.assertRaisesRegex(ValueError, field):
                    provider.search(query)

    def test_job_feed_missing_records_is_an_error_not_an_empty_success(self):
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value={"error": "unavailable"}):
            with self.assertRaisesRegex(ValueError, "missing jobs"):
                GreenhouseProvider().search({"board_token": "acme"})
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value={"jobs": []}):
            self.assertEqual(GreenhouseProvider().search({"board_token": "acme"}), [])
        with patch("opportunity_radar.providers.jobs.fetch_json", return_value={"jobs": [{"location": []}]}):
            with self.assertRaisesRegex(ValueError, "location"):
                GreenhouseProvider().search({"board_token": "acme"})

    def test_network_retries_gateway_errors_once_but_not_rate_limits(self):
        class Opener:
            calls = 0
            code = 502
            def open(self, request, timeout):
                self.calls += 1
                if self.calls == 1:
                    raise urllib.error.HTTPError("https://example.com", self.code, "error", {}, io.BytesIO())
                return "ok"
        for code in (502, 504):
            opener = Opener()
            opener.code = code
            with patch("opportunity_radar.safe_network.time.sleep") as sleep:
                self.assertEqual(_open_with_retry(opener, "request", 5), "ok")
                self.assertEqual(opener.calls, 2)
                sleep.assert_called_once_with(0.5)
        for code in (429, 503):
            opener = Opener()
            opener.code = code
            with patch("opportunity_radar.safe_network.time.sleep") as sleep:
                with self.assertRaises(urllib.error.HTTPError):
                    _open_with_retry(opener, "request", 5)
                self.assertEqual(opener.calls, 1)
                sleep.assert_not_called()

    def test_network_uses_validated_ip_and_original_tls_host(self):
        with patch("opportunity_radar.safe_network.socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("93.184.215.14", 443))]):
            self.assertEqual(_validate("https://example.com/path"), "93.184.215.14")
        with patch("opportunity_radar.safe_network.socket.getaddrinfo", return_value=[
            (2, 1, 6, "", ("127.0.0.1", 443))]):
            with self.assertRaisesRegex(ValueError, "nonpublic"):
                _validate("https://example.com/path")
        with patch("opportunity_radar.safe_network.socket.create_connection") as connect:
            connection = _PinnedHTTPSConnection("example.com", pinned_ip="93.184.215.14")
            with patch.object(connection._context, "wrap_socket") as wrap:
                connection.connect()
            self.assertEqual(connect.call_args.args[0], ("93.184.215.14", 443))
            self.assertEqual(wrap.call_args.kwargs["server_hostname"], "example.com")

    def test_controlled_geocoder_checks_country_and_caches_result(self):
        settings = {"kind": "controlled", "endpoint": "https://geo.example.org/search"}
        results = [
            {"lat": "48.1", "lon": "11.5", "addresstype": "city", "address": {"country_code": "de", "city": "Munich"}},
            {"lat": "52.52", "lon": "13.405", "addresstype": "city",
             "address": {"country_code": "de", "city": "Berlin"}, "display_name": "Berlin, Germany"},
        ]
        with patch("opportunity_radar.geocoding.fetch_json", return_value=results):
            self.assertEqual(geocode_city("Berlin", "DE", settings)[:2], (52.52, 13.405))
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"), "geocoding": settings,
                           "companies": {"providers": []}})
            with patch("opportunity_radar.controller.geocode_city", return_value=(52.52, 13.405, "Berlin, Germany")) as lookup:
                radar.scan_companies("Berlin", 50, country="Germany")
                radar.scan_companies("Berlin", 50, country="Germany")
                self.assertEqual(lookup.call_count, 1)
        with self.assertRaisesRegex(ValueError, "Public Nominatim"):
            geocode_city("Berlin", "DE", {"kind": "controlled", "endpoint": "https://nominatim.openstreetmap.org/search"})

    def test_geocoder_rejects_wrong_country_and_non_city(self):
        settings = {"kind": "controlled", "endpoint": "https://geo.example.org/search"}
        rows = [{"lat": "52", "lon": "13", "addresstype": "road", "address": {"country_code": "de"}},
                {"lat": "52", "lon": "13", "addresstype": "city", "address": {"country_code": "pl"}}]
        with patch("opportunity_radar.geocoding.fetch_json", return_value=rows):
            with self.assertRaisesRegex(ValueError, "No matching city"):
                geocode_city("Berlin", "DE", settings)

    def test_malformed_ingestion_is_reported_as_provider_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "feed.json"
            path.write_text('{"items":["wrong shape"]}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "items array"):
                JsonFeedProvider("malt", str(path)).search({})
            path.write_text('{"error":"expired export"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing its items array"):
                JsonFeedProvider("malt", str(path)).search({})
            path.write_text('{"items":[]}', encoding="utf-8")
            self.assertEqual(JsonFeedProvider("malt", str(path)).search({}), [])

    def test_freehire_missing_jobs_is_an_import_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "freehire.json"
            path.write_text('{"error":"expired export"}', encoding="utf-8")
            radar = Radar({"database": str(Path(tmp) / "db.sqlite")})
            with self.assertRaisesRegex(ValueError, "missing its jobs array"):
                radar._optional_job_source("freehire", {"freehire_file": str(path)})

    def test_scan_export_escapes_spreadsheet_formulas(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "items.csv"
            radar = Radar({"database": str(Path(tmp) / "db.sqlite")})
            radar._export([Opportunity("=bad()", "job", "test", "https://example.org/1")],
                          "jobs", {"exports": [str(path)]})
            with path.open(encoding="utf-8", newline="") as stream:
                self.assertEqual(next(csv.DictReader(stream))["title"], "'=bad()")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_spreadsheet_control_prefixes_are_escaped(self):
        from opportunity_radar.shortlist import safe_cell
        for value in ("\ttext", "\0text", " \t=SUM(1)", "\0=SUM(1)"):
            self.assertEqual(safe_cell(value), "'" + value)
        self.assertEqual(safe_cell("ordinary text"), "ordinary text")

    def test_database_and_exports_are_owner_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "radar.sqlite3"
            store = Store(database)
            self.assertEqual(stat.S_IMODE(database.stat().st_mode), 0o600)
            store.db.close()
            database.chmod(0o644)
            store = Store(database)
            self.assertEqual(stat.S_IMODE(database.stat().st_mode), 0o600)
            store.upsert_opportunity(Opportunity("=unsafe()", "job", "test", "https://example.com/job"))
            csv_path = Path(tmp) / "records.csv"
            store.export(csv_path)
            self.assertEqual(stat.S_IMODE(csv_path.stat().st_mode), 0o600)
            with csv_path.open(encoding="utf-8", newline="") as stream:
                self.assertEqual(next(csv.DictReader(stream))["title"], "'=unsafe()")
            store.db.close()
            linked = Path(tmp) / "linked.sqlite3"
            linked.symlink_to(database)
            with self.assertRaisesRegex(ValueError, "symlink"):
                Store(linked)

    def test_unattempted_ats_is_not_reported_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                           "jobs": {"providers": [], "career_site_checks": 0}})
            radar.scan_jobs()
            statuses = {row["source"]: row["status"] for row in radar.store.provider_runs()}
            self.assertEqual(statuses["greenhouse"], "not_configured")
            self.assertEqual(statuses["lever"], "not_configured")

    def test_location_coordinates_and_radius_are_validated_before_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"), "companies": {"providers": []}})
            with self.assertRaisesRegex(ValueError, "no saved coordinates"):
                radar.scan_companies("Berlin", 50, country="Germany")
            for latitude, longitude, radius in [(float("nan"), 13, 50), (91, 13, 50),
                                                (52, 181, 50), (52, 13, float("inf"))]:
                with self.assertRaises(ValueError):
                    radar.scan_companies("Berlin", radius, latitude, longitude, "Germany")
            self.assertEqual(radar.scan_companies("Berlin", 50, 52.52, 13.405, "Germany")["count"], 0)

    def test_shortlist_respects_review_and_current_screening_and_escapes_formulas(self):
        records = [
            {"title": "=HYPERLINK(\"https://bad.test\")", "review_state": "saved", "company": " Acme",
             "verification_state": "verified", "verification": {"verified_at": "2026-11-20T12:00:00+00:00"}},
            {"title": "  +SUM(1,2)", "review_state": "proposed", "company": "Beta"},
            {"title": "Excluded", "review_state": "saved", "company": "Old"},
            {"title": "Ignored", "review_state": "dismissed", "company": "No"},
        ]
        result = shortlist_csv(records, lambda item: "too old" if item["title"] == "Excluded" else None)
        rows = list(csv.DictReader(io.StringIO(result.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["verification_state"], "verified")
        self.assertEqual(rows[0]["verified_at"], "2026-11-20T12:00:00+00:00")
        self.assertTrue(rows[0]["title"].startswith("'="))
        self.assertTrue(rows[1]["title"].startswith("'  +"))

    def test_hosted_mode_requires_controlled_company_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = {"database": str(Path(tmp) / "db.sqlite"), "deployment_mode": "hosted"}
            with self.assertRaisesRegex(ValueError, "controlled or contracted"):
                Radar({**base, "companies": {"overpass_endpoint": "https://overpass-api.de/api/interpreter", "overpass_kind": "controlled"}})
            with self.assertRaisesRegex(ValueError, "controlled or contracted"):
                Radar({**base, "companies": {"overpass_endpoint": "https://private.example/api/interpreter"}})
            Radar({**base, "companies": {"overpass_endpoint": "https://private.example/api/interpreter", "overpass_kind": "controlled"}})

    def test_licensed_company_csv_works_without_overpass_and_keeps_radius(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "companies.csv"
            path.write_text("name,latitude,longitude,country\nNearby,48.14,11.58,DE\nFar,52.52,13.405,DE\n", encoding="utf-8")
            config = {"database": str(Path(tmp) / "db.sqlite"), "deployment_mode": "hosted",
                "locations": {"Munich": {"country": "DE", "latitude": 48.137154, "longitude": 11.576124}},
                "companies": {"providers": ["licensed_csv"], "csv_file": str(path),
                              "csv_license": "CC BY 4.0", "csv_attribution": "Example data owner"}}
            radar = Radar(config)
            result = radar.scan_companies("Munich", 50)
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["companies"][0]["name"], "Nearby")
            self.assertEqual(result["companies"][0]["metadata"]["attribution"], "Example data owner")
            self.assertEqual(result["provider_errors"], [])
            path.write_text("name,latitude,longitude,country\nFar,52.52,13.405,DE\nNearby,48.14,11.58,DE\n", encoding="utf-8")
            radar.scan_companies("Munich", 50)
            self.assertEqual(len(radar.store.records("company")), 1)
            with self.assertRaisesRegex(ValueError, "license and attribution"):
                Radar({**config, "companies": {**config["companies"], "csv_license": ""}})

    @unittest.skipUnless(importlib.util.find_spec("osmium"), "Install the osm optional dependency")
    def test_osm_extract_scans_nodes_and_ways_offline_in_hosted_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.osm"
            path.write_text('''<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6" generator="test">
  <node id="1" lat="48.140" lon="11.580"><tag k="name" v="Nearby Node"/><tag k="office" v="it"/><tag k="addr:country" v="DE"/></node>
  <node id="2" lat="48.141" lon="11.581"/>
  <node id="3" lat="48.142" lon="11.582"/>
  <way id="4"><nd ref="2"/><nd ref="3"/><tag k="name" v="Nearby Way"/><tag k="office" v="consulting"/></way>
  <node id="5" lat="52.520" lon="13.405"><tag k="name" v="Far Node"/><tag k="office" v="it"/></node>
</osm>''', encoding="utf-8")
            config = {"database": str(Path(tmp) / "db.sqlite"), "deployment_mode": "hosted",
                "locations": {"Munich": {"country": "DE", "latitude": 48.137154, "longitude": 11.576124}},
                "companies": {"providers": ["openstreetmap_extract"], "osm_extract_file": str(path)}}
            result = Radar(config).scan_companies("Munich", 50)
            self.assertEqual({row["name"] for row in result["companies"]}, {"Nearby Node", "Nearby Way"})
            self.assertEqual(result["provider_errors"], [])
            self.assertTrue(all(row["metadata"]["license"] == "ODbL 1.0" for row in result["companies"]))
            by_name = {row["name"]: row for row in result["companies"]}
            self.assertEqual(by_name["Nearby Node"]["country"], "DE")
            self.assertEqual(by_name["Nearby Way"]["country"], "")
            self.assertEqual(by_name["Nearby Way"]["metadata"]["search_center_country"], "DE")
            self.assertEqual([provider.name for provider in Radar(config)._company_providers("CN")],
                ["amap", "baidu", "openstreetmap_extract"])
            with self.assertRaisesRegex(ValueError, "extract file is missing"):
                Radar({**config, "companies": {**config["companies"], "osm_extract_file": "missing.osm"}})
            with self.assertRaisesRegex(ValueError, "controlled or contracted Overpass"):
                Radar({**config, "companies": {**config["companies"],
                    "china_providers": ["openstreetmap_overpass"]}})

    def test_country_name_and_code(self):
        self.assertEqual(country_code("Germany"), "DE")
        self.assertEqual(country_code("de"), "DE")
        self.assertEqual(country_code("China"), "CN")
        self.assertEqual(country_name("DE"), "Germany")
        with self.assertRaises(ValueError): country_code("Not a country")

    def test_radius_filter_includes_boundary_and_rejects_far_point(self):
        center = Company("Here", "test", latitude=48.137154, longitude=11.576124)
        close = Company("Close", "test", latitude=48.2, longitude=11.6)
        far = Company("Far", "test", latitude=49.0, longitude=11.6)
        self.assertTrue(within_radius(center, 48.137154, 11.576124, 50))
        self.assertTrue(within_radius(close, 48.137154, 11.576124, 50))
        self.assertFalse(within_radius(far, 48.137154, 11.576124, 50))

    def test_company_normalization_and_dedup_key(self):
        self.assertEqual(canonicalize_url("HTTPS://Example.com/path/?utm=x"), "https://example.com/path")
        a = Company("A", "osm", website="https://EXAMPLE.com/")
        b = Company("Renamed", "maps", website="https://example.com")
        self.assertEqual(canonicalize_url(a.website), canonicalize_url(b.website))
        a.source_id, b.source_id = "node:1", "place:2"
        self.assertEqual(company_key(a), company_key(b))
        osm_api = Company("A", "openstreetmap_overpass", source_id="node:42")
        osm_file = Company("A", "openstreetmap_extract", source_id="node:42")
        self.assertEqual(company_key(osm_api), company_key(osm_file))

    def test_tender_title_filters_do_not_affect_job_or_freelance(self):
        radar = Radar.__new__(Radar)
        radar.config = {"filters": {"include_tender_title_keywords": ["digital transformation", "project coordination"],
                                     "excluded_tender_title_keywords": ["construction"]}}
        for kind in ("job", "freelance"):
            self.assertIsNone(radar.screening_reason(Opportunity("Construction Analyst", kind, "test", "https://example.org/1")))
        self.assertEqual(radar.screening_reason(Opportunity("Construction project coordination", "tender", "test", "https://example.org/2")), "Excluded tender title")
        self.assertEqual(radar.screening_reason(Opportunity("Office furniture", "tender", "test", "https://example.org/3")), "Outside target tender titles")
        self.assertIsNone(radar.screening_reason(Opportunity("Digital transformation services", "tender", "test", "https://example.org/4")))

    def test_local_profile_reloads_and_screens_saved_leads(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {"database": str(Path(tmp) / "db.sqlite"), "filters": {"include_keywords": ["analyst"]}}
            radar = Radar(config)
            item = Opportunity("Analyst", "job", "test", "https://example.org/1")
            self.assertIsNone(radar.screening_reason(item))
            profile = radar.search_profile(); profile["include_keywords"] = ["developer"]
            radar.save_search_profile(profile)
            radar.store.db.close()
            radar = Radar(config)
            self.assertEqual(radar.screening_reason(item), "Outside target roles")
            with self.assertRaisesRegex(ValueError, "Invalid profile fields"):
                radar.save_search_profile({**profile, "database": "elsewhere"})
            self.assertEqual(config["filters"]["include_keywords"], ["analyst"])
            radar.store.db.close()

    def test_review_notes_survive_scan_and_status_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "db.sqlite")
            lead = Opportunity("Analyst", "job", "test", "https://example.org/1")
            store.upsert_opportunity(lead)
            key = opportunity_key(lead)
            store.set_review_state(key, "saved")
            store.set_review_note(key, "Check language and eligibility")
            lead.description = "Updated listing"
            store.upsert_opportunity(lead)
            store.set_review_state(key, "submitted")
            self.assertEqual(store.records()[0]["review_note"], "Check language and eligibility")
            self.assertEqual(store.records()[0]["review_state"], "submitted")
            store.db.close()

    def test_listing_query_identity_and_legacy_review_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite"
            store = Store(db)
            first = Opportunity("First", "freelance", "test", "https://news.ycombinator.com/item?id=123&utm_source=mail")
            second = Opportunity("Second", "freelance", "test", "https://news.ycombinator.com/item?id=456")
            self.assertNotEqual(opportunity_key(first), opportunity_key(second))
            self.assertEqual(opportunity_key(first), "https://news.ycombinator.com/item?id=123")
            store.upsert_opportunity(first)
            identifier = opportunity_key(first)
            store.set_review_state(identifier, "saved")
            legacy = canonicalize_url(first.canonical_url)
            store.db.execute("UPDATE opportunities SET id=? WHERE id=?", (legacy, identifier))
            store.db.execute("UPDATE opportunity_reviews SET opportunity_id=? WHERE opportunity_id=?", (legacy, identifier))
            store.db.execute("PRAGMA user_version=0")
            store.db.commit(); store.db.close()
            store = Store(db)
            self.assertEqual(store.records()[0]["id"], identifier)
            self.assertEqual(store.records()[0]["review_state"], "saved")
            self.assertEqual(store.upsert_opportunity(second), "new")
            self.assertEqual(len(store.records()), 2)
            store.db.close()

    def test_country_provider_routing(self):
        radar = Radar.__new__(Radar)
        radar.config = {"companies": {"providers": ["openstreetmap_overpass"]}}
        self.assertEqual([p.name for p in radar._company_providers("DE")], ["openstreetmap_overpass"])
        self.assertEqual([p.name for p in radar._company_providers("CN")], ["amap", "baidu", "openstreetmap_overpass"])
        radar.config = {"companies": {"providers": ["openstreetmap_extract"],
            "china_providers": ["amap", "baidu", "openstreetmap_extract"],
            "osm_extract_files": {"Germany": "data/de.osm.pbf", "China": "data/cn.osm.pbf"}}}
        self.assertEqual(str(radar._company_providers("DE")[-1].path), "data/de.osm.pbf")
        self.assertEqual(str(radar._company_providers("CN")[-1].path), "data/cn.osm.pbf")
        radar.config["companies"]["osm_extract_files"].pop("China")
        self.assertEqual([p.name for p in radar._company_providers("CN")], ["amap", "baidu"])

    def test_hosted_country_extract_routes_require_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "de.osm.pbf"
            path.write_bytes(b"fixture")
            base = {"database": str(Path(tmp) / "db.sqlite"), "deployment_mode": "hosted",
                "companies": {"providers": ["openstreetmap_extract"],
                    "osm_extract_files": {"Germany": str(path)}}}
            radar = Radar(base)
            self.assertEqual(str(radar._company_providers("DE")[0].path), str(path))
            base["companies"]["osm_extract_files"]["China"] = str(Path(tmp) / "missing.pbf")
            with self.assertRaisesRegex(ValueError, "extract file is missing"):
                Radar(base)

    def test_ats_detection(self):
        detector = CareerPageDetector()
        self.assertEqual(detector.detect("https://boards.greenhouse.io/acme"), "greenhouse")
        self.assertEqual(detector.detect("https://jobs.lever.co/acme"), "lever")
        self.assertEqual(detector.detect("https://example.com/careers"), "generic")

    def test_change_detection_new_unchanged_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db.sqlite"))
            item = Opportunity("Engineer", "job", "test", "https://example.org/jobs/1", description="one")
            self.assertEqual(store.upsert_opportunity(item), "new")
            self.assertEqual(store.upsert_opportunity(item), "unchanged")
            item.description = "updated description"
            self.assertEqual(store.upsert_opportunity(item), "changed")

    def test_review_state_survives_rescan(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db.sqlite"))
            item = Opportunity("Analyst", "job", "test", "https://example.org/jobs/2")
            store.upsert_opportunity(item)
            identifier = store.records()[0]["id"]
            store.set_review_state(identifier, "dismissed")
            item.description = "Updated posting"
            store.upsert_opportunity(item)
            self.assertEqual(store.records()[0]["review_state"], "dismissed")

    def test_saved_records_use_current_screening_rules(self):
        radar = Radar.__new__(Radar)
        radar.config = {"filters": {"max_age_days": 7, "include_keywords": ["analyst"]}}
        old = {"title": "Business Analyst", "description": "", "company": "Acme",
               "posted_at": (date.today() - timedelta(days=20)).isoformat(), "metadata": {}}
        self.assertEqual(radar.screening_reason(old), "Outside freshness window")
        old["posted_at"] = date.today().isoformat()
        self.assertIsNone(radar.screening_reason(old))

    def test_company_change_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db.sqlite"))
            company = Company("Acme", "osm", source_id="way:1", website="https://acme.test")
            self.assertEqual(store.upsert_company(company), "new")
            self.assertEqual(store.upsert_company(company), "unchanged")
            company.category = "software"
            self.assertEqual(store.upsert_company(company), "changed")

    def test_job_scan_reads_saved_companies_with_database_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
                           "jobs": {"providers": [], "career_site_checks": 0}})
            radar.store.upsert_company(Company("Acme", "test", website="https://acme.test"))
            self.assertEqual(radar.scan_jobs()["counts"]["new"], 0)

    def test_provider_health_distinguishes_empty_error_and_unconfigured(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "db.sqlite"))
            store.record_provider_run("companies", "osm", "empty")
            store.record_provider_run("jobs", "jobspy", "error", error=OSError("secret URL"))
            store.record_provider_run("freelance", "malt", "not_configured")
            store.record_provider_run("jobs", "remote", "ok", 1)
            previous_success = next(row["last_success"] for row in store.provider_runs() if row["source"] == "remote")
            limited = urllib.error.HTTPError("https://example.com/secret", 429, "Too Many Requests", {}, None)
            store.record_provider_run("jobs", "remote", "error", error=limited)
            states = {(row["channel"], row["source"]): row for row in store.provider_runs()}
            self.assertEqual(states[("companies", "osm")]["status"], "empty")
            self.assertEqual(states[("jobs", "jobspy")]["error"], "OSError")
            self.assertIsNone(states[("freelance", "malt")]["last_success"])
            self.assertEqual(states[("jobs", "remote")]["status"], "rate_limited")
            self.assertEqual(states[("jobs", "remote")]["error"], "HTTPError 429")
            self.assertEqual(states[("jobs", "remote")]["last_success"], previous_success)

    def test_company_scan_applies_radius_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar.__new__(Radar)
            radar.config = {"database": str(Path(tmp) / "db.sqlite"), "companies": {}}
            radar.store = Store(radar.config["database"])
            center = Company("Acme", "provider-a", website="https://acme.test", latitude=48.14, longitude=11.58, country="D")
            duplicate = Company("Acme", "provider-b", website="https://acme.test", latitude=48.14, longitude=11.58)
            far = Company("Far Co", "provider-a", website="https://far.test", latitude=50.0, longitude=11.0)
            class FakeProvider:
                name = "fake"
                def search(self, query): return [center, duplicate, far]
            radar._company_providers = lambda country: [FakeProvider()]
            result = radar.scan_companies("Munich", 50, 48.137154, 11.576124, "Germany")
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["companies"][0]["name"], "Acme")
            self.assertEqual(result["companies"][0]["country"], "")
            self.assertEqual(result["companies"][0]["metadata"]["unrecognized_source_country"], "D")
            self.assertEqual(result["companies"][0]["metadata"]["search_center_country"], "DE")

    def test_keyword_score_explains_matched_terms_without_duplicates(self):
        from opportunity_radar.scoring import KeywordScorer
        scorer = KeywordScorer(["AI", "Business analysis", "ai", " "])
        lead = {"title": "AI project", "description": "Help automate workflows"}
        self.assertEqual(scorer.matched_keywords(lead), ["ai"])
        self.assertEqual(scorer.score(lead), 0.5)

    def test_hard_filter_happens_before_keyword_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = Radar({"database": str(Path(tmp) / "db.sqlite"),
              "filters": {"exclude_keywords": ["unpaid"]},
              "scoring": {"mode": "keyword", "keywords": ["Python"]}})
            from opportunity_radar.models import Opportunity
            result = radar._save([Opportunity("Python contract", "freelance", "test", "https://x.test/1",
              description="unpaid work")], "freelance", {})
            self.assertEqual(result["counts"]["filtered"], 1)
            self.assertEqual(result["filter_reasons"], {"Excluded keyword": 1})
            self.assertEqual(result["items"], [])
            self.assertEqual(radar.store.records()[0]["status"], "rejected")

    def test_job_title_gate_prevents_generic_description_match(self):
        radar = Radar({"filters": {"include_keywords": ["requirements"],
                                    "include_job_title_keywords": ["business analyst"]},
                       "database": ":memory:"})
        unrelated = Opportunity("Maintenance Technician", "job", "test", "https://example.org/1",
                                description="Review requirements")
        relevant = Opportunity("Business Analyst", "job", "test", "https://example.org/2",
                               description="Review requirements")
        self.assertEqual(radar.screening_reason(unrelated), "Outside target job titles")
        self.assertIsNone(radar.screening_reason(relevant))



if __name__ == "__main__": unittest.main()
