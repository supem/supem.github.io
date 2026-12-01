# Google Scholar synchronization

The scheduled job runs in this repository's GitHub Actions, not on a server
operated by the assistant. It uses SerpApi's Google Scholar Author API for
profile `S4HPuI4AAAAJ`. It does not scrape Google Scholar directly or fall back
to direct scraping when the API fails.

## One-time setup

1. Register for the [SerpApi Free plan](https://serpapi.com/pricing) and obtain
   your API key from its dashboard.
2. Open this repository's **Settings > Secrets and variables > Actions** and
   add a **repository secret** named `SERPAPI_API_KEY`.
3. Open **Actions > Sync Google Scholar > Run workflow**. Inspect the fetch
   and repository-push results, then check the separate Pages deployment.

The key is passed only to the fetch step through an environment variable.
Do not commit it to the repository or paste it into chat. If no key has been
configured, the job fails with `missing_api_key` and preserves the last data.

## Schedule and quota

The cron expression requests a run every six hours. GitHub can delay or drop
scheduled runs; it is not a real-time schedule. One run normally needs one API
request for this profile. Four daily runs normally use 124 successful requests
in a 31-day month. Code-push triggers, manual runs, reruns and retries can add
requests to that baseline.

As checked on 2026-12-01, SerpApi's Free plan includes 250 searches per month.
The implementation does not subscribe to a paid plan or enable paid renewal.
Temporary connection/server errors get at most three attempts; authentication
and quota errors stop immediately. Provider availability and its free quota
still apply. See [pricing](https://serpapi.com/pricing) and the
[Author API documentation](https://serpapi.com/google-scholar-author-api).

## Verification and failure handling

The response must identify the correct author and contain a completed result,
all three profile metrics, valid distinct article IDs and a complete article
list. The API's processing timestamp is retained. Older snapshots, truncated
lists and invalid responses cannot overwrite the current data. API keys and
raw API errors are excluded from saved data and logs.

The sync writes `data/scholar.json`, updates the HTML citation count and hidden
snapshot timestamp, and records fetch health in `data/scholar-status.json`.
The browser renders the full paper list from the snapshot. On failure, the
last verified snapshot remains available. The status file records collection,
not proof that a later Git push or Pages deployment succeeded. The Actions
summary reports fetching and repository publication separately; Pages has its
own deployment run. None of this operational text is added to the public page.

The original direct-fetch mode remains available only as an explicit local
choice: `python scripts/sync_scholar.py --provider scholar`. The scheduled
workflow always selects `--provider serpapi`.
