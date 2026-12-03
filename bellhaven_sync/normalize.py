"""String normalization used by the matcher.

Everything here is deterministic and dependency-free so match decisions are
explainable ("street matched after normalizing 'Boulevard' -> 'blvd'").
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

STREET_ABBR = {
    "street": "st", "str": "st",
    "avenue": "ave", "av": "ave",
    "road": "rd",
    "drive": "dr",
    "lane": "ln",
    "boulevard": "blvd", "blv": "blvd",
    "court": "ct",
    "place": "pl",
    "parkway": "pkwy",
    "highway": "hwy",
    "pike": "pike", "pk": "pike",
    "circle": "cir",
    "terrace": "ter",
    "square": "sq",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
    "saint": "st",
}

NAME_SYNONYMS = {
    "&": "and",
    "rehab": "rehabilitation",
    "centre": "center",
    "healthcare": "health care",
    "ctr": "center",
    "snf": "skilled nursing",
}

# Tokens that carry no identity when comparing two facility names.
NAME_STOPWORDS = {"the", "of", "at", "and", "bellhaven", "-"}

# Website care offerings -> CRM care_type picklist values.
CARE_MAP = {
    "assisted living": "Assisted Living",
    "memory support": "Memory Care",
    "memory care": "Memory Care",
    "short-term rehabilitation & nursing": "Skilled Nursing",
    "skilled nursing": "Skilled Nursing",
    "independent living": "Independent Living",
}

_PO_BOX = re.compile(r"^\s*(p\.?\s*o\.?\s*box|post office box)\b", re.I)


def _tokens(s: str) -> list[str]:
    s = (s or "").lower().replace("&", " & ")
    return re.findall(r"[a-z0-9&]+", s)


def norm_street(street: str) -> str:
    return " ".join(STREET_ABBR.get(t, t) for t in _tokens(street))


def house_number(street: str) -> str:
    m = re.match(r"\s*(\d+)", street or "")
    return m.group(1) if m else ""


def is_po_box(street: str) -> bool:
    return bool(_PO_BOX.match(street or ""))


def norm_zip(z: str) -> str:
    m = re.match(r"\s*(\d{5})", str(z or ""))
    return m.group(1) if m else ""


def norm_phone(p: str) -> str:
    d = re.sub(r"\D", "", p or "")
    return d[-10:]


def norm_city(c: str) -> str:
    return " ".join(_tokens(c))


def norm_name(name: str) -> str:
    out = []
    for t in _tokens(name):
        out.extend(NAME_SYNONYMS.get(t, t).split())
    return " ".join(out)


def name_core_tokens(name: str) -> set[str]:
    return {t for t in norm_name(name).split() if t not in NAME_STOPWORDS}


def name_similarity(a: str, b: str) -> float:
    """0..1. Max of token-Jaccard on identity tokens and char ratio."""
    ta, tb = name_core_tokens(a), name_core_tokens(b)
    jac = len(ta & tb) / len(ta | tb) if (ta or tb) else 0.0
    ratio = SequenceMatcher(None, norm_name(a), norm_name(b)).ratio()
    return round(max(jac, ratio), 3)


def map_care(offerings: list[str]) -> list[str]:
    out = []
    for o in offerings:
        v = CARE_MAP.get(o.strip().lower())
        if v and v not in out:
            out.append(v)
    return out


def norm_person(n: str) -> str:
    return " ".join(_tokens(n))
