# Security policy

This repository is a local research tool. Its built-in web server binds to loopback and is not intended to be exposed to the internet. Hosted deployment is not supported until the roadmap's authentication, source capacity, privacy, and external review requirements are met.

If you find a vulnerability, avoid publishing exploit details in an issue. Contact the maintainer through the private contact method on their GitHub profile and include the affected version, reproduction steps, and impact. Do not include real API tokens, private opportunity data, or personal information in reports.

Supported version: the latest tagged release when one exists. Before the first release, security fixes are made on the main development branch. There is no guaranteed response time or security certification.

Security boundaries: configurable public HTTPS requests are size bounded, reject nonpublic DNS results and redirects, and pin the connection to the validated address while verifying TLS against the original hostname. Environment proxy settings are ignored for provider requests. A hosted service still needs an outbound network policy and independent review. Credentials belong in environment variables or a secret manager, never committed configuration. See `SECURITY_AUDIT.md` for remaining work.
