"""Load the frozen snapshot of the real site + CRM (taken 2026-12-02)."""
from __future__ import annotations

import csv
from pathlib import Path

from bellhaven_sync.scraper import Location

FX = Path(__file__).parent / "fixtures"
BH_PARENT = "0015QAPLGS3FVYEEEM"


def _rows(name):
    with open(FX / name, newline="") as f:
        return list(csv.DictReader(f, delimiter="|"))


def accounts() -> list[dict]:
    out = []
    for r in _rows("accounts.psv"):
        r["lifetime_revenue"] = float(r["lifetime_revenue"])
        r["outstanding_ar"] = float(r["outstanding_ar"])
        r.update({"chow_current_account": "", "duplicate_of_account": "", "note": "",
                  "created_by_candidate": False})
        out.append(r)
    return out


def contacts() -> list[dict]:
    return [{**r, "is_active": True} for r in _rows("contacts.psv")]


def locations() -> list[Location]:
    out = []
    for r in _rows("locations.psv"):
        out.append(Location(
            slug=r["slug"], name=r["name"], street=r["street"], city=r["city"], state=r["state"],
            zip=r["zip"], offerings=r["offerings"].split(";"), administrator=r["administrator"],
            phone=r["phone"], url=f"https://example/communities/{r['slug']}",
            found_on=["home"] if r["page"] == "home" else [f"directory p{r['page']}"]))
    return out


def site_pages(base="https://site.test/") -> dict[str, str]:
    """Render HTML in the exact markup of the live site so the scraper is tested too."""
    locs = list(_rows("locations.psv"))
    home_only = [l for l in locs if l["page"] == "home"]
    directory = [l for l in locs if l["page"] != "home"]
    pages = {}
    shell = ('<html><body><header><a class="logo" href="/">Bellhaven <b>Senior Living</b></a>'
             '<nav><a href="/">Home</a><a href="/communities">Our Communities</a><a href="/about">About Us</a>'
             '</nav></header><div class="wrap">{}</div><footer>©</footer></body></html>')
    pages[base] = shell.format(
        '<p>Browse our <a href="/communities">community directory</a>.</p>' +
        "".join(f'<p>New: <a href="/communities/{l["slug"]}">{l["name"]}</a></p>' for l in home_only))
    per = 16
    chunks = [directory[i:i + per] for i in range(0, len(directory), per)]
    for i, chunk in enumerate(chunks, 1):
        cards = "".join(
            f'<div class="card"><h3><a href="/communities/{l["slug"]}">{l["name"]}</a></h3>'
            f'<div class="city">{l["city"]}, {l["state"]}</div><div>'
            + "".join(f'<span class="badge">{o.replace("&", "&amp;")}</span>' for o in l["offerings"].split(";"))
            + '</div></div>' for l in chunk)
        pager = ""
        if i > 1:
            pager += f'<a href="/communities?page={i-1}">&larr; Previous</a>'
        pager += f'<span>Page {i} / {len(chunks)}</span>'
        if i < len(chunks):
            pager += f'<a href="/communities?page={i+1}">Next &rarr;</a>'
        body = (f'<h1>Our Communities</h1><p>Page {i} of {len(chunks)} · {len(directory)} communities listed</p>'
                f'<div class="cardgrid">{cards}</div><div class="pager">{pager}</div>')
        pages[f"{base}communities?page={i}"] = shell.format(body)
        if i == 1:
            pages[f"{base}communities"] = shell.format(body)
    for l in locs:
        body = (f'<h1>{l["name"].replace("&", "&amp;")}</h1><dl class="detail"><dt>Address</dt>'
                f'<dd>{l["street"]}<br>{l["city"]}, {l["state"]} {l["zip"]}</dd>'
                f'<dt>Care Offerings</dt><dd>'
                + "".join(f'<span class="badge">{o.replace("&", "&amp;")}</span>' for o in l["offerings"].split(";"))
                + f'</dd><dt>Administrator</dt><dd>{l["administrator"]}</dd>'
                f'<dt>Phone</dt><dd>{l["phone"]}</dd></dl>'
                '<p style="margin-top:30px"><a href="/communities">&larr; Back to all communities</a></p>')
        pages[f"{base}communities/{l['slug']}"] = shell.format(body)
    return pages
