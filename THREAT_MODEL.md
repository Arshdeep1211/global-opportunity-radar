# Threat model

Status: local release review, 9 December 2026. Scope is the single-user CLI and loopback dashboard. This document is a design review, not an external audit or an OWASP ASVS certification.

## Assets and trust boundaries

| Asset | Boundary | Main risk |
|---|---|---|
| Local SQLite database, exports and backups | Provider data enters local storage; local users and processes can read files | Sensitive leads, notes or client details leak through files or a release archive |
| Optional API tokens | Environment variable enters one provider request | Token leaks into config, logs, remote endpoints or Git history |
| Dashboard actions | Browser sends requests to a loopback HTTP server | Another website or machine triggers scans, changes reviews or reads records |
| Provider fetches | Untrusted URLs and responses cross from the internet into the process | SSRF, DNS rebinding, oversized responses, malformed records or misleading listings |
| Source rights and provenance | External source terms govern collection and redistribution | Unauthorized scraping, retention or commercial reuse |

The operator controls configuration and the local machine. Provider responses, company websites, imported JSON, CSV rows and browser-originated requests are untrusted. A compromised local account or malware with filesystem access is outside the local server's protection boundary.

## Current controls and remaining risks

| Threat | Current local control | Remaining work before hosted use |
|---|---|---|
| Browser cross-origin actions and DNS rebinding | Loopback binding, loopback client and host checks, origin check, per-process session token on POST, bounded request body, one-scan lock | Authenticated accounts, tenant authorization, production CSRF/session design and request rate limits |
| Provider SSRF and response abuse | HTTPS only; public DNS results pinned to the connection; private/nonpublic addresses, redirects and environment proxies rejected; time and response size limits; official API domain restrictions; hosted career discovery requires approved domains; one retry on 502/504, none on 429/503 | Egress firewall, allowlists for remaining configurable endpoints, per-source polling budgets, broader malformed-response tests and monitoring |
| Token disclosure | Freelancer token comes from an environment variable; JSON token rejected; token-bearing request restricted to the official endpoint; release script excludes local data | Managed encrypted secrets, rotation, scoped credentials, log review and hosted secret access policy |
| Poisoned or stale opportunity facts | Normalized records, hard filters before ranking, original source/evidence, separate user review and verification states, seven-day expiry for positive manual checks | Source-specific contract validation, freshness policy, reviewer accountability and false-positive measurement |
| Data and backup leakage | Local database is ignored by Git and excluded from ZIP; database, exports, digest and backups use owner-only files; explicit clear operation; CSV exports escape spreadsheet formulas | Per-account retention, deletion/export controls, encryption and backup restore testing |
| Source rights | Google Maps scraper removed; local Geofabrik OSM extract replaces public Overpass in Munich sample; hosted mode requires an agreement reference for each enabled external job and freelance source | Validate the recorded rights, attribution, retention and redistribution terms for every hosted source; counsel/operator sign-off |
| Supply-chain compromise | Pinned direct runtime dependencies, CI tests, Bandit, dependency audit and Gitleaks workflow | Successful first CI run, transitive lock, dependency update response process and independent review |

## Release decisions

The CLI and dashboard are intended for one trusted local user. Do not bind the development server to a public interface or expose it through a proxy. The code rejects non-loopback binding, but that is not a substitute for hosted authentication or network controls. Imported records can be wrong or malicious; review source evidence before applying, contacting a client or redistributing a listing. A source agreement field records an operator assertion, not proof of legal rights.

The public repository passed a clean local ZIP install, source-tree comparison with the local checkout, secret scanning and GitHub CI on Python 3.9 and 3.11 on 11 December 2026. Its license and data-source limitations are documented. Before a hosted trial, complete the Release 4 controls in [ROADMAP.md](ROADMAP.md), conduct an external security and privacy review, load test the worker and storage design, and establish an operated data-source capacity plan. Those hosted gates remain open.

See [SECURITY_AUDIT.md](SECURITY_AUDIT.md) for issue-level evidence and [SECURITY.md](SECURITY.md) for reporting instructions.
