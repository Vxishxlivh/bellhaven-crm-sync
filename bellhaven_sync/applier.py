"""Execute an approved proposal against the CRM.

Action grammar (from matcher.py)
  {"op": "create", "ref": "new", "fields": {...}}
  {"op": "update", "account_id": ID, "fields": {...}, "note_append": "text"}
  A field value of "$new" is replaced by the id created by the "new" action.

Safety checks at apply time (data may have changed since the proposal was made):
  1. Drift: every field recorded in `before` must still hold that value,
     unless it already equals the target (then that step is a no-op).
  2. SOP re-check with fresh numbers: a direct REPARENT is refused if the
     account now has revenue AND open AR; a CHOW is refused if it no longer does
     or already has chow_current_account.
  3. Resumable creates: the created id is saved on the proposal before the
     follow-up PATCH, and an existing identical account is reused, so a retry
     after a partial failure never creates a second account.
"""
from __future__ import annotations

import json
import logging

from .crm import CRMClient, CRMError
from .matcher import sop_requires_chow
from .store import Store

log = logging.getLogger(__name__)


class StaleProposal(Exception):
    pass


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        try:
            return float(a or 0) == float(b or 0)
        except (TypeError, ValueError):
            return False
    return (a or "") == (b or "")


def _check_drift(p: dict, fresh: dict[str, dict]):
    for aid, fields in (p.get("before") or {}).items():
        cur = fresh[aid]
        targets = {}
        for a in p["actions"]:
            if a.get("account_id") == aid:
                targets.update(a.get("fields", {}))
        for f, old in fields.items():
            if f in ("lifetime_revenue", "outstanding_ar"):
                continue  # numbers are re-evaluated by the SOP check instead
            if not _same(cur.get(f), old) and not _same(cur.get(f), targets.get(f)):
                raise StaleProposal(f"{aid}.{f} changed since proposal: was {old!r}, now {cur.get(f)!r}")


def _check_sop(p: dict, fresh: dict[str, dict]):
    aid = p.get("account_id")
    if p["kind"] == "REPARENT" and sop_requires_chow(fresh[aid]):
        raise StaleProposal("account now has revenue history AND open AR: direct re-parent violates CHOW SOP; "
                            "the next run will propose a CHOW instead")
    if p["kind"] in ("CHOW", "CHOW_LINK"):
        if fresh[aid].get("chow_current_account"):
            raise StaleProposal(f"chow_current_account already set to {fresh[aid]['chow_current_account']}")
        if not sop_requires_chow(fresh[aid]):
            raise StaleProposal("account no longer has revenue AND open AR: SOP now says re-parent directly")


def _find_existing(crm: CRMClient, fields: dict) -> dict | None:
    for a in crm.list_accounts(q=fields["name"]):
        if (a.get("name") == fields["name"] and a.get("parent_id") == fields.get("parent_id")
                and (a.get("billing_zip") or "")[:5] == (fields.get("billing_zip") or "")[:5]
                and not a.get("duplicate_of_account")):
            return a
    return None


def apply(store: Store, crm: CRMClient, key: str, run_date: str) -> dict:
    row = store.get(key)
    p = json.loads(row["payload"])
    result = json.loads(row["result"]) if row["result"] else {}
    log_lines = result.setdefault("log", [])
    try:
        ids = {a["account_id"] for a in p["actions"] if a.get("account_id")} | set((p.get("before") or {}).keys())
        fresh = {i: crm.get_account(i) for i in ids}
        if not result.get("created"):
            _check_drift(p, fresh)
            _check_sop(p, fresh)

        for step in p["actions"]:
            if step["op"] == "create":
                if result.get("created"):
                    log_lines.append(f"reuse created account {result['created']}")
                    continue
                existing = _find_existing(crm, step["fields"])
                if existing:
                    result["created"] = existing["account_id"]
                    log_lines.append(f"identical account already exists: {existing['account_id']} (reused)")
                else:
                    new = crm.create_account(step["fields"])
                    new_id = (new or {}).get("account_id") or (new or {}).get("id") \
                        or ((new or {}).get("data") or {}).get("account_id")
                    if not new_id:
                        raise CRMError(f"create succeeded but no account_id in response: {new!r}")
                    result["created"] = new_id
                    log_lines.append(f"POST /accounts -> {new_id}")
                store.set_result(key, "approved", result)  # checkpoint before follow-ups
            else:
                aid = step["account_id"]
                fields = {k: (result["created"] if v == "$new" else v) for k, v in step.get("fields", {}).items()}
                cur = crm.get_account(aid)
                if step.get("note_append"):
                    note = (cur.get("note") or "").strip()
                    if step["note_append"] not in note:
                        fields["note"] = (note + "\n" if note else "") + step["note_append"]
                todo = {k: v for k, v in fields.items() if not _same(cur.get(k), v)}
                if todo:
                    crm.update_account(aid, todo)
                    log_lines.append(f"PATCH {aid} {json.dumps({k: v for k, v in todo.items() if k != 'note'})}")
                else:
                    log_lines.append(f"{aid} already up to date")
        store.set_result(key, "applied", result)
        return {"ok": True, **result}
    except StaleProposal as e:
        result["error"] = str(e)
        store.set_result(key, "stale", result)
        return {"ok": False, **result}
    except CRMError as e:
        result["error"] = str(e)
        store.set_result(key, "failed", result)
        return {"ok": False, **result}
