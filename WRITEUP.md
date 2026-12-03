# Writeup

## What I found in the data

The website lists **35 communities**. The directory shows 34 ("34 communities listed"). The 35th,
**Bellhaven Meadows of Findlay**, is linked only from a "new this year" banner on the home page. A
directory-only scraper misses it. The About page explains most of the CRM mess: Bellhaven absorbed
**Harborview Care Group (2025)** and **some Cedar Trail communities (2026)**. So many facilities still sit
under those old parents, often duplicated next to a Bellhaven-named account.

## Matching approach

Deterministic rules with written-out evidence. No LLM in the pipeline, so every decision is reproducible
and can be explained in a review.

1. **Normalize** addresses: lowercase, strip punctuation, convert suffixes and directions to standard
   abbreviations (Boulevard→blvd, Northwest→nw, Pk/Pike→pike, West→w). Do the same for names
   (&→and, Rehab→Rehabilitation, Centre→Center) and phones (digits only).
2. **Score** every website location against every live facility account using these signals: the street
   matches after normalization (or the house number matches and the street names overlap), city/zip,
   state, the website's administrator is a contact on the account, the phone matches, and name similarity.
3. **Match rule**: the address matches, *or* (same city + zip + state *and* (the administrator is a contact
   or the names are ≥0.9 similar)). The address is the main key because names change on acquisition, but
   street + zip don't. The second branch catches **Ashtabula**, whose CRM address is a PO box.
4. **Decoys this deliberately rejects**: *Amberly Manor* (same name, but the CRM one is in Colorado
   Springs), *Union Square Senior Living* (same town, different street, different administrator, a
   different operator), and *Maplewood Senior Care Center* (same town, different street). Rejected
   near-misses appear as evidence on the CREATE proposal so the reviewer can see they were considered.
5. **When several accounts share one address, pick a survivor.** Ranking, in order: the administrator is a
   contact; already under Bellhaven; has billing history; address/phone match; name similarity. The others
   become `duplicate_of_account = survivor` and are set Inactive. If a losing copy has revenue and open AR,
   it's flagged Needs Review instead of being retired, so billing data is never buried.
6. **Fixes on the survivor**, one proposal per concern so a reviewer can approve one and reject another:
   parent, name, address (a PO box in a billing field is kept), care type, status.
7. **CHOW SOP**, checked on every parent move: if `lifetime_revenue > 0 AND outstanding_ar > 0`, the old
   account is not touched except for `chow_current_account`, and a new account is created under Bellhaven.
   Otherwise the account is re-parented directly. The SOP is **re-checked with fresh data when a proposal
   is approved**. If AR showed up after the proposal was made, the direct re-parent is refused and the next
   run proposes a CHOW instead (covered by a test).
8. **Accounts under Bellhaven that aren't on the website**: if another operator's account now holds the same
   address, the facility was sold. **Sandusky** has $130k revenue and $5.2k AR, and a Millstone account
   already exists at the address, so only `chow_current_account` is set on the old account. If no new owner
   can be found, the account is set to **Needs Review** with a note. It is not set Inactive, because the
   facility probably still operates under an unknown owner, and its parent isn't guessed.

## Outcome on the sandbox (30 proposals)

| Type | Accounts |
|---|---|
| CHOW, create new + link | Tiffin ($84k rev / $12.4k AR), Marietta ($51k / $3.8k), both under Cedar Trail |
| CHOW link to existing new owner | Sandusky → Millstone Care of Sandusky |
| Direct re-parent | Findlay (no parent, AR 0), Lima (Harborview, AR 0), Zanesville and Kettering (rev 0) |
| Duplicates retired (7) | Port Clinton, Erie (Harborview copies), Kettering ×2, Monroe ×2, Owosso ×1 |
| Renames (9) | e.g. Riverbend Manor → Bellhaven of Chagrin Falls (admin Dale Mabry matches), Sunny Acres → Bellhaven Willow Creek, Chesterton Senior Commons → Bellhaven of Chesterton |
| Address | Portsmouth zip 45626 → 45662 |
| New accounts | Batavia, Carlisle PA, Bellhaven at Union Square, Amberly Manor (Hudson OH) |
| Needs Review | Care Center of Alliance, Coldwater |

13 locations already matched exactly with nothing to change. In the test suite, approving every proposal
leads to a second run with **35/35 confident matches and 0 new proposals**. On the live CRM I approved 29
and rejected 1 (the cosmetic Grove City rename), so a re-run shows 0 new proposals and the rejection is
remembered rather than re-queued.

**Judgment calls worth discussing:** Kettering has three accounts with equal evidence. I keep the
Harborview record and flag the tie (medium confidence). Duplicate losers keep their old parent, because
their status and the duplicate link already say what happened. Ashtabula's PO box is left as the billing
address.

## Re-run safety

- A proposal's key is a hash of (type, target, intended values). Notes and dates are left out, so the same
  decision gets the same key every day.
- Approved, rejected and applied keys are never re-queued. Pending items the CRM no longer needs (someone
  fixed it by hand) are marked *superseded*.
- Approved changes land in the CRM, so the next scrape sees no difference. Retired records (duplicates and
  CHOW shells) are excluded from matching, so they don't come back as duplicates.
- Applying a change checks that the fields still hold their "before" values. CHOW creates save the new id
  before the follow-up update and reuse an existing identical account, so a retry never creates two.
- The run aborts if the scrape looks partial, so a broken site can't flood the queue with stale-account flags.

## How I used AI tools

I directed Claude (claude.ai, with browser access) through the whole exercise and checked its
work at each step:

- Claude read the brief, crawled the website and API docs, and pulled the full CRM (121 accounts,
  67 contacts). It spotted that one community (Findlay) is only linked from the home page, and that the
  About page explains the Harborview / Cedar Trail acquisitions.
- Claude worked out the expected outcome for each of the 35 locations *before* writing matching code,
  then wrote the scraper, matcher, review app, scheduler config and 13 tests against a frozen snapshot of
  the real data. The tests pin those expectations, including every CHOW SOP branch, the AR-appears-later
  race and re-run safety, so the generated code is checked against expected outcomes rather than its own output.
- I ran it locally against the live site and CRM and checked the live run against the expected results
  before approving anything (35 locations scraped, 30 proposals, the same breakdown as the snapshot).
  Creating accounts was the one API path never exercised before, so we tested a single create
  (Batavia) first and confirmed it in the CRM browser. Then the queue was approved and I spot-checked the
  CHOW, duplicate, zip-fix and Needs Review outcomes in the CRM browser.
- I rejected the Grove City rename: "Rehab and" vs "Rehabilitation &" is a cosmetic abbreviation.

Takeaway: AI makes the code fast to write, so the value is in pinning expected outcomes as tests up front
and checking every write against the real system.

## What I'd build next

- A history of website snapshots and diffs over time (detect a "new this year" listing within a day; tell
  a temporary removal from a divestiture).
- Look up the new owner of stale facilities (state licensing databases / CMS ownership data) to turn
  Needs Review into concrete re-parent proposals.
- Batch approval for high-confidence items, plus reviewer login and an audit export.
- Generalize to N operators: per-operator scraper adapters on one matching core.
- Alert in Slack when CHOW items are approved, so billing is notified the same day.
