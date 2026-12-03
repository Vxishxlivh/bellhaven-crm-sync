"""In-memory stand-in for the CRM API, same method surface as CRMClient."""
from __future__ import annotations

import copy
import itertools

from bellhaven_sync.crm import WRITABLE, CRMError


class FakeCRM:
    def __init__(self, accounts, contacts):
        self.accounts = {a["account_id"]: copy.deepcopy(a) for a in accounts}
        self.contacts = copy.deepcopy(contacts)
        self._ids = itertools.count(1)
        self.calls = []
        self.fail_next_patch = False

    def list_accounts(self, q: str = "", **_):
        rows = list(self.accounts.values())
        if q:
            rows = [a for a in rows if q.lower() in a["name"].lower()]
        return copy.deepcopy(rows)

    def list_contacts(self, **_):
        return copy.deepcopy(self.contacts)

    def get_account(self, aid):
        if aid not in self.accounts:
            raise CRMError(f"404 {aid}")
        return copy.deepcopy(self.accounts[aid])

    def create_account(self, fields):
        assert set(fields) <= WRITABLE, fields
        aid = f"001NEW{next(self._ids):012d}"
        acct = {"account_id": aid, "name": "", "parent_id": "", "billing_street": "", "billing_city": "",
                "billing_state": "", "billing_zip": "", "care_type": "", "status": "Active", "phone": "",
                "lifetime_revenue": 0, "outstanding_ar": 0, "chow_current_account": "",
                "duplicate_of_account": "", "note": "", "created_by_candidate": True}
        acct.update(fields)
        self.accounts[aid] = acct
        self.calls.append(("POST", aid, fields))
        return copy.deepcopy(acct)

    def update_account(self, aid, fields):
        assert set(fields) <= WRITABLE, fields
        if self.fail_next_patch:
            self.fail_next_patch = False
            raise CRMError("simulated 500")
        self.accounts[aid].update(fields)
        self.calls.append(("PATCH", aid, fields))
        return copy.deepcopy(self.accounts[aid])
