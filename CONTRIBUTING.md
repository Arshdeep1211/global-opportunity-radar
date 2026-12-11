# Contributing

Contributions are welcome after the public repository is published. Open an issue describing a bug or proposed provider before making a large change. Keep provider adapters deterministic and make every fetched field traceable to its original source.

For code changes:

1. Use a supported Python version and install the project as described in `README.md`.
2. Add a focused test for changed behavior, especially normalization, filtering, persistence, or network boundaries.
3. Run `python -m unittest discover -s tests -v` and check browser JavaScript with `node --check src/opportunity_radar/web/app.js` when editing it.
4. Explain source rights, rate limits, authentication, and data retention for any new provider. Do not add scraping that violates a source's terms or bypasses access controls.
5. Keep secrets, personal data, generated databases, and exports out of commits.

Please report security issues privately as described in `SECURITY.md`.
