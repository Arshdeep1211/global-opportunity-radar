# Two-minute synthetic demo

This walkthrough uses invented companies and leads. It needs no API token, network source, or regional OSM extract.

1. Install the core package from the repository root:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   python -m pip install --upgrade pip
   python -m pip install -e .
   ```

2. Scan twice to see change detection:

   ```bash
   opportunity-radar --config config/demo.json all --location Munich --radius-km 50
   opportunity-radar --config config/demo.json all --location Munich --radius-km 50
   ```

   The first clean scan stores two nearby companies and one admitted freelance example; one unpaid example is excluded. The second scan reports the admitted lead as unchanged.

3. Open the dashboard:

   ```bash
   opportunity-radar-web --config config/demo.json
   ```

   Visit `http://127.0.0.1:8765/`. The source-health panel distinguishes successful sources from adapters without a configured board. In the review queue, open **Review details** to inspect source facts, then change **Review status** to **Saved**. The choice remains after another scan. Use **All states** to inspect the excluded example.

4. Choose **Download shortlist** to export admitted saved leads. The demo deliberately has no real application links.

The [dashboard screenshot](screenshots/demo-dashboard.png) was captured from this synthetic configuration. For live use, follow the Munich source setup in the main [README](../README.md) and review every listing at its original source before acting.
