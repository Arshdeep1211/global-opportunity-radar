# Global Opportunity Radar

Security scope and open release gates are documented in [THREAT_MODEL.md](THREAT_MODEL.md), [SECURITY_AUDIT.md](SECURITY_AUDIT.md) and [ROADMAP.md](ROADMAP.md).

License: MIT. The [public source repository](https://github.com/Arshdeep1211/global-opportunity-radar) is for local use and contributions; hosted deployment is not approved. Remaining security and source-rights work is tracked in [ROADMAP.md](ROADMAP.md), [SECURITY_AUDIT.md](SECURITY_AUDIT.md), [DATA_SOURCES.md](DATA_SOURCES.md), and [ARCHITECTURE.md](ARCHITECTURE.md). See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) before contributing or reporting a vulnerability.

A local, deterministic opportunity scanner for companies, jobs, freelance leads, client signals, and public tenders. A single Python controller routes provider calls in configured order. Providers return normalized records; code performs radius checks, deduplication, hard filtering, change detection, optional keyword scoring, and persistence. No autonomous agents or API keys are required for the basic CLI.

![Synthetic demo dashboard showing source health and review queue](docs/screenshots/demo-dashboard.png)

The screenshot uses invented sample data. See [the two-minute demo](docs/DEMO.md) to reproduce it locally.

## Setup

Requires Python 3.9+ for core scans. Python 3.11+ is recommended. Upgrade pip in a new virtual environment before installing; macOS Python 3.9 may ship an older pip that cannot install this `pyproject.toml` project in editable mode. The synthetic demo needs only the core package; JobSpy is optional and disabled in the live Munich sample.

```bash
cd global-opportunity-radar
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -e '.[osm]'
```

## Run

Try the fully offline synthetic demo first. It needs no API keys or optional packages:

```bash
opportunity-radar --config config/demo.json all --location Munich --radius-km 50
opportunity-radar --config config/demo.json all --location Munich --radius-km 50
opportunity-radar-web --config config/demo.json
```

The first scan finds two nearby example companies, admits one freelance example and filters one unpaid example. The second reports the admitted lead as unchanged. `samples/` contains invented names and addresses, no real people or opportunities; its links are intentionally absent. Use the Munich config below for live sources.

```bash
python scripts/update_osm_extract.py  # once before the first live Munich company scan
opportunity-radar companies --location Munich --radius-km 50
opportunity-radar jobs
opportunity-radar freelance
opportunity-radar all --location Munich --radius-km 50
opportunity-radar digest --days 7 --output outputs/weekly-digest.md
opportunity-radar data backup --output outputs/radar-backup.sqlite3
opportunity-radar-web
```

The sample also scans the keyless Arbeitnow EU jobs feed. Its first page includes listings from its German, UK, French, Swiss and Dutch sites. Listings link back to Arbeitnow as its API terms require. The feed is cached locally for six hours; remote eligibility remains unverified until checked on the original listing. The sample job-title gate keeps generic words in descriptions from admitting unrelated jobs; edit `filters.include_job_title_keywords` for your target roles.

The dashboard opens at `http://127.0.0.1:8765` and can launch scans or show saved records. It is a local-only server: scans require a session token and local origin, and only one scan runs at a time. It refuses public-network binding. Keep the terminal in the project directory so the sample config and relative data paths resolve correctly.
The `digest` command writes a local Markdown summary of screened leads, saved/proposed items and source failures. Run a scan first; an empty database produces an empty digest.
`data backup` creates a private SQLite snapshot (owner-only permissions) and refuses to overwrite an existing file. To remove local records, review decisions, saved searches and caches, run `opportunity-radar data clear --confirm DELETE`. This clears the configured database and vacuums it; it does not remove backups, exported files or operating-system snapshots. Keep backup files private.
A known deadline before today is a hard rejection; an unavailable or unparseable deadline stays unverified and needs a source check. Scan results report counts by filtering reason. Filtered listings are retained with `rejected` status for inspection under **All states**; they never enter the default Active queue or digest. Public source timeouts are reported as source errors, not as an empty successful search.

Optional structured hard filters in `filters` are `allowed_countries` (names or ISO codes), `allowed_work_types`, `allowed_languages`, `excluded_seniorities`, and `excluded_title_keywords`. Example: `{"allowed_countries":["Germany"],"allowed_work_types":["freelance","contract"],"allowed_languages":["English"],"excluded_seniorities":["senior"],"excluded_title_keywords":["senior"]}`. Known mismatches are rejected before scoring. Title and seniority exclusions do not reject a junior role merely because its description mentions senior colleagues. A missing or unrecognized source fact is kept for review rather than guessed. Country filters use the listing country, so leave this rule unset when searching worldwide for remote work from Germany.

Enter a full country name such as `Germany` in the dashboard, or use a standard ISO code such as `DE`. The CLI accepts either form with `--country Germany`; if omitted, it uses the selected location's configured country. Country codes are stored consistently in the database, while the dashboard displays full names. Add coordinates for new locations in the config before scanning them.

You can instead run `python -m opportunity_radar.cli ...`. The sample Munich config includes coordinates so no geocoder is needed. Override the center with `--latitude` and `--longitude`, or add another location to `config/munich.json`.

Scans write SQLite to `data/opportunities.sqlite3` and current scan JSON/CSV exports under `outputs/`. The database, exports and digest are created with owner-only permissions; opening an existing database tightens its file permissions. Check and restrict older exports made before this update, since they are only tightened when rewritten. CLI and dashboard scan responses show concise counts and errors; use `--full-results` on the CLI or the exports for every record. The output reports new, changed, unchanged and filtered counts for opportunity scans. Records have first/last seen timestamps, source, canonical URL, status, and opportunity type.

Use **Add a job or freelance project from another site** to save a listing from Malt, LinkedIn or another source. Enter its original HTTPS link, title, and any known facts; the app does not visit the link or fabricate a posting date. The lead appears under **Saved**, even if a current screening rule excludes it from Active. Duplicate links preserve the existing record and its review state.

Use **Import freelance project alert** to paste a plain-text German Freelancermap or freelance.de project recommendation email. The local parser recognizes up to 20 listings, removes tracking query strings, and imports them into Saved without storing the original email or following its links. Unknown posting dates remain unknown; check availability and application costs on the listing.

In **Review details**, use **Your review notes and next action** to record fit, location or language requirements, application details and follow-up tasks. Notes are stored locally and independently of source data; scans and status changes preserve them. They do not establish verified eligibility or application cost.

Use the review queue's city or country filter to narrow saved job and freelance listings by source-reported location. This is independent of the company scan radius; a location match does not establish remote or work eligibility. Active hides submitted, blocked and dismissed records; they remain accessible through their individual review states or All states. The digest also excludes these actioned or blocked leads.

**Edit your search profile** changes the local keyword and title lists, exclusions, posting-age limit and eligibility/cost switches. Tender-specific include/exclude title lists let you narrow procurement results without affecting jobs or freelance projects. Overrides are stored in the configured SQLite database and apply to the dashboard and CLI. Other configuration fields, source credentials and network endpoints are not editable through the panel. Clearing the database also clears overrides.

The keyword fit view explains which configured ranking terms matched a listing and how many ranking terms were considered. The score is a deterministic fraction of those terms, not a probability of getting hired. Filtered leads are not ranked; the dashboard recomputes the score for currently eligible records.

## Sources and configuration

For wider job coverage, set `jobs.arbeitnow_pages` to 2 or 3. The official API supports pagination of up to 300 listings per page; the default is one page and the app caps each scan at three. Results are cached for six hours per page-count setting, and every listing still passes the configured screening rules.

### Companies

The Munich sample uses a local OSM regional extract. Download it once with `python scripts/update_osm_extract.py`, then company scans run without Overpass. All returned points are filtered against the exact Haversine radius and deduplicated before saving. This is not an exhaustive legal-entity census. The Google Maps scraper integration was removed because its data rights are unsuitable for the intended public release.

A search radius can cross a border. Company country is recorded only when the source supplies it (for OSM, `addr:country`); otherwise the dashboard says **Country unverified** and stores the search center country separately as context. Older OSM records created before this change are also labelled unverified unless their original tags contain country evidence. Confirm the location on the source before applying a country-specific rule.

China country routing tries separate Amap and Baidu placeholders, then a country-matched OSM extract if configured. The Munich sample maps its Oberbayern extract only to `DE`, so China scans do not silently reuse German data. The two map providers require licensed keys and coordinate-system handling before they can return results. Change `companies.china_providers` to control this order. Add country registry providers by implementing `CompanyProvider`.

The legacy Overpass adapter remains available only when explicitly configured. Public instances are capacity limited and unsuitable for production. Hosted mode requires a local extract or a controlled/contracted endpoint and refuses known public Overpass instances. The controlled flag is an operator assertion and cannot verify ownership. A hosted service still needs authentication and operational work described in `ROADMAP.md`. Respect OSM attribution/licensing requirements. Public Nominatim is intentionally not used as a generic search/geocoding backend.

For offline company scans, install `python -m pip install -e '.[osm]'` and obtain a regional `.osm.pbf` or `.osm` extract from a source whose terms permit your use. Set `companies.osm_extract_files` to a country-to-path mapping, for example `{"Germany":"data/osm/oberbayern-latest.osm.pbf","Austria":"data/osm/austria-latest.osm.pbf"}`. Country names and ISO codes both work. With this mapping, a country without a file does not reuse another country's extract. The legacy single `companies.osm_extract_file` setting remains supported when no mapping is present. The provider streams named `office` and `company` nodes and ways, applies the requested radius before saving, and records the extract's file modification time and OSM attribution. Re-download extracts on a schedule appropriate to your use; a scan of an old file does not establish that its companies are current. Relation-only features are not included. Hosted mode accepts these paths without a public Overpass service, but the operator still needs a lawful extract supply, refresh process, and the other hosted controls in the roadmap. The release ZIP contains no third-party extract.

The default Munich config and `config/munich-offline.json` use Geofabrik's Oberbayern regional extract. On a networked machine, run:

```bash
python -m pip install -e '.[osm]'
python scripts/update_osm_extract.py
opportunity-radar companies --location Munich --radius-km 50
```

The refresh command uses a fixed [Geofabrik Oberbayern download](https://download.geofabrik.de/europe/germany/bayern/oberbayern/index.html), streams at most 600 MB over HTTPS, verifies the publisher's MD5 transfer checksum, and atomically replaces a valid older file only after verification. MD5 here detects transfer errors; it is not a substitute for HTTPS source authentication. The local extract is excluded from Git and the ZIP. Refresh it before relying on company coverage; the regional file is not appropriate for China or a city outside Oberbayern.

For company scans without Overpass, obtain a geocoded CSV you are licensed to use. It needs `name,latitude,longitude` columns; optional columns are `source_id,website,category,address,country,careers_url`. Copy the Munich config, set `companies.providers` to `["licensed_csv"]`, and add `companies.csv_file`, `companies.csv_license`, and `companies.csv_attribution`. The source rejects missing provenance, files over 10 MB, and more than 50,000 rows. The controller still applies the requested radius and deduplicates companies. Hosted mode accepts this source without an Overpass endpoint, but still needs the account, privacy, and operations work in the roadmap. The release ZIP does not include third-party company data.

The dashboard can search records and track each opportunity as new, saved, proposed, submitted, blocked, or dismissed. Listings not confirmed by a scan for 14 days show a freshness warning. A lead absent from its source's latest successful batch is also labelled; omission from a limited batch does not prove that the listing closed. Confirm availability on the original source before applying. Review state is stored separately from source data, so rescanning does not undo a user's decision. The default Active view applies the current screening profile to saved opportunities; older or mismatched records remain available under All states with the exclusion reason. Unknown eligibility or application cost is shown as needing review. **Download shortlist** exports saved and proposed opportunities that pass the current screening rules as CSV; spreadsheet formula prefixes in source text are escaped. Source health shows each enabled provider's latest outcome (`ok`, `empty`, `rate limited`, `error`, or `not configured`), raw return count, last attempt, and last successful run. HTTP 429 responses are labelled rate limited; the app does not automatically retry them. Retired company sources remain in SQLite history but are omitted from current source health.
For a listing with an HTTPS source link, expand **Review details** and record whether it is open, can be worked from Germany, and is free to apply to. This is a manual source check by you, not an automatic claim from a provider. The app marks a lead verified only when all three answers are positive, and saves the evidence URL and check time separately from the review status. Use **Filter source check** to see verified leads or those still needing review. A positive check expires after seven days or when source facts change. A recorded closed, paid, or ineligible listing stays blocked until its source changes or you clear the check. These negatives are applied by the relevant hard filters before scoring. The shortlist CSV includes verification state and check time. Existing databases will report a source change once after upgrading because source fingerprints now exclude derived score and review fields.
Scan CSV exports also escape spreadsheet formulas from provider text. A source marked `not configured` was not queried, while `empty` means it was queried successfully and returned no records. Malformed local JSON feeds are reported as source errors.
The queue shows 100 records at a time and can sort by discovery date, posting date, fit score or title. Expand **Review details** to inspect source evidence, timestamps, eligibility, cost and the original description. The default Active view applies current company source/category rules too: legacy records from removed sources such as Google Maps are visible only under All states with an exclusion reason.
The **Saved searches** panel stores up to 20 named scan settings in the local SQLite database. Choose a search and select **Use search** to restore its location, country, radius, scan type and optional coordinates; then run the scan. Saving a name again updates it, and **Remove** deletes the selected saved search. Saved searches contain settings only, not API credentials.

For a city outside the sample configuration, enter the country and its latitude/longitude under **Searching another city?** in the dashboard, or pass `--latitude` and `--longitude` to the CLI. The app validates coordinate ranges, shows the center used, and filters company results to the selected radius. If you operate or contract a Nominatim-compatible geocoder, add `"geocoding": {"kind": "controlled", "endpoint": "https://your-authorized-geocoder.example/search"}` to your local config. The app then resolves cities entered without coordinates, requires an exact city and country match, and caches the result in SQLite. Verify the displayed center before relying on a scan. The sample has no geocoder endpoint. The [public Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/) does not permit treating its donated service as a generic geocoding backend for this app; its public endpoint is explicitly rejected.

### Jobs

Career URLs can be supplied in company records. Each scan checks up to `jobs.career_site_checks` company sites (15 in the Munich sample), rotating through unchecked sites and then the oldest checks. Discovery inspects the home page and one linked careers page for an ATS board; otherwise it proposes `/careers`. A full pass over thousands of companies takes many scans, and a site without a discoverable link needs a supplied career URL. ATS detection recognizes Personio, Workday, Greenhouse, Lever, Ashby, and SmartRecruiters hosts. Greenhouse and Lever public postings adapters infer their board/site identifier from a detected link, or use the configured company-name override. Lever routes EU career boards to its EU API, normalizes millisecond timestamps, and carries published country, commitment and workplace type fields; unknown dates and eligibility remain unverified. Personio, Ashby and SmartRecruiters have direct adapters. The `generic` provider reads published [Schema.org JobPosting](https://schema.org/JobPosting) JSON-LD only from careers pages reached successfully; guessed `/careers` paths are not treated as confirmed pages. Pages without this markup or a discoverable ATS board may return no jobs. Workday remains a detection-only placeholder because its browser-facing CXS endpoint is undocumented for public API use and may challenge automated requests. The sample does not enable JobSpy by default; install the `jobs` extra and review downstream site rights before opting in. Freehire remains an optional local JSON provider.

### Freelance and public tenders

Hosted configurations require documented approved use for every enabled external job and freelance source, including JobSpy and imported marketplace feeds: add `source_agreements.<source> = {"approved_use":"hosted","reference":"<contract or applicable license identifier>"}`. Career-page discovery and generic job-page reads additionally require `jobs.career_site_allowed_domains`, an operator-approved list of hostnames. These settings record the operator's decisions; they cannot verify legal rights or replace an outbound firewall. The local sample remains usable for personal research. See [DATA_SOURCES.md](DATA_SOURCES.md) for source terms and [ROADMAP.md](ROADMAP.md) for the remaining hosted controls.

Hacker News client signals use the [HN Search API](https://hn.algolia.com/api) when no local `hacker_news.json` ingestion file is present. The sample searches recent `SEEKING FREELANCER` comments and client-request stories, at most 20 hits per phrase, and caches results for six hours. It discards generic matches and freelancer self-promotions. The HN discussion is the evidence URL. These are possible leads for manual review, not verified open projects; a precise scan may return none. Adjust `freelance.hacker_news.queries` to your niche. Local notification files are limited to 5 MB each.

Freelancer.com adapter searches the official active-project API. Set an OAuth token in the environment variable named by `freelance.freelancer.token_env` (default `FREELANCER_API_TOKEN`); configure optional search fields in `freelance.freelancer.params`, for example `{"query":"python","limit":20}`. Tokens in JSON configuration are rejected. The adapter only sends tokens to the exact official active-project endpoint. Without a token, the provider is reported as unconfigured. Malt notification/email imports, PeoplePerHour, Workana, LinkedIn client signals, and optional Hacker News imports use a simple JSON ingestion interface. Put arrays of records in the configured files. Example:

```json
[{"title":"Build a data pipeline","url":"https://example.org/project/123","description":"Python ETL contract","country":"DE","posted_at":"YYYY-MM-DD","deadline":"YYYY-MM-DD","work_type":"freelance","remote_eligibility":"eligible_from_germany","language":"English","rate":"€500/day","application_cost":"free","source_evidence_url":"https://example.org/project/123"}]
```

TED uses the official keyless v3 Search API. The Munich sample searches active German notices containing “software” and saves the latest 20; edit `freelance.tender_feeds.ted.query` in the JSON config to change it. World Bank uses its public procurement notice API for open expressions of interest worldwide; set `freelance.tender_feeds.world_bank.limit` to change the batch size. UNGM needs an authorized feed URL or an OAuth-enabled adapter; its official API requires credentials. No account scraping is attempted.

## Filters and scoring

The Munich profile targets AI/digital transformation, business analysis, requirements, process improvement, IT project coordination/PMO, product operations, strategy, BI, public-sector digitalization, and selected engineering projects. The deterministic gates run before scoring: exclude the configured internship, unpaid, volunteer, commission-only and seniority terms in titles, descriptions, work type, seniority and rate; require a posting date within 7 days (up to 14 only when source metadata explicitly marks `active_recent`); and exclude explicitly paid/credit/subscription application routes or explicit ineligibility from Germany. Unknown eligibility and application cost are retained as `unverified` labels rather than guessed. Sources that omit a posting date are filtered until their adapter supplies one. Canonical URL (or a stable fallback key) deduplicates records. `scoring.mode = "keyword"` ranks only records that pass the gates; `none` disables it. `Scorer` and `AIScorer` define the optional model extension.

Opportunity records now have explicit fields for deadline, work type, seniority, remote eligibility, language, rate, application cost, and source evidence URL. Providers leave unknown fields blank. Greenhouse, Lever, Ashby, SmartRecruiters and Personio company boards have direct adapters; Ashby unlisted jobs are excluded. Personio reads the company's published XML feed with a size limit and preserves its `createdAt` date. The sample also enables Remotive's public remote-jobs API with a six-hour SQLite cache; listings retain Remotive as source and link to the original Remotive page. Remote work eligibility remains unverified until a person checks the listing. Remotive asks API users to fetch at most four times a day, link back, and not syndicate jobs to third-party boards; its public listings are delayed by 24 hours. JobSpy remains optional and is disabled in the sample config because use of downstream sites needs a separate rights review. For Greenhouse, an update timestamp is stored as update metadata and is not treated as the original posting date.
The optional freehire fallback reads a local JSON export via `jobs.freehire_file` when `freehire` is added to `jobs.providers`. Accepted shapes are an array of jobs or `{"jobs": [...]}`. The app no longer launches a configured freehire command.

`search_profile` records the agreed country sweep: at least five qualified Germany opportunities, then one to three in each other named country where verified matches exist (UK, Belgium, Denmark, Sweden, Italy, Spain, Portugal including Lisbon, Austria, Switzerland, France, Norway, South Korea, Japan, China, US, Canada, plus country-by-country Africa searches). Each candidate should retain client country, work location/eligibility, original date, rate, fit rationale, direct application link, cost/restriction, and application state. This profile guides a human-reviewed sweep; it does not make the current providers an exhaustive global job board.

## Tests

```bash
python -m unittest discover -s tests -v
```

For a source release, run `python scripts/build_release.py`. It creates a deterministic ZIP and SHA-256 checksum under `dist/`, including documented source, sample configs, tests, and repository metadata. Databases, local extracts and exports are excluded. Core runtime dependencies are pinned by Python version (pycountry 24.6.1 on 3.9 and 26.2.16 on 3.10+, plus defusedxml 0.7.1). CI checks Python 3.9 and 3.11, JavaScript syntax, medium/high Python security findings with Bandit, Git history for secrets with Gitleaks, the release archive, and known vulnerabilities in core and optional job dependencies.

## Current integration limits

- Company coverage depends on OSM tagging and the regional extract's geographic coverage. The default Munich scan needs the Geofabrik download once and does not contact Overpass during scanning.
- Extract refresh, jobs and tender network scans require internet access and may be rate limited. The repository tests use fake providers and need no network.
- China maps, most ATS-specific tenant integrations, LinkedIn access, UNGM, and several marketplaces are intentionally placeholders or ingestion adapters, not claimed turnkey live scrapers.
- Marketplace APIs, pricing, terms, available endpoints, and coverage can change. Use approved credentials and review each service's current terms before enabling a provider.

## Upstream documentation reviewed

- [OSM Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/)
- [Greenhouse Job Board API](https://docs.greenhouse.io/job-board)
- [Lever Postings API](https://github.com/lever/postings-api)
- [Ashby public job posting API](https://developers.ashbyhq.com/docs/public-job-posting-api)
- [SmartRecruiters Posting API](https://developers.smartrecruiters.com/docs/endpoints)
- [Personio open positions XML feed](https://developer.personio.de/docs/retrieving-open-job-positions)
- [Remotive public API and terms](https://github.com/remotive-com/remote-jobs-api)
- [Freelancer developer API](https://developers.freelancer.com/)
- [TED API Search documentation](https://docs.ted.europa.eu/api/latest/search.html)
- [UNGM Developer Center](https://developer.ungm.org/)
- [World Bank procurement opportunities](https://www.worldbank.org/ext/en/what-we-do/project-procurement/for-suppliers)
