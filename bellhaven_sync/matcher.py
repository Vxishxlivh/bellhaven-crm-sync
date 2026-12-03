"""Match website locations to CRM accounts and turn differences into proposals.

Pure functions only: no network, no database. Inputs are plain dicts / Location
objects, output is a Plan. That keeps the decision logic unit-testable against
a frozen snapshot of the CRM.

Classification per website location
  confident_match   one live account at the address, already correct
  match_needs_fix   matched, but parent / name / address / care type / status
                    / duplicates need changing
  new_location      no account exists -> propose creating one
Per CRM account under the Bellhaven parent that matched nothing
  not_on_website    -> CHOW link / transfer if another operator now holds the
                       address, otherwise flag Needs Review
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field

from . import normalize as N
from .scraper import Location

TOOL_TAG = "bellhaven-sync"


# ----------------------------------------------------------------------------
# data structures
# ----------------------------------------------------------------------------
@dataclass
class Proposal:
    kind: str                     # REPARENT CHOW RENAME ADDRESS CARE_TYPE REACTIVATE
                                  # CREATE DUPLICATE CHOW_LINK TRANSFER STALE
    title: str
    actions: list[dict]           # see applier.py for the action grammar
    evidence: list[str]
    before: dict = field(default_factory=dict)   # {account_id: {field: value}} for drift checks
    account_id: str | None = None
    slug: str | None = None
    confidence: str = "high"      # high | medium | low
    sop: dict | None = None
    key: str = ""

    def finalize(self) -> "Proposal":
        """Stable identity: same decision on the same records => same key.
        Free-text notes are excluded so a date in a note never changes the key."""
        def strip(a: dict) -> dict:
            a = {k: v for k, v in a.items() if k != "note_append"}
            if "fields" in a:
                a["fields"] = {k: v for k, v in a["fields"].items() if k != "note"}
            return a
        ident = {
            "kind": self.kind,
            "account_id": self.account_id,
            "slug": self.slug,
            "actions": [strip(a) for a in self.actions],
        }
        self.key = hashlib.sha1(json.dumps(ident, sort_keys=True).encode()).hexdigest()[:16]
        return self

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Plan:
    proposals: list[Proposal]
    matches: list[dict]           # one row per website location + orphans
    stats: dict


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def is_parent_account(a: dict, all_parent_ids: set[str]) -> bool:
    return a["account_id"] in all_parent_ids or "(parent account)" in a.get("name", "").lower()


def is_retired(a: dict) -> bool:
    """Already resolved by an earlier decision: a duplicate loser or a CHOW'd
    billing shell. These are history, never candidates."""
    return bool(a.get("duplicate_of_account") or a.get("chow_current_account"))


def sop_requires_chow(a: dict) -> bool:
    return float(a.get("lifetime_revenue") or 0) > 0 and float(a.get("outstanding_ar") or 0) > 0


def sop_dict(a: dict) -> dict:
    rev, ar = float(a.get("lifetime_revenue") or 0), float(a.get("outstanding_ar") or 0)
    chow = rev > 0 and ar > 0
    return {
        "lifetime_revenue": rev,
        "outstanding_ar": ar,
        "rule": "revenue>0 AND AR>0 -> preserve old account, create new, link via chow_current_account"
        if chow else "no revenue or no AR -> re-parent existing account directly",
        "outcome": "CHOW" if chow else "DIRECT_REPARENT",
    }


def signals(loc: Location, a: dict, contacts: list[dict]) -> dict:
    same_state = loc.state.upper() == (a.get("billing_state") or "").upper()
    same_city = N.norm_city(loc.city) == N.norm_city(a.get("billing_city", ""))
    zip_eq = N.norm_zip(loc.zip) == N.norm_zip(a.get("billing_zip", ""))
    street_eq = N.norm_street(loc.street) == N.norm_street(a.get("billing_street", ""))
    num = N.house_number(loc.street)
    num_eq = bool(num) and num == N.house_number(a.get("billing_street", ""))
    loc_words = N.norm_street(loc.street).split()[1:]
    acc_words = N.norm_street(a.get("billing_street", "")).split()[1:]
    word_overlap = bool(set(loc_words) & set(acc_words) - {"n", "s", "e", "w", "st", "ave", "rd", "dr"})
    addr_match = same_state and (same_city or zip_eq) and (street_eq or (num_eq and word_overlap))
    admin = bool(loc.administrator) and any(
        N.norm_person(c["name"]) == N.norm_person(loc.administrator) for c in contacts
    )
    phone_eq = bool(N.norm_phone(loc.phone)) and N.norm_phone(loc.phone) == N.norm_phone(a.get("phone", ""))
    sim = N.name_similarity(loc.name, a.get("name", ""))
    is_match = addr_match or (same_state and same_city and zip_eq and (admin or sim >= 0.9))
    return {
        "addr_match": addr_match, "street_eq": street_eq, "num_eq": num_eq,
        "same_city": same_city, "same_state": same_state, "zip_eq": zip_eq,
        "admin_contact": admin, "phone_eq": phone_eq, "name_sim": sim, "is_match": is_match,
        "score": 50 * addr_match + 30 * admin + round(20 * sim, 1) + 10 * phone_eq + 5 * zip_eq,
    }


def describe_signals(s: dict) -> str:
    parts = []
    parts.append("address MATCH" if s["addr_match"] else ("street differs" if s["same_city"] else "different city"))
    if s["zip_eq"]:
        parts.append("zip match")
    if s["admin_contact"]:
        parts.append("administrator is a contact on this account")
    if s["phone_eq"]:
        parts.append("phone match")
    parts.append(f"name similarity {s['name_sim']:.2f}")
    return ", ".join(parts)


def fmt_acct(a: dict, parent_names: dict) -> str:
    p = parent_names.get(a.get("parent_id") or "", "no parent")
    return (f"{a['account_id']} '{a['name']}' — {a.get('billing_street')}, {a.get('billing_city')}, "
            f"{a.get('billing_state')} {a.get('billing_zip')} — parent: {p} — status {a.get('status')} — "
            f"rev ${float(a.get('lifetime_revenue') or 0):,.0f} / AR ${float(a.get('outstanding_ar') or 0):,.0f}")


def new_account_fields(loc: Location, parent_id: str, care: list[str]) -> dict:
    return {
        "name": loc.name,
        "parent_id": parent_id,
        "billing_street": loc.street,
        "billing_city": loc.city,
        "billing_state": loc.state,
        "billing_zip": loc.zip,
        "care_type": care[0] if care else "",
        "phone": loc.phone,
        "status": "Active",
    }


# ----------------------------------------------------------------------------
# main entry point
# ----------------------------------------------------------------------------
def build_plan(locations: list[Location], accounts: list[dict], contacts: list[dict],
               bellhaven_parent_id: str, run_date: str) -> Plan:
    BH = bellhaven_parent_id
    parent_ids = {a["parent_id"] for a in accounts if a.get("parent_id")}
    parent_names = {a["account_id"]: a["name"].replace(" (Parent Account)", "")
                    for a in accounts if is_parent_account(a, parent_ids)}
    by_id = {a["account_id"]: a for a in accounts}
    contacts_by = {}
    for c in contacts:
        if c.get("is_active", True):
            contacts_by.setdefault(c["account_id"], []).append(c)

    facilities = [a for a in accounts if not is_parent_account(a, parent_ids)]
    live = [a for a in facilities if not is_retired(a)]
    retired = [a for a in facilities if is_retired(a)]
    tag = f"[{TOOL_TAG} {run_date}]"

    proposals: list[Proposal] = []
    matches: list[dict] = []

    # ---- 1. score every location against every live facility account -------
    cand: dict[str, list[tuple[dict, dict]]] = {}
    for loc in locations:
        rows = []
        for a in live:
            s = signals(loc, a, contacts_by.get(a["account_id"], []))
            if s["is_match"]:
                rows.append((a, s))
        cand[loc.slug] = rows

    # an account may only belong to one location: give it to its best scorer
    owner: dict[str, tuple[str, float]] = {}
    for slug, rows in cand.items():
        for a, s in rows:
            cur = owner.get(a["account_id"])
            if cur is None or s["score"] > cur[1]:
                owner[a["account_id"]] = (slug, s["score"])
    claimed = set(owner)

    for loc in locations:
        care = N.map_care(loc.offerings)
        rows = [(a, s) for a, s in cand[loc.slug] if owner[a["account_id"]][0] == loc.slug]
        site_ev = (f"Website: '{loc.name}', {loc.street}, {loc.city}, {loc.state} {loc.zip}; "
                   f"offerings {', '.join(loc.offerings)}; administrator {loc.administrator}; "
                   f"phone {loc.phone}; found on {', '.join(loc.found_on)} ({loc.url})")
        retired_here = [a for a in retired if signals(loc, a, []).get("addr_match")]
        retired_ev = [f"Previously resolved record at this address (ignored): {fmt_acct(a, parent_names)}"
                      for a in retired_here]

        # ---- 1a. nothing matched -> CREATE ----------------------------------
        if not rows:
            core = N.name_core_tokens(loc.name)
            near = sorted(
                ((a, signals(loc, a, contacts_by.get(a["account_id"], []))) for a in live
                 if N.norm_city(a.get("billing_city", "")) == N.norm_city(loc.city)
                 or core & N.name_core_tokens(a.get("name", ""))),
                key=lambda t: -t[1]["score"])[:3]
            near_ev = [f"Considered and rejected: {fmt_acct(a, parent_names)} ({describe_signals(s)})"
                       for a, s in near]
            fields = new_account_fields(loc, BH, care)
            fields["note"] = f"{tag} Created from Bellhaven website listing {loc.url}"
            proposals.append(Proposal(
                kind="CREATE", slug=loc.slug,
                title=f"Create account for new location '{loc.name}' ({loc.city}, {loc.state})",
                actions=[{"op": "create", "ref": "new", "fields": fields}],
                evidence=[site_ev, "No live CRM account at this address, or with this name in this city."]
                         + near_ev + retired_ev,
                confidence="high" if not near_ev else "medium",
            ).finalize())
            matches.append({"slug": loc.slug, "name": loc.name, "city": loc.city, "state": loc.state,
                            "classification": "new_location", "account_id": None, "evidence": near_ev})
            continue

        # ---- 1b. pick a surviving record among all matches ------------------
        def rank(t):
            a, s = t
            return (s["admin_contact"], a.get("parent_id") == BH, float(a.get("lifetime_revenue") or 0) > 0,
                    s["addr_match"], s["phone_eq"], s["name_sim"], a.get("status") == "Active",
                    bool(contacts_by.get(a["account_id"])), bool(a.get("parent_id")))
        rows.sort(key=lambda t: (rank(t), t[0]["account_id"]), reverse=True)
        surv, ss = rows[0]
        losers = rows[1:]
        tie = bool(losers) and rank(losers[0]) == rank(rows[0])
        sid = surv["account_id"]
        match_ev = [site_ev, f"Matched account: {fmt_acct(surv, parent_names)} ({describe_signals(ss)})"]
        if losers:
            match_ev.append(
                f"{len(rows)} live accounts share this location; survivor chosen by: administrator contact > "
                f"already under Bellhaven > has billing history > address > phone > name similarity."
                + (" NOTE: tie between top candidates, survivor picked by id order: please verify." if tie else ""))
        match_ev += retired_ev
        fixes: list[str] = []

        # ---- parent ---------------------------------------------------------
        chow = False
        if surv.get("parent_id") != BH:
            sop = sop_dict(surv)
            old_parent = parent_names.get(surv.get("parent_id") or "", "no parent")
            if sop["outcome"] == "CHOW":
                chow = True
                fields = new_account_fields(loc, BH, care)
                fields["note"] = (f"{tag} Change of ownership: facility moved from {old_parent} to Bellhaven. "
                                  f"Prior billing account {sid} preserved per CHOW SOP.")
                proposals.append(Proposal(
                    kind="CHOW", slug=loc.slug, account_id=sid,
                    title=f"CHOW: '{surv['name']}' moved {old_parent} → Bellhaven (open AR, preserve old account)",
                    actions=[{"op": "create", "ref": "new", "fields": fields},
                             {"op": "update", "account_id": sid, "fields": {"chow_current_account": "$new"}}],
                    before={sid: {"parent_id": surv.get("parent_id"), "chow_current_account": "",
                                  "lifetime_revenue": surv.get("lifetime_revenue"),
                                  "outstanding_ar": surv.get("outstanding_ar")}},
                    evidence=match_ev + [f"Current parent is {old_parent}; website lists it as a Bellhaven community.",
                                         f"SOP check: lifetime_revenue ${sop['lifetime_revenue']:,.0f} > 0 AND "
                                         f"outstanding_ar ${sop['outstanding_ar']:,.0f} > 0 → do NOT re-parent. "
                                         "Old account left untouched except chow_current_account."],
                    sop=sop, confidence="high" if not tie else "medium",
                ).finalize())
                fixes.append("CHOW")
            else:
                proposals.append(Proposal(
                    kind="REPARENT", slug=loc.slug, account_id=sid,
                    title=f"Re-parent '{surv['name']}': {old_parent} → Bellhaven",
                    actions=[{"op": "update", "account_id": sid, "fields": {"parent_id": BH},
                              "note_append": f"{tag} Re-parented from {old_parent} to Bellhaven Senior Living; "
                                             f"listed at {loc.url}. SOP: no open AR with revenue history → direct."}],
                    before={sid: {"parent_id": surv.get("parent_id")}},
                    evidence=match_ev + [f"Current parent is {old_parent}; website lists it as a Bellhaven community.",
                                         f"SOP check: lifetime_revenue ${sop['lifetime_revenue']:,.0f}, "
                                         f"outstanding_ar ${sop['outstanding_ar']:,.0f} → direct re-parent allowed."],
                    sop=sop, confidence="high" if not tie else "medium",
                ).finalize())
                fixes.append("REPARENT")

        # ---- field corrections on the surviving account (skip if CHOW: the
        #      new account is created with website values, old stays as-is) --
        if not chow:
            if surv.get("name", "").strip() != loc.name.strip():
                proposals.append(Proposal(
                    kind="RENAME", slug=loc.slug, account_id=sid,
                    title=f"Rename '{surv['name']}' → '{loc.name}'",
                    actions=[{"op": "update", "account_id": sid, "fields": {"name": loc.name},
                              "note_append": f"{tag} Renamed from '{surv['name']}' to match Bellhaven website."}],
                    before={sid: {"name": surv.get("name")}},
                    evidence=match_ev,
                    confidence="high" if (ss["addr_match"] and (ss["admin_contact"] or ss["name_sim"] >= 0.5)) else "medium",
                ).finalize())
                fixes.append("RENAME")

            addr_fields, addr_ev = {}, []
            crm_street = surv.get("billing_street", "")
            if N.norm_street(crm_street) != N.norm_street(loc.street):
                if N.is_po_box(crm_street):
                    addr_ev.append(f"CRM street is a PO box ('{crm_street}'): kept as billing address, "
                                   f"physical address {loc.street} noted only.")
                else:
                    addr_fields["billing_street"] = loc.street
            if N.norm_city(surv.get("billing_city", "")) != N.norm_city(loc.city):
                addr_fields["billing_city"] = loc.city
            if (surv.get("billing_state") or "").upper() != loc.state.upper():
                addr_fields["billing_state"] = loc.state
            if N.norm_zip(surv.get("billing_zip", "")) != N.norm_zip(loc.zip):
                addr_fields["billing_zip"] = loc.zip
            if addr_fields:
                proposals.append(Proposal(
                    kind="ADDRESS", slug=loc.slug, account_id=sid,
                    title=f"Fix address on '{surv['name']}': " + ", ".join(
                        f"{k.replace('billing_', '')} '{surv.get(k)}' → '{v}'" for k, v in addr_fields.items()),
                    actions=[{"op": "update", "account_id": sid, "fields": addr_fields,
                              "note_append": f"{tag} Address corrected to Bellhaven website listing."}],
                    before={sid: {k: surv.get(k) for k in addr_fields}},
                    evidence=match_ev + addr_ev,
                ).finalize())
                fixes.append("ADDRESS")
            elif addr_ev:
                match_ev += addr_ev

            if care and surv.get("care_type") not in care:
                proposals.append(Proposal(
                    kind="CARE_TYPE", slug=loc.slug, account_id=sid,
                    title=f"Care type on '{surv['name']}': '{surv.get('care_type')}' → '{care[0]}'",
                    actions=[{"op": "update", "account_id": sid, "fields": {"care_type": care[0]}}],
                    before={sid: {"care_type": surv.get("care_type")}},
                    evidence=match_ev + [f"Website offerings {loc.offerings} map to {care}."],
                    confidence="medium",
                ).finalize())
                fixes.append("CARE_TYPE")

            if surv.get("status") != "Active":
                proposals.append(Proposal(
                    kind="REACTIVATE", slug=loc.slug, account_id=sid,
                    title=f"Set '{surv['name']}' Active (currently {surv.get('status')})",
                    actions=[{"op": "update", "account_id": sid, "fields": {"status": "Active"},
                              "note_append": f"{tag} Reactivated: listed on Bellhaven website."}],
                    before={sid: {"status": surv.get("status")}},
                    evidence=match_ev,
                ).finalize())
                fixes.append("REACTIVATE")

        # ---- duplicates -----------------------------------------------------
        for la, ls in losers:
            lid = la["account_id"]
            billing_risk = sop_requires_chow(la)
            ev = [site_ev,
                  f"Survivor: {fmt_acct(surv, parent_names)} ({describe_signals(ss)})",
                  f"Duplicate: {fmt_acct(la, parent_names)} ({describe_signals(ls)})"]
            if billing_risk:
                proposals.append(Proposal(
                    kind="STALE", slug=loc.slug, account_id=lid,
                    title=f"Duplicate with open AR: flag '{la['name']}' for review (not auto-merged)",
                    actions=[{"op": "update", "account_id": lid, "fields": {"status": "Needs Review"},
                              "note_append": f"{tag} Appears to duplicate {sid} ({loc.name}) but has open AR; "
                                             "billing to confirm before marking duplicate."}],
                    before={lid: {"status": la.get("status")}},
                    evidence=ev + ["Has revenue history and open AR, so it is flagged rather than retired."],
                    confidence="medium",
                ).finalize())
            else:
                proposals.append(Proposal(
                    kind="DUPLICATE", slug=loc.slug, account_id=lid,
                    title=f"Mark '{la['name']}' as duplicate of '{surv['name']}' and set Inactive",
                    actions=[{"op": "update", "account_id": lid,
                              "fields": {"duplicate_of_account": sid, "status": "Inactive"},
                              "note_append": f"{tag} Duplicate of {sid} (same facility: {loc.name}, "
                                             f"{loc.street}, {loc.city}). Retired by CRM hygiene sync."}],
                    before={lid: {"duplicate_of_account": la.get("duplicate_of_account", ""),
                                  "status": la.get("status")}},
                    evidence=ev,
                    confidence="high" if not tie else "medium",
                ).finalize())
            fixes.append("DUPLICATE")

        matches.append({
            "slug": loc.slug, "name": loc.name, "city": loc.city, "state": loc.state,
            "classification": "match_needs_fix" if fixes else "confident_match",
            "account_id": sid, "fixes": fixes, "evidence": match_ev,
        })

    # ---- 2. Bellhaven accounts that no longer appear on the website ----------
    for a in live:
        if a.get("parent_id") != BH or a["account_id"] in claimed:
            continue
        if a.get("status") in ("Inactive", "Needs Review"):
            continue
        aid = a["account_id"]
        # does another operator now hold this address?
        holders = [o for o in live if o["account_id"] != aid and o.get("parent_id") not in ("", None, BH)
                   and N.norm_street(o.get("billing_street", "")) == N.norm_street(a.get("billing_street", ""))
                   and N.norm_zip(o.get("billing_zip", "")) == N.norm_zip(a.get("billing_zip", ""))]
        base_ev = [f"CRM account under Bellhaven: {fmt_acct(a, parent_names)}",
                   f"Not listed anywhere on the Bellhaven website ({len(locations)} communities scraped "
                   f"from directory + home page)."]
        if holders:
            h = holders[0]
            hp = parent_names.get(h["parent_id"], h["parent_id"])
            sop = sop_dict(a)
            ev = base_ev + [f"Same address now held by: {fmt_acct(h, parent_names)} → facility transferred to {hp}."]
            if sop["outcome"] == "CHOW":
                proposals.append(Proposal(
                    kind="CHOW_LINK", account_id=aid,
                    title=f"CHOW: '{a['name']}' sold to {hp}; link old billing account to '{h['name']}'",
                    actions=[{"op": "update", "account_id": aid, "fields": {"chow_current_account": h["account_id"]}}],
                    before={aid: {"chow_current_account": "", "parent_id": a.get("parent_id")}},
                    evidence=ev + [f"SOP check: revenue ${sop['lifetime_revenue']:,.0f} and AR "
                                   f"${sop['outstanding_ar']:,.0f} > 0 → keep old account as-is; the account under "
                                   f"the new owner already exists, so only chow_current_account is set."],
                    sop=sop,
                ).finalize())
            else:
                proposals.append(Proposal(
                    kind="TRANSFER", account_id=aid,
                    title=f"'{a['name']}' sold to {hp}: re-parent and retire the newer duplicate",
                    actions=[{"op": "update", "account_id": aid, "fields": {"parent_id": h["parent_id"]},
                              "note_append": f"{tag} Transferred from Bellhaven to {hp}; no open AR → direct re-parent."},
                             {"op": "update", "account_id": h["account_id"],
                              "fields": {"duplicate_of_account": aid, "status": "Inactive"},
                              "note_append": f"{tag} Duplicate of {aid} after ownership transfer."}],
                    before={aid: {"parent_id": a.get("parent_id")}, h["account_id"]: {"status": h.get("status")}},
                    evidence=ev + ["SOP check: no revenue history or no open AR → direct re-parent."],
                    sop=sop, confidence="medium",
                ).finalize())
            cls = "transferred"
        else:
            proposals.append(Proposal(
                kind="STALE", account_id=aid,
                title=f"'{a['name']}' ({a.get('billing_city')}, {a.get('billing_state')}) no longer on Bellhaven "
                      f"website → Needs Review",
                actions=[{"op": "update", "account_id": aid, "fields": {"status": "Needs Review"},
                          "note_append": f"{tag} No longer listed on bellhaven website; likely divested or closed. "
                                         "Parent left unchanged until new owner is confirmed."}],
                before={aid: {"status": a.get("status")}},
                evidence=base_ev + ["No other operator's account found at this address, so the new owner is "
                                    "unknown: flag for a human instead of guessing a parent or inactivating."],
                confidence="medium",
            ).finalize())
            cls = "not_on_website"
        matches.append({"slug": None, "name": a["name"], "city": a.get("billing_city"),
                        "state": a.get("billing_state"), "classification": cls, "account_id": aid,
                        "evidence": base_ev})

    stats = {"locations": len(locations), "accounts": len(accounts), "proposals": len(proposals)}
    for m in matches:
        stats[m["classification"]] = stats.get(m["classification"], 0) + 1
    return Plan(proposals=proposals, matches=matches, stats=stats)
