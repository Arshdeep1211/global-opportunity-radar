import json
import urllib.request
from datetime import datetime, timezone
import defusedxml.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlparse

from ..models import Opportunity
from ..safe_network import fetch_bytes, fetch_json
from .base import OpportunityProvider


def _object_rows(payload, key=None):
    if key is not None:
        if not isinstance(payload, dict) or key not in payload:
            raise ValueError(f"Job provider response is missing {key}")
        rows = payload[key]
    else:
        rows = payload
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Job provider returned an invalid records array")
    return rows


def _object_field(row, key):
    value = row.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Job provider field {key} must be an object")
    return value


class GreenhouseProvider(OpportunityProvider):
    name = "greenhouse"
    def search(self, query):
        token = query.get("board_token")
        if not token: return []
        if not isinstance(token, str) or not token.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Invalid Greenhouse board token")
        url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        data = fetch_json(url, timeout=20, allowed_domains={"greenhouse.io"})
        return [Opportunity(title=row.get("title", ""), opportunity_type="job", source=self.name,
          canonical_url=row.get("absolute_url", ""), description=row.get("content", ""),
          company=query.get("company", ""), location=_object_field(row, "location").get("name", ""),
          posted_at=row.get("first_published") or row.get("created_at") or "",
          source_evidence_url=row.get("absolute_url", ""),
          metadata={"id": row.get("id"), "updated_at": row.get("updated_at"), "departments": row.get("departments", [])})
          for row in _object_rows(data, "jobs")]


class LeverProvider(OpportunityProvider):
    name = "lever"
    def search(self, query):
        site = query.get("site")
        if not site: return []
        if not isinstance(site, str) or not site.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Invalid Lever site identifier")
        region = query.get("region", "global")
        if region not in {"global", "eu"}: raise ValueError("Invalid Lever region")
        api_host = "api.eu.lever.co" if region == "eu" else "api.lever.co"
        url = f"https://{api_host}/v0/postings/{quote(site, safe='')}?mode=json"
        rows = fetch_json(url, timeout=20, allowed_domains={"lever.co"})
        result = []
        for row in _object_rows(rows):
            link = row.get("hostedUrl", "")
            parsed = urlparse(link)
            if parsed.scheme != "https" or parsed.hostname not in {"jobs.lever.co", "jobs.eu.lever.co"}:
                continue
            categories = row.get("categories") or {}
            if not isinstance(categories, dict):
                raise ValueError("Lever categories must be an object")
            try:
                posted = datetime.fromtimestamp(int(row["createdAt"]) / 1000, timezone.utc).isoformat()
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                posted = ""
            result.append(Opportunity(title=row.get("text", ""), opportunity_type="job", source=self.name,
              canonical_url=link, description=row.get("descriptionPlain", ""),
              company=query.get("company", ""), location=categories.get("location", ""),
              country=row.get("country") or "", work_type=categories.get("commitment", ""),
              posted_at=posted, source_evidence_url=link,
              metadata={"id": row.get("id"), "workplace_type": row.get("workplaceType", ""),
                        "salary_range": row.get("salaryRange")}))
        return result


class AshbyProvider(OpportunityProvider):
    name = "ashby"
    def search(self, query):
        board = query.get("board")
        if not board: return []
        if not isinstance(board, str) or not board.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Invalid Ashby board identifier")
        url = f"https://api.ashbyhq.com/posting-api/job-board/{quote(board, safe='')}?includeCompensation=true"
        request = urllib.request.Request(url, headers={"User-Agent": "GlobalOpportunityRadar/0.1", "Accept": "application/json"})
        data = fetch_json(request, timeout=20, allowed_domains={"ashbyhq.com"})
        result = []
        for row in _object_rows(data, "jobs"):
            if row.get("isListed") is not True: continue
            link = row.get("jobUrl", "")
            if not link: continue
            address = _object_field(_object_field(row, "address"), "postalAddress")
            compensation = _object_field(row, "compensation")
            result.append(Opportunity(title=row.get("title", ""), opportunity_type="job", source=self.name,
                canonical_url=link, description=row.get("descriptionPlain", ""),
                company=query.get("company", ""), location=row.get("location", ""),
                country=address.get("addressCountry", ""), posted_at=row.get("publishedAt", ""),
                work_type=row.get("employmentType", ""),
                rate=compensation.get("scrapeableCompensationSalarySummary", ""),
                source_evidence_url=link,
                metadata={"apply_url": row.get("applyUrl", ""), "workplace_type": row.get("workplaceType", "")}))
        return result


class SmartRecruitersProvider(OpportunityProvider):
    name = "smartrecruiters"
    def search(self, query):
        company_id = query.get("company_id")
        if not company_id: return []
        if not isinstance(company_id, str) or not company_id.replace("-", "").replace("_", "").isalnum():
            raise ValueError("Invalid SmartRecruiters company identifier")
        url = f"https://api.smartrecruiters.com/v1/companies/{quote(company_id, safe='')}/postings?limit=100"
        request = urllib.request.Request(url, headers={"User-Agent": "GlobalOpportunityRadar/0.1", "Accept": "application/json"})
        data = fetch_json(request, timeout=20, allowed_domains={"smartrecruiters.com"})
        result = []
        for row in _object_rows(data, "content"):
            identifier = str(row.get("id", ""))
            if not identifier: continue
            location = _object_field(row, "location")
            link = f"https://jobs.smartrecruiters.com/{quote(company_id, safe='')}/{quote(identifier, safe='')}"
            result.append(Opportunity(title=row.get("name", ""), opportunity_type="job", source=self.name,
                canonical_url=link, company=query.get("company", ""),
                location=", ".join(filter(None, [location.get("city"), location.get("region")])),
                country=location.get("country", ""), posted_at=row.get("releasedDate", ""),
                work_type=_object_field(row, "typeOfEmployment").get("label", ""),
                seniority=_object_field(row, "experienceLevel").get("label", ""),
                source_evidence_url=link, metadata={"id": identifier}))
        return result


class PersonioProvider(OpportunityProvider):
    name = "personio"
    def search(self, query):
        tenant = query.get("tenant", "")
        if not tenant or not tenant.replace("-", "").isalnum(): return []
        base = f"https://{tenant}.jobs.personio.de"
        request = urllib.request.Request(base + "/xml?language=en", headers={
            "User-Agent": "GlobalOpportunityRadar/0.1", "Accept": "application/xml"})
        content = fetch_bytes(request, timeout=20, max_bytes=2_000_000,
                              allowed_domains={"jobs.personio.de"})
        if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
            raise ValueError("Personio XML declarations are not supported")
        root = ET.fromstring(content)
        result = []
        for position in root.findall(".//position"):
            identifier = position.findtext("id", "").strip()
            title = position.findtext("name", "").strip()
            if not identifier.isdigit() or not title: continue
            link = base + "/job/" + identifier
            description = "\n".join(value.text or "" for value in position.findall("./jobDescriptions/jobDescription/value"))
            result.append(Opportunity(title=title, opportunity_type="job", source=self.name,
                canonical_url=link, description=description, company=query.get("company", ""),
                location=position.findtext("office", ""), posted_at=position.findtext("createdAt", ""),
                work_type=position.findtext("employmentType", ""), seniority=position.findtext("seniority", ""),
                source_evidence_url=link, metadata={"id": identifier, "schedule": position.findtext("schedule", "")}))
        return result


class RemotiveProvider(OpportunityProvider):
    name = "remotive"
    endpoint = "https://remotive.com/api/remote-jobs?limit=200"
    def search(self, query):
        request = urllib.request.Request(self.endpoint, headers={
            "User-Agent": "GlobalOpportunityRadar/0.1", "Accept": "application/json"})
        data = fetch_json(request, timeout=25, max_bytes=5_000_000, allowed_domains={"remotive.com"})
        result = []
        for row in _object_rows(data, "jobs"):
            link = row.get("url", "")
            parsed = urlparse(link)
            if parsed.scheme != "https" or parsed.hostname != "remotive.com": continue
            description = _PlainText()
            description.feed(row.get("description", "") or "")
            result.append(Opportunity(title=row.get("title", ""), opportunity_type="job", source=self.name,
                canonical_url=link, description=description.text(),
                company=row.get("company_name", ""), location=row.get("candidate_required_location", ""),
                posted_at=row.get("publication_date", ""), work_type=row.get("job_type", ""),
                remote_eligibility="unverified", rate=row.get("salary", ""), source_evidence_url=link,
                metadata={"category": row.get("category", ""), "remote_restriction": row.get("candidate_required_location", "")}))
        return result


class ArbeitnowProvider(OpportunityProvider):
    """Arbeitnow's public EU job feed; link back to each original listing."""
    name = "arbeitnow"
    endpoint = "https://www.arbeitnow.com/api/job-board-api?page=1"

    def _pages(self, count):
        for page in range(1, count + 1):
            url = self.endpoint.rsplit("=", 1)[0] + "=" + str(page)
            request = urllib.request.Request(url, headers={
                "User-Agent": "GlobalOpportunityRadar/0.1", "Accept": "application/json"})
            data = fetch_json(request, timeout=25, max_bytes=5_000_000, allowed_domains={"arbeitnow.com"})
            rows = _object_rows(data, "data")[:300]
            yield from rows
            # Construct the next URL ourselves; never follow arbitrary feed URLs.
            if not rows or not _object_field(data, "links").get("next"):
                break

    def search(self, query):
        count = max(1, min(int(query.get("pages", 1)), 3))
        result = []
        for row in self._pages(count):
            link = row.get("url", "")
            parsed = urlparse(link)
            if parsed.scheme != "https" or parsed.hostname not in {
                "www.arbeitnow.com", "www.arbeitnow.co.uk", "www.arbeitnow.fr",
                "www.arbeitnow.ch", "www.arbeitnow.nl"}:
                continue
            description = _PlainText()
            description.feed(str(row.get("description") or "")[:100_000])
            try:
                posted = datetime.fromtimestamp(int(row.get("created_at")), timezone.utc).isoformat()
            except (TypeError, ValueError, OverflowError, OSError):
                posted = ""
            result.append(Opportunity(title=row.get("title", ""), opportunity_type="job", source=self.name,
                canonical_url=link, description=description.text(), company=row.get("company_name", ""),
                location=row.get("location", ""), posted_at=posted,
                work_type=", ".join(row.get("job_types") or []),
                remote_eligibility="unverified", source_evidence_url=link,
                metadata={"remote": row.get("remote"), "tags": row.get("tags") or []}))
        return result


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0
    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}: self.hidden += 1
        elif tag in {"p", "br", "li", "div"}: self.parts.append("\n")
    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden: self.hidden -= 1
    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)
    def text(self):
        return " ".join(" ".join(self.parts).split())


class _JsonLdScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.parts = []
        self.scripts = []
    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type", "").lower() == "application/ld+json":
            self.active, self.parts = True, []
    def handle_data(self, data):
        if self.active: self.parts.append(data)
    def handle_endtag(self, tag):
        if tag == "script" and self.active:
            self.scripts.append("".join(self.parts))
            self.active = False


class GenericCareerProvider(OpportunityProvider):
    """Read published JobPosting JSON-LD from one known careers page."""
    name = "generic"
    def search(self, query):
        page = query.get("url", "")
        if not page: return []
        html = fetch_bytes(urllib.request.Request(page, headers={"User-Agent": "GlobalOpportunityRadar/0.1"}),
                           timeout=8, max_bytes=500_000,
                           allowed_domains=query.get("allowed_domains")).decode("utf-8", errors="replace")
        parser = _JsonLdScripts()
        parser.feed(html)
        nodes = []
        def visit(value):
            if isinstance(value, list):
                for child in value: visit(child)
            elif isinstance(value, dict):
                kind = value.get("@type", [])
                if kind == "JobPosting" or isinstance(kind, list) and "JobPosting" in kind:
                    nodes.append(value)
                if "@graph" in value: visit(value["@graph"])
        for raw in parser.scripts[:20]:
            try: visit(json.loads(raw))
            except (ValueError, RecursionError): continue
        result = []
        for node in nodes[:100]:
            title = node.get("title")
            link = urljoin(page, str(node.get("url") or ""))
            parsed = urlparse(link)
            if not isinstance(title, str) or not title.strip() or parsed.scheme != "https" or \
                    not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
                continue
            if link == page and len(nodes) > 1: continue
            organization = node.get("hiringOrganization") or {}
            if not isinstance(organization, dict): organization = {}
            place = node.get("jobLocation") or {}
            if isinstance(place, list): place = place[0] if place else {}
            address = place.get("address") or {} if isinstance(place, dict) else {}
            if not isinstance(address, dict): address = {}
            country = address.get("addressCountry") or ""
            if isinstance(country, dict): country = country.get("name") or ""
            work_type = node.get("employmentType") or ""
            if isinstance(work_type, list): work_type = ", ".join(map(str, work_type))
            description = _PlainText()
            description.feed(str(node.get("description") or "")[:100_000])
            result.append(Opportunity(title=title.strip(), opportunity_type="job", source=self.name,
                canonical_url=link, source_evidence_url=link, company=str(organization.get("name") or query.get("company") or ""),
                description=description.text(), posted_at=str(node.get("datePosted") or ""),
                deadline=str(node.get("validThrough") or ""), work_type=str(work_type),
                location=str(address.get("addressLocality") or ""), country=str(country),
                metadata={"career_page": page, "structured_data": "JobPosting"}))
        return result


class CareerPageDetector:
    ATS_HOSTS = {"greenhouse.io": "greenhouse", "lever.co": "lever", "ashbyhq.com": "ashby",
      "myworkdayjobs.com": "workday", "personio.com": "personio", "jobs.personio.de": "personio",
      "smartrecruiters.com": "smartrecruiters"}
    def detect(self, url):
        host = (urlparse(url).hostname or "").lower()
        for domain, name in self.ATS_HOSTS.items():
            if host == domain or host.endswith("." + domain): return name
        return "generic" if url else "unknown"

    def is_board_link(self, url):
        host = (urlparse(url).hostname or "").lower()
        return host in {"boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co",
            "jobs.eu.lever.co", "jobs.ashbyhq.com", "jobs.smartrecruiters.com"} or \
            host.endswith((".jobs.personio.de", ".myworkdayjobs.com"))


class CareerDiscovery:
    """Inspect a company's home page for careers links, with a predictable fallback."""
    PATHS = ("careers", "jobs", "career", "work-with-us")
    def __init__(self, allowed_domains=None):
        self.detector = CareerPageDetector()
        self.allowed_domains = allowed_domains
    def discover(self, company, fetch=False):
        guessed = company.website.rstrip("/") + "/careers" if company.website else ""
        if fetch:
            company.metadata.pop("career_url_confirmed", None)
        if company.careers_url:
            company.ats = self.detector.detect(company.careers_url)
        if company.careers_url and (not fetch or company.ats != "generic"):
            return company
        if not company.website:
            return company
        base = company.website.rstrip("/")
        page = company.careers_url or base
        if fetch:
            try:
                links = self._links(page)
                if page != base:
                    company.metadata["career_url_confirmed"] = True
                direct = next((url for url in links if self.detector.is_board_link(url)), "")
                if direct:
                    company.careers_url, company.ats = direct, self.detector.detect(direct)
                    return company
                if page == base and links:
                    candidate = links[0]
                    company.careers_url = candidate
                    if urlparse(candidate).hostname == urlparse(base).hostname:
                        nested = self._links(candidate)
                        company.metadata["career_url_confirmed"] = True
                        direct = next((url for url in nested if self.detector.is_board_link(url)), "")
                        if direct:
                            company.careers_url, company.ats = direct, self.detector.detect(direct)
                            return company
            except (OSError, ValueError):
                pass
        company.careers_url = company.careers_url or guessed
        company.ats = self.detector.detect(company.careers_url)
        return company

    def _links(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": "GlobalOpportunityRadar/0.1"})
        html = fetch_bytes(req, timeout=6, max_bytes=250000,
                           allowed_domains=self.allowed_domains).decode("utf-8", errors="replace")
        parser = _CareerLinkParser(url)
        parser.feed(html)
        return parser.links


class _CareerLinkParser(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base, self.links = base, []

    def handle_starttag(self, tag, attrs):
        if tag != "a": return
        href = dict(attrs).get("href", "")
        if not href or href.startswith(("mailto:", "javascript:")): return
        url = urljoin(self.base, href)
        if urlparse(url).scheme not in {"http", "https"}: return
        candidate = url.casefold()
        if CareerPageDetector().is_board_link(url) or any(term in candidate for term in ("career", "jobs", "karriere", "stellenangebot", "join-us")):
            if url not in self.links: self.links.append(url)


class ProviderPlaceholder(OpportunityProvider):
    def __init__(self, name): self.name = name
    def search(self, query): return []
