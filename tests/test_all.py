import json

import pytest

from bellhaven_sync.applier import apply
from bellhaven_sync.matcher import build_plan
from bellhaven_sync.pipeline import run
from bellhaven_sync.scraper import ScrapeError, scrape
from bellhaven_sync.store import Store
from tests import fixtures_loader as F
from tests.fake_crm import FakeCRM

SITE = "https://site.test/"
BH = F.BH_PARENT


def fetcher(pages):
    def fetch(url):
        return pages[url]
    return fetch


@pytest.fixture
def env(tmp_path):
    crm = FakeCRM(F.accounts(), F.contacts())
    store = Store(str(tmp_path / "s.db"))
    pages = F.site_pages(SITE)
    return crm, store, pages


def do_run(store, crm, pages, d="2026-12-02"):
    return run(store, crm, fetcher(pages), SITE, "Bellhaven Senior Living", run_date=d)


# ---------------------------------------------------------------- scraper
def test_scraper_finds_all_35_including_home_only():
    locs, stats = scrape(SITE, fetcher(F.site_pages(SITE)))
    assert len(locs) == 35
    assert stats["directory_found"] == 34 and stats["home_only"] == ["bellhaven-meadows-of-findlay"]
    gc = next(l for l in locs if l.slug == "bellhaven-rehabilitation-nursing-of-grove-city")
    assert gc.name == "Bellhaven Rehabilitation & Nursing of Grove City"
    assert (gc.street, gc.city, gc.state, gc.zip) == ("3985 Broadway", "Grove City", "OH", "43123")
    erie = next(l for l in locs if l.slug == "bellhaven-shores-of-erie")
    assert erie.offerings == ["Assisted Living", "Memory Support"]


def test_scraper_refuses_partial_directory():
    pages = F.site_pages(SITE)
    pages[SITE + "communities?page=2"] = pages[SITE + "communities?page=2"].replace(
        '<a href="/communities?page=3">Next &rarr;</a>', "")
    with pytest.raises(ScrapeError):
        scrape(SITE, fetcher(pages))


# ---------------------------------------------------------------- matcher
def plan():
    return build_plan(F.locations(), F.accounts(), F.contacts(), BH, "2026-12-02")


def by_kind(p, kind):
    return [x for x in p.proposals if x.kind == kind]


def test_classifications():
    p = plan()
    cls = {m["slug"] or m["account_id"]: m["classification"] for m in p.matches}
    assert cls["bellhaven-of-maplewood"] == "confident_match"          # decoy Maplewood Senior Care Center ignored
    assert cls["bellhaven-of-ashtabula"] == "confident_match"          # PO box billing address kept
    for s in ("bellhaven-of-batavia", "bellhaven-of-carlisle", "amberly-manor", "bellhaven-at-union-square"):
        assert cls[s] == "new_location", s                               # Amberly Manor CO / Union Square Market St are decoys
    assert cls["00116ETS45BL7DTQP7"] == "not_on_website"                # Alliance
    assert cls["0016PVXH4B25HWR7QE"] == "not_on_website"                # Coldwater
    assert cls["001SXSF4ELF0Z2LGDM"] == "transferred"                   # Sandusky -> Millstone


def test_chow_sop():
    p = plan()
    chow = {x.account_id for x in by_kind(p, "CHOW")}
    assert chow == {"001U6RW32TY0WSXZZB", "001A34WFSUYHCRBLFT"}         # Tiffin, Marietta: rev>0 AND AR>0
    direct = {x.account_id for x in by_kind(p, "REPARENT")}
    assert {"001LGFPBJY4N9MB6KL", "001UKEFGADQ8YCZ4YM", "001H1JMVZWP46D5VUF"} <= direct  # Lima AR=0, Findlay, Zanesville
    assert not direct & chow
    link = by_kind(p, "CHOW_LINK")[0]
    assert link.account_id == "001SXSF4ELF0Z2LGDM"
    assert link.actions[0]["fields"] == {"chow_current_account": "0017JP8Z1UQ763BVK3"}
    # the old CHOW accounts get no rename/address edits
    assert not [x for x in p.proposals if x.account_id in chow and x.kind not in ("CHOW",)]


def test_duplicates_pick_right_survivor():
    p = plan()
    dups = {x.account_id: x.actions[0]["fields"]["duplicate_of_account"] for x in by_kind(p, "DUPLICATE")}
    assert dups["001JD2MWRA74LTSN24"] == "001UELXDAKFRKB8932"           # Port Clinton
    assert dups["001BLYF02K97SZLZHH"] == "001CVBBCSDM7YHN220"           # Erie
    assert dups["001QU150PM4Z15UA71"] == "001EGU7BMJ942ZTRE6"           # Owosso: admin + phone match survives
    assert dups["0011AB44D05WLA9HTX"] == dups["00159PL81N38KM4FHM"] == "001U1750VLVJAGG1S5"  # Monroe
    assert len(by_kind(p, "DUPLICATE")) == 7   # PortClinton1 Erie1 Kettering2 Monroe2 Owosso1


def test_keys_stable_across_dates():
    a = {x.key for x in build_plan(F.locations(), F.accounts(), F.contacts(), BH, "2026-12-02").proposals}
    b = {x.key for x in build_plan(F.locations(), F.accounts(), F.contacts(), BH, "2027-01-15").proposals}
    assert a == b


# ---------------------------------------------------------------- end to end
def test_approve_all_then_rerun_is_clean(env):
    crm, store, pages = env
    s1 = do_run(store, crm, pages)
    assert s1["queue"]["new"] == 30
    for row in store.list(("pending",)):
        store.decide(row["key"], "approved", "test")
        res = apply(store, crm, row["key"], "2026-12-02")
        assert res["ok"], (row["title"], res)

    A = crm.accounts
    # CHOW: old account untouched except link; new account under Bellhaven
    tiffin_old = A["001U6RW32TY0WSXZZB"]
    assert tiffin_old["parent_id"] == "001FWSQ30SFW6S7604" and tiffin_old["name"] == "Bellhaven of Tiffin"
    new = A[tiffin_old["chow_current_account"]]
    assert new["parent_id"] == BH and new["billing_street"] == "45 St Lawrence Dr"
    assert A["001SXSF4ELF0Z2LGDM"]["chow_current_account"] == "0017JP8Z1UQ763BVK3"
    assert A["001SXSF4ELF0Z2LGDM"]["parent_id"] == BH                   # Sandusky old left as-is
    assert A["001LGFPBJY4N9MB6KL"]["parent_id"] == BH                   # Lima direct
    assert A["001JD2MWRA74LTSN24"]["status"] == "Inactive"
    assert A["00116ETS45BL7DTQP7"]["status"] == "Needs Review"
    assert A["001CF3LDWVRGL09P4F"]["billing_zip"] == "45662"
    assert "bellhaven-sync" in A["001LGFPBJY4N9MB6KL"]["note"]
    creates = [c for c in crm.calls if c[0] == "POST"]
    assert len(creates) == 6                                            # 4 new locations + 2 CHOW

    # every website location now maps to exactly one live Bellhaven account
    s2 = do_run(store, crm, pages, "2026-12-03")
    assert s2["queue"]["new"] == 0, store.list(("pending",))
    assert s2.get("confident_match") == 35


def test_rejected_never_requeued(env):
    crm, store, pages = env
    do_run(store, crm, pages)
    stale = next(r for r in store.list(("pending",)) if r["kind"] == "STALE")
    store.decide(stale["key"], "rejected", "test", "still operating, website lag")
    s2 = do_run(store, crm, pages, "2026-12-03")
    assert s2["queue"] == {"new": 0, "still_pending": 29, "already_decided": 1, "superseded": 0}
    assert store.get(stale["key"])["status"] == "rejected"


def test_manual_fix_supersedes_pending(env):
    crm, store, pages = env
    do_run(store, crm, pages)
    crm.accounts["001CF3LDWVRGL09P4F"]["billing_zip"] = "45662"          # someone fixed it by hand
    s2 = do_run(store, crm, pages, "2026-12-03")
    assert s2["queue"]["superseded"] == 1


def test_sop_rechecked_at_apply_time(env):
    crm, store, pages = env
    do_run(store, crm, pages)
    lima = next(r for r in store.list(("pending",)) if r["account_id"] == "001LGFPBJY4N9MB6KL")
    crm.accounts["001LGFPBJY4N9MB6KL"]["outstanding_ar"] = 2500         # AR appeared after proposal
    store.decide(lima["key"], "approved", "test")
    res = apply(store, crm, lima["key"], "2026-12-02")
    assert not res["ok"] and "CHOW SOP" in res["error"]
    assert crm.accounts["001LGFPBJY4N9MB6KL"]["parent_id"] == "001FJZYHR7MLFMNPLL"
    # next run proposes a CHOW instead
    do_run(store, crm, pages, "2026-12-03")
    assert any(r["kind"] == "CHOW" and r["account_id"] == "001LGFPBJY4N9MB6KL" for r in store.list(("pending",)))


def test_drift_blocks_apply(env):
    crm, store, pages = env
    do_run(store, crm, pages)
    row = next(r for r in store.list(("pending",)) if r["kind"] == "RENAME" and r["account_id"] == "001RJU1X4NBWC1Q0G7")
    crm.accounts["001RJU1X4NBWC1Q0G7"]["name"] = "Something Else"
    store.decide(row["key"], "approved", "test")
    assert not apply(store, crm, row["key"], "2026-12-02")["ok"]
    assert store.get(row["key"])["status"] == "stale"


def test_chow_retry_after_partial_failure_creates_once(env):
    crm, store, pages = env
    do_run(store, crm, pages)
    row = next(r for r in store.list(("pending",)) if r["kind"] == "CHOW")
    store.decide(row["key"], "approved", "test")
    crm.fail_next_patch = True
    assert not apply(store, crm, row["key"], "2026-12-02")["ok"]
    assert store.get(row["key"])["status"] == "failed"
    assert apply(store, crm, row["key"], "2026-12-02")["ok"]
    assert len([c for c in crm.calls if c[0] == "POST"]) == 1
    old = crm.accounts[row["account_id"]]
    assert old["chow_current_account"] == json.loads(store.get(row["key"])["result"])["created"]


def test_review_app_smoke(env, tmp_path):
    from bellhaven_sync.app import create_app
    from bellhaven_sync.config import Config
    crm, store, pages = env
    cfg = Config(SITE, "x", "tok", str(tmp_path / "s.db"), "Bellhaven Senior Living", "", 20)
    app = create_app(store, crm, cfg, fetch=fetcher(pages)).test_client()
    assert app.post("/run").status_code == 302
    html = app.get("/").get_data(as_text=True)
    assert "CHOW SOP check" in html and "Approve" in html
    key = store.list(("pending",))[0]["key"]
    assert app.post(f"/p/{key}", data={"decision": "reject"}).status_code == 302
    assert store.get(key)["status"] == "pending"                        # reject needs a reason
    app.post(f"/p/{key}", data={"decision": "approve"})
    assert store.get(key)["status"] == "applied"
    assert app.get("/matches").status_code == 200 and app.get("/history").status_code == 200
