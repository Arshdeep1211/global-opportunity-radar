import json
import os
import re
from pathlib import Path
from datetime import date, datetime, timezone
import urllib.parse
import urllib.request

from ..models import Opportunity
from ..safe_network import fetch_json
from .base import OpportunityProvider


def parse_project_alert(text):
    """Extract only actual listing links and nearby facts from plain-text alerts."""
    if not isinstance(text, str) or not text.strip() or len(text) > 12000:
        raise ValueError("Paste a project alert of at most 12,000 characters")
    result, seen = [], set()
    blocks = re.split(r"(?m)^\s*-{5,}(?:\s+-{5,})*\s*$", text)
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            match = re.fullmatch(r"(https://www\.(?:freelancermap\.de/nproj/\d+\.html|freelance\.de/projekte/projekt-\d+(?:-[A-Za-z0-9_-]+)?))(?:\?[^\s]*)?", line)
            if not match or match[1] in seen:
                continue
            url = match[1]  # Strip email tracking parameters before saving.
            previous = lines[:i]
            if "freelancermap.de" in url:
                date_index = next((j for j, value in enumerate(previous) if value.startswith("Erstellt:")), -1)
                if date_index < 1:
                    continue
                title = previous[date_index - 1]
                date_match = re.search(r"\b(\d{2}\.\d{2}\.\d{4})\b", previous[date_index])
                try:
                    posted = datetime.strptime(date_match[1], "%d.%m.%Y").date().isoformat() if date_match else ""
                except ValueError:
                    posted = ""
                details = previous[date_index + 1:]
                company = next((v[4:].strip() for v in details if v.startswith("Von:")), "")
                location = next((v[4:].strip() for v in details if v.startswith("Ort:")), "")
            else:
                if len(previous) < 3 or not previous[-2].lower().startswith(("ab ", "start:")):
                    continue
                title, start, location = previous[-3:]
                company, posted, details = "", "", [start]
            if not title or len(title) > 250 or len(location) > 250 or len(company) > 250:
                continue
            seen.add(url)
            result.append({"title": title, "url": url, "opportunity_type": "freelance", "company": company,
                           "location": location, "posted_at": posted,
                           "description": "Imported from a project alert. Check listing availability and fees. " + " | ".join(details)[:3500]})
            if len(result) == 20:
                return result
    if not result:
        raise ValueError("No supported project listings found in the pasted alert")
    return result


def _feed_rows(data, keys, allow_mapping=False):
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        key = next((name for name in keys if name in data), None)
        if key is None:
            raise ValueError("Feed response is missing its records field")
        rows = data[key]
    else:
        raise ValueError("Feed response must be an object or array")
    if allow_mapping and isinstance(rows, dict):
        rows = list(rows.values())
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Feed records must be an array of objects")
    return rows


class FreelancerProvider(OpportunityProvider):
    """Read active projects from Freelancer's official OAuth API."""
    name = "freelancer"
    endpoint = "https://www.freelancer.com/api/projects/0.1/projects/active/"

    def search(self, query):
        if "token" in query: raise ValueError("Put API tokens in environment variables, not JSON configuration")
        endpoint = query.get("endpoint") or self.endpoint
        if endpoint != self.endpoint:
            raise ValueError("Freelancer endpoint must be the official active-project search API")
        token = os.environ.get(query.get("token_env", "FREELANCER_API_TOKEN"), "")
        if not token: return []
        params = query.get("params", {})
        if not isinstance(params, dict): raise ValueError("Freelancer params must be an object")
        params = {**params, "limit": min(max(int(params.get("limit", 20)), 1), 100)}
        url = endpoint + "?" + urllib.parse.urlencode(params, doseq=True)
        req = urllib.request.Request(url, headers={"Freelancer-OAuth-V1": token, "Accept": "application/json"})
        data = fetch_json(req, timeout=25, allowed_domains={"www.freelancer.com"})
        if not isinstance(data, dict) or data.get("status") != "success" or not isinstance(data.get("result"), dict):
            raise ValueError("Freelancer API returned an unsuccessful or malformed response")
        rows = _feed_rows(data["result"], ("projects",))
        opportunities = []
        for row in rows:
            slug = str(row.get("seo_url") or "").strip("/")
            if not slug or not row.get("title"):
                continue
            posted = row.get("submitdate")
            if isinstance(posted, (int, float)):
                posted = datetime.fromtimestamp(posted, timezone.utc).date().isoformat()
            opportunities.append(Opportunity(title=row["title"], opportunity_type="freelance", source=self.name,
              canonical_url="https://www.freelancer.com/projects/" + urllib.parse.quote(slug, safe="-"),
              source_evidence_url="https://www.freelancer.com/projects/" + urllib.parse.quote(slug, safe="-"),
              description=row.get("description") or row.get("preview_description") or "",
              posted_at=str(posted or ""), metadata=row))
        return opportunities


class JsonFeedProvider(OpportunityProvider):
    """Local JSON ingestion for email alerts, LinkedIn/HN exports, or marketplace notifications."""
    def __init__(self, name, path): self.name, self.path = name, path
    def search(self, query):
        try:
            path = Path(self.path)
            if path.stat().st_size > 5_000_000:
                raise ValueError("Ingestion file is too large")
            with path.open(encoding="utf-8") as f: rows = json.load(f)
        except FileNotFoundError: return []
        if isinstance(rows, dict):
            if "items" not in rows:
                raise ValueError("Ingestion file is missing its items array")
            rows = rows["items"]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("Ingestion file must contain an items array of objects")
        return [Opportunity(title=x.get("title", "Untitled"), opportunity_type=x.get("opportunity_type", "freelance"),
          source=self.name, canonical_url=x.get("canonical_url") or x.get("url", ""),
          description=x.get("description", ""), company=x.get("company", ""), location=x.get("location", ""),
          country=x.get("country", ""), posted_at=x.get("posted_at", ""), deadline=x.get("deadline", ""),
          work_type=x.get("work_type", ""), seniority=x.get("seniority", ""),
          remote_eligibility=x.get("remote_eligibility", ""), language=x.get("language", ""),
          rate=str(x.get("rate", "") or ""), application_cost=x.get("application_cost", ""),
          source_evidence_url=x.get("source_evidence_url") or x.get("canonical_url") or x.get("url", ""),
          metadata=x)
          for x in rows]


class HackerNewsProvider(OpportunityProvider):
    """Search recent public HN stories for client signals via HN Search."""
    name = "hacker_news"
    endpoint = "https://hn.algolia.com/api/v1/search_by_date"

    def search(self, query):
        terms = query.get("queries", ["SEEKING FREELANCER", "looking for freelancer"])
        if not isinstance(terms, list) or not 1 <= len(terms) <= 5 or any(
                not isinstance(term, str) or not 2 <= len(term) <= 80 for term in terms):
            raise ValueError("Hacker News queries must contain 1-5 short search phrases")
        limit = min(max(int(query.get("limit", 20)), 1), 50)
        results = []
        seen = set()
        for term in terms:
            comments = term.upper() == "SEEKING FREELANCER"
            params = {"query": term, "tags": "comment" if comments else "story",
                      "hitsPerPage": limit, "page": 0}
            data = fetch_json(self.endpoint + "?" + urllib.parse.urlencode(params),
                              timeout=20, max_bytes=1_000_000, allowed_domains={"hn.algolia.com"})
            for row in _feed_rows(data, ("hits",)):
                identifier = str(row.get("objectID") or "")
                title = str(row.get("title") or "")
                body = str(row.get("comment_text") if comments else row.get("story_text") or "")
                is_request = (bool(re.match(r"^\s*SEEKING\s+(?:A\s+)?FREELANCER\b", body, re.I)) if comments
                    else bool(re.match(r"^(?:Ask HN:\s*)?(?:looking for|seeking|hiring)\s+(?:a\s+|an\s+)?(?:freelance\s+)?(?:freelancer|contractor|consultant|engineer|developer)\b", title, re.I))
                    and not title.lower().startswith("ask hn: freelancer? seeking freelancer?"))
                if not identifier.isdecimal() or identifier in seen or not is_request:
                    continue
                seen.add(identifier)
                evidence = f"https://news.ycombinator.com/item?id={identifier}"
                results.append(Opportunity(title=title or "Seeking freelancer", opportunity_type="freelance",
                    source=self.name, canonical_url=evidence, source_evidence_url=evidence,
                    description=body,
                    posted_at=str(row.get("created_at") or ""),
                    metadata={"author": row.get("author", ""), "linked_url": row.get("url", ""),
                              "search_query": term, "source_kind": "public_comment" if comments else "public_story"}))
        return results


class TenderFeedProvider(OpportunityProvider):
    """TED/UNGM/World Bank feed seam; uses configured JSON endpoint or returns empty when unconfigured."""
    def __init__(self, name): self.name = name
    def search(self, query):
        url = query.get("url")
        if not url: return []
        data = fetch_json(url, timeout=30, allowed_domains={"ungm.org"})
        rows = _feed_rows(data, ("notices", "items"))
        return [Opportunity(title=x.get("title", "Untitled"), opportunity_type="tender", source=self.name,
          canonical_url=x.get("url") or x.get("uri", ""), description=x.get("description", ""),
          country=x.get("country", ""), posted_at=x.get("publicationDate", ""),
          deadline=x.get("deadline", ""), source_evidence_url=x.get("url") or x.get("uri", ""), metadata=x)
          for x in rows]


class TedProvider(OpportunityProvider):
    """Official, keyless TED v3 expert-search API."""
    name = "ted"
    endpoint = "https://api.ted.europa.eu/v3/notices/search"

    @staticmethod
    def _localized(value):
        if isinstance(value, str): return value
        if isinstance(value, dict):
            chosen = value.get("eng") or value.get("deu") or next(iter(value.values()), "")
            return "; ".join(chosen) if isinstance(chosen, list) else str(chosen)
        if isinstance(value, list): return "; ".join(map(str, value))
        return ""

    def search(self, query):
        expert_query = query.get("query")
        if not expert_query: return []
        payload = {"query": expert_query,
                   "fields": ["publication-number", "notice-title", "buyer-name", "publication-date",
                              "description-proc", "buyer-country"],
                   "limit": min(int(query.get("limit", 20)), 100), "page": 1,
                   "scope": query.get("scope", "ACTIVE"), "paginationMode": "PAGE_NUMBER"}
        req = urllib.request.Request(self.endpoint, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "GlobalOpportunityRadar/0.1"})
        data = fetch_json(req, timeout=30, allowed_domains={"ted.europa.eu"})
        items = []
        for row in _feed_rows(data, ("notices",)):
            number = row.get("publication-number", "")
            if not number: continue
            items.append(Opportunity(title=self._localized(row.get("notice-title")) or number,
              opportunity_type="tender", source=self.name,
              canonical_url=f"https://ted.europa.eu/en/notice/-/detail/{number}",
              description=self._localized(row.get("description-proc")),
              company=self._localized(row.get("buyer-name")),
              country=self._localized(row.get("buyer-country")),
              posted_at=row.get("publication-date", ""),
              source_evidence_url=f"https://ted.europa.eu/en/notice/-/detail/{number}",
              metadata={"publication_number": number}))
        return items


class WorldBankProvider(OpportunityProvider):
    """Public World Bank procurement notices, restricted to open expressions of interest."""
    name = "world_bank"
    endpoint = "https://search.worldbank.org/api/v2/procnotices"

    def search(self, query):
        params = {
            "format": "json", "rows": min(int(query.get("limit", 20)), 100), "os": 0,
            "srt": "noticedate", "order": "desc", "apilang": "en", "srce": "both",
            "notice_type_exact": query.get("notice_type", "Request for Expression of Interest"),
            "deadline_strdate": date.today().isoformat(),
        }
        url = self.endpoint + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": "GlobalOpportunityRadar/0.1", "Accept": "application/json"})
        data = fetch_json(req, timeout=30, allowed_domains={"worldbank.org"})
        result = []
        for row in _feed_rows(data, ("procnotices",), allow_mapping=True):
            identifier = str(row.get("id", ""))
            if not identifier: continue
            result.append(Opportunity(
                title=row.get("bid_description") or row.get("project_name") or identifier,
                opportunity_type="tender", source=self.name,
                canonical_url=f"https://projects.worldbank.org/en/projects-operations/procurement-detail/{identifier}",
                description=row.get("project_name", ""), company=row.get("contact_organization", ""),
                country=row.get("project_ctry_name", ""), posted_at=row.get("noticedate", ""),
                deadline=row.get("submission_deadline_date", ""),
                source_evidence_url=f"https://projects.worldbank.org/en/projects-operations/procurement-detail/{identifier}",
                metadata={"id": identifier, "deadline": row.get("submission_deadline_date", "")},
            ))
        return result
