"""CLI.

  python -m bellhaven_sync run              # daily job: scrape + match + queue (no CRM writes)
  python -m bellhaven_sync serve            # review app on http://127.0.0.1:5000
  python -m bellhaven_sync status           # queue counts
  python -m bellhaven_sync apply-approved   # retry approved/failed items (human-approved only)
  python -m bellhaven_sync scrape           # print scraped locations as JSON
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import date

from .config import Config


def main():
    ap = argparse.ArgumentParser(prog="bellhaven_sync")
    ap.add_argument("cmd", choices=["run", "serve", "status", "apply-approved", "scrape"])
    ap.add_argument("--port", type=int, default=5000)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    cfg = Config.from_env()
    from .crm import CRMClient
    from .scraper import http_fetcher, scrape
    from .store import Store

    if args.cmd == "scrape":
        locs, stats = scrape(cfg.site_url, http_fetcher())
        print(json.dumps({"stats": stats, "locations": [l.to_dict() for l in locs]}, indent=2))
        return

    os.makedirs(os.path.dirname(cfg.state_db) or ".", exist_ok=True)
    store = Store(cfg.state_db)
    crm = CRMClient(cfg.api_base, cfg.token)

    if args.cmd == "run":
        from .pipeline import run
        stats = run(store, crm, http_fetcher(), cfg.site_url, cfg.parent_name, cfg.parent_id, cfg.min_locations)
        print(json.dumps(stats, indent=2))
    elif args.cmd == "status":
        print(json.dumps(store.counts(), indent=2))
    elif args.cmd == "apply-approved":
        from .applier import apply
        for row in store.list(("approved", "failed")):
            res = apply(store, crm, row["key"], date.today().isoformat())
            print(row["key"], row["title"], "->", "OK" if res["ok"] else res.get("error"))
    elif args.cmd == "serve":
        from .app import create_app
        create_app(store, crm, cfg).run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
