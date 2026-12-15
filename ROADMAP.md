# Product roadmap

## Current baseline

The public source release includes a local CLI and dashboard for company, job, freelance and tender scans. SQLite stores records and change history. Providers vary in completeness; some are placeholders or require credentials. This is a local-use product, not a security-certified hosted service or an exhaustive search service.

### Local release verification — 15 December 2026

A fresh clone of public commit `9f1068c85bc25f218f644876a64a277903047a09` installed in an isolated Python 3.11 environment and passed 92 tests (one optional OSM test skipped in the core-only install). The documented synthetic scan found two companies and one matching freelance opportunity. An isolated local HTTP acceptance run exercised scan, profile rescreening, review state and notes persistence, manual lead insertion/deduplication, and rejection of an unauthorized mutation. The release archive SHA-256 matched the local download. This establishes the tested local workflow; an independent new-user usability trial and the hosted prerequisites below are not established. The hosted phase is deferred for personal use.

## Release 1: trustworthy local search

- Replace keyword-only matching with structured fields: work type, seniority, country, remote eligibility, language, posting date, deadline, rate, application cost and source confidence.
- Separate **verified**, **unverified** and **rejected** leads. Never infer free application or Germany eligibility from a missing field. Show the original source and evidence for every claim.
- Search, sort and filter saved records; add save, dismiss and application status controls. Preserve user decisions across scans.
- Improve provider health reporting: last success, coverage, errors, rate limits and stale data. Distinguish an empty source from a failed source.
- Add country-aware location entry and geocoding with clear attribution; ensure a new city can actually be scanned after entry.
- Fix the current frontend/backend mismatch where the UI can show older saved records that do not meet newly configured filters.
- Acceptance: a user can reproduce why a lead passed, failed or needs review; repeated scans do not revive dismissed leads.

## Release 2: safe public repository

- Review every provider's terms and data license. Remove the Google Maps scraper from the default public build unless its use and stored outputs are authorized. Provide licensed API or OSM-based options.
- Use a restricted, documented provider interface. Validate URLs and block local/private-network destinations before any configurable fetch; limit redirects, response size and time.
- Keep API tokens out of JSON config and logs. Use environment variables or a local secret store; provide a safe example config and secret scanning.
- Harden the local server: loopback binding by default, origin/CSRF protection for scan requests, bounded inputs, scan concurrency limits and clear errors. Do not expose the development server directly to the internet.
- Add dependency pinning, automated dependency checks, static analysis, provider contract checks, and a reproducible release archive.
- Publish README, architecture, threat model, data-source matrix, license, contribution guide, security policy and sample dataset with no personal data.
- Acceptance: clean install and scan from a new machine; security review against OWASP ASVS; no secrets or private data in the repository.

## Release 3: polished portfolio app

- Refine dashboard navigation, responsive layout, accessibility, empty/error states and loading progress.
- Add opportunity detail views with source evidence, fit rationale, freshness, eligibility, cost and next action.
- Add saved searches, review queue, CSV export of a shortlist and a concise weekly digest generated locally.
- Publish screenshots, a short demo and a public roadmap. Keep the app runnable without paid APIs.
- Acceptance: a new user understands setup and completes a search and review without developer help.

## Release 4: hosted product trial

- Only after source rights and user demand are established: move scans to background workers, add authenticated accounts and tenant isolation, encrypted secrets, rate limits, audit logs, backups and deletion/export controls.
- Establish an operator-owned data source and capacity plan; public Overpass instances are not a production backend.
- Conduct an external security review, load test and privacy review before inviting paying users.
- Measure qualified leads saved, leads acted on, false positives and return usage before choosing pricing.
- Acceptance: a small invited group can use the service reliably and safely; commercial launch is a separate decision.

## Immediate order

1. Source and security audit of the current repository, with issue list ranked by impact.
2. Structured opportunity schema and review states.
3. Search/filter UI and evidence display.
4. Provider cleanup and public repository package.

Security target: [OWASP ASVS 5.0.0](https://asvs.owasp.org/). This roadmap is a plan; each acceptance criterion requires evidence before its release is called complete.
