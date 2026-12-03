"""Daily pipeline: scrape -> pull CRM -> match -> queue proposals.

Never writes to the CRM. Writes only happen through the review app (or
`apply-approved`, which only touches proposals a human approved).
"""
from __future__ import annotations

import json
import logging
from datetime import date

from .crm import CRMClient
from .matcher import build_plan
from .scraper import ScrapeError, scrape
from .store import Store

log = logging.getLogger(__name__)


def find_parent_id(accounts: list[dict], parent_name: str) -> str:
    hits = [a for a in accounts if a["name"].lower().startswith(parent_name.lower())
            and "parent account" in a["name"].lower()]
    if len(hits) != 1:
        raise RuntimeError(f"expected exactly one parent account named {parent_name!r}, found {len(hits)}; "
                           "set PARENT_ID explicitly")
    return hits[0]["account_id"]


def run(store: Store, crm: CRMClient, fetch, site_url: str, parent_name: str, parent_id: str = "",
        min_locations: int = 20, run_date: str | None = None) -> dict:
    run_date = run_date or date.today().isoformat()
    run_id = store.start_run()
    try:
        locations, scrape_stats = scrape(site_url, fetch)
        if len(locations) < min_locations:
            raise ScrapeError(f"only {len(locations)} locations scraped (< {min_locations}); refusing to "
                              "propose changes from a partial scrape")
        accounts = crm.list_accounts()
        contacts = crm.list_contacts()
        bh = parent_id or find_parent_id(accounts, parent_name)
        plan = build_plan(locations, accounts, contacts, bh, run_date)
        counts = store.upsert_proposals(run_id, [p.to_dict() for p in plan.proposals])
        stats = {**plan.stats, "scrape": scrape_stats, "queue": counts, "parent_id": bh}
        store.finish_run(run_id, "ok", stats, plan.matches)
        log.info("run %s ok: %s", run_id, json.dumps(stats))
        return stats
    except Exception as e:  # record failure, re-raise so cron/CI alerts
        store.finish_run(run_id, "error", error=f"{type(e).__name__}: {e}")
        raise
