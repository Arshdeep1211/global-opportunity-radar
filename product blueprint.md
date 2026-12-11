# Product blueprint

## Goal
One local tool that discovers companies, jobs, freelance leads, client signals, and tenders across countries. A deterministic controller owns source routing, filtering, deduplication, persistence, and scoring.

## Users and workflows
- Freelancer: discover relevant client leads and public projects without depending on one marketplace.
- Job seeker: find direct company roles and track what changed since the last scan.
- Researcher: export normalized company lists inside a strict geographic radius.

## Functional requirements
1. Company discovery from OSM Overpass, a regional offline OSM extract, or a permitted licensed provider. Explicit center coordinates and Haversine radius filter. Country routing selects China map adapters when configured. Google Maps scraping was removed for the intended public release.
2. Company schema: name, website, category, address, coordinates, distance, country, source, careers URL, ATS.
3. Job discovery from saved companies, career URL discovery, ATS detection, Greenhouse/Lever public APIs, and opt-in JobSpy/freehire. Other ATS integrations have named adapter seams.
4. Freelance discovery from authorized Freelancer API, bounded JSON ingestion for Malt and social/client signals, keyless HN Search client signals, live TED and World Bank public tenders, and a UNGM authorized-feed seam. No account scraping.
5. Hard filters (including expired known deadlines) and deduplication before scoring. Basic operation requires no AI key. A scorer interface permits later AI implementation.
6. SQLite records with first_seen, last_seen, status, source, canonical URL, type, and content fingerprint. Opportunity scans return new or changed records.
7. JSON and CSV export; CLI and local browser dashboard.
8. Configurable country, center, radius, providers, keywords, and output paths.
9. Job-search profile with 7-day freshness (14-day exception only for visibly active postings), free-application and Germany eligibility gates, role-family keywords, and country-by-country evidence checklist. Unknown source facts remain explicitly unverified.
10. Manual source verification records the evidence URL, whether the listing is still open, Germany work eligibility, application cost and check time. Verification expires when source facts change and does not reset save/application status.

## Architecture
`CLI/web → Radar controller → provider adapters → normalization/radius/filters → SQLite → exports/API`. The frontend calls the local API and never holds provider credentials.

## Delivery criteria
- Install from pyproject in a virtual environment.
- `opportunity-radar all --location Munich --radius-km 50` runs.
- `opportunity-radar-web` opens a dashboard with scan controls and records.
- Tests cover radius, routing, normalization, deduplication, and change detection.
- The synthetic offline demo runs twice without network access; the second run reports unchanged leads.
- README states source setup, coverage limits, and commands.

## Current source constraints
JobSpy is an optional external tool. OSM tagging cannot guarantee all legal entities. China map, tenant-specific ATS, and authenticated marketplace integrations require service credentials and provider mapping. Network services can fail or rate limit; errors should be visible while local records remain usable.
