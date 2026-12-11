# Targeted OWASP ASVS review

Reviewed against [OWASP ASVS 5.0.0](https://github.com/OWASP/ASVS/tree/v5.0.0). This is a targeted code review of the single-user local app, **not** a claim of ASVS conformance or an external audit. Hosted service controls remain out of scope until that service exists.

| Requirement | Local evidence | Status and limit |
|---|---|---|
| V1.2.10 (CSV and formula injection) | `shortlist.safe_cell` is used by the shortlist, scan CSV and storage export. It prefixes formula characters and tab/null-leading fields; `csv.writer` handles quoting. `test_spreadsheet_control_prefixes_are_escaped` and `test_scan_export_escapes_spreadsheet_formulas` cover this path. | Implemented for current CSV exports; spreadsheet-specific behavior should be checked when adding new formats. |
| V1.3.6 (SSRF) | `safe_network` requires HTTPS on port 443, rejects credentials, redirects and nonpublic DNS answers, disables proxies, pins the checked IP for TLS, and bounds response size and time. Official API adapters restrict domains. Hosted career discovery and generic page fetches require operator-approved domains. `test_network_uses_validated_ip_and_original_tls_host` covers DNS pinning. | Partly met: a hosted deployment still needs allowlists for other configurable endpoints and an egress firewall. |
| V3.5.1 (cross-origin sensitive actions) | `web.py` rejects non-loopback clients and unexpected Host/Origin values and requires a per-process token for POST. `test_local_dashboard_rejects_untrusted_hosts_and_clients` checks local boundary behavior. | Local-only control; a hosted version needs authenticated sessions and a production CSRF design. |
| V4.1.1 (response media types) | Dashboard HTML, CSS, JS, JSON and CSV handlers send matching Content-Type headers with UTF-8. | Reviewed in code; no full HTTP conformance suite. |
| V5.3.2 (file path handling) | Release ZIP uses an explicit manifest and rejects symlinks. Local exports use caller-selected paths and owner-only creation. | Local user is trusted to select paths; a hosted API must never accept arbitrary output paths. |

Open gates: complete provider contract validation, the first public CI run, a clean GitHub checkout, and independent security/privacy review before any hosted trial. See [SECURITY_AUDIT.md](SECURITY_AUDIT.md) and [ROADMAP.md](ROADMAP.md).
