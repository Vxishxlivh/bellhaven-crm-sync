"""Thin client for the CRM sandbox API."""
from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)

# Fields we are allowed to send on create/update.
WRITABLE = {
    "name", "parent_id", "billing_street", "billing_city", "billing_state",
    "billing_zip", "care_type", "status", "phone", "note",
    "chow_current_account", "duplicate_of_account",
}


class CRMError(RuntimeError):
    pass


class CRMClient:
    def __init__(self, base_url: str, token: str, session: requests.Session | None = None):
        self.base = base_url.rstrip("/")
        self.s = session or requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/json"})

    def _req(self, method: str, path: str, **kw):
        url = f"{self.base}{path}"
        for attempt in range(4):
            r = self.s.request(method, url, timeout=30, **kw)
            if r.status_code in (429, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            if r.status_code >= 400:
                raise CRMError(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
            return r.json() if r.content else None
        raise CRMError(f"{method} {path} failed after retries ({r.status_code})")

    # --- reads ---------------------------------------------------------
    def _paged(self, path: str, **params) -> list[dict]:
        out, page = [], 1
        while True:
            body = self._req("GET", path, params={**params, "page": page, "page_size": 100})
            rows = body.get("data", [])
            out.extend(rows)
            if not rows or len(out) >= body.get("total", 0):
                return out
            page += 1

    def list_accounts(self, **filters) -> list[dict]:
        return self._paged("/accounts", **filters)

    def list_contacts(self, **filters) -> list[dict]:
        return self._paged("/contacts", **filters)

    def get_account(self, account_id: str) -> dict:
        return self._req("GET", f"/accounts/{account_id}")

    # --- writes --------------------------------------------------------
    def create_account(self, fields: dict) -> dict:
        bad = set(fields) - WRITABLE
        if bad:
            raise CRMError(f"refusing to send non-writable fields {bad}")
        return self._req("POST", "/accounts", json=fields)

    def update_account(self, account_id: str, fields: dict) -> dict:
        bad = set(fields) - WRITABLE
        if bad:
            raise CRMError(f"refusing to send non-writable fields {bad}")
        return self._req("PATCH", f"/accounts/{account_id}", json=fields)
