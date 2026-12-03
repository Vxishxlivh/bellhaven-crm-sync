# bellhaven-sync

Keeps the CRM's Bellhaven Senior Living ownership picture in line with Bellhaven's public website.
It does four things:

1. **Scrape** every community from the website: the paginated directory *plus* the home page, which
   links to newly acquired communities that aren't in the directory yet.
2. **Match** each location to CRM accounts and **classify** it. Every needed change becomes a reviewable proposal.
3. **Review**: a local Flask app shows each proposal with its evidence and the CHOW SOP check.
   **Approve** writes to the CRM through the API. **Reject** records why. Nothing writes without approval.
4. **Run daily** (GitHub Actions or cron). Re-runs are safe: a decided proposal is never proposed again.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # put your CRM token in CRM_TOKEN
python -m pytest -q             # 13 tests against a frozen snapshot of the real site + CRM
python -m bellhaven_sync run    # scrape + match + queue (no CRM writes)
python -m bellhaven_sync serve  # open http://127.0.0.1:5000 and review
```

Other commands: `status` (queue counts), `scrape` (dump scraped locations as JSON), `apply-approved` (retry approved items that failed).

## Layout

| File | Role |
|---|---|
| `bellhaven_sync/scraper.py` | Crawls the home page + directory pages, parses detail pages. Aborts if it finds fewer communities than the directory says it lists. |
| `bellhaven_sync/normalize.py` | Normalizes addresses, names and phones, and maps care offerings to CRM care types. |
| `bellhaven_sync/matcher.py` | Pure decision logic: matching, choosing which duplicate survives, the CHOW SOP, building proposals. |
| `bellhaven_sync/store.py` | SQLite state for proposals, decisions and runs. Holds the idempotency rules. |
| `bellhaven_sync/applier.py` | Applies an approved proposal after checking for drift, re-checking the SOP with fresh data, and making sure a create can't run twice. |
| `bellhaven_sync/app.py` | Review UI: queue, decisions history, match report, "run now" button. |
| `.github/workflows/daily-sync.yml`, `deploy/crontab.txt` | Daily schedule. |
| `tests/` | Snapshot fixtures (site + 121 accounts + 67 contacts), fake CRM, tests. |

See **WRITEUP.md** for the matching approach and the judgment calls behind it.
