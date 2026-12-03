from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv():
    p = Path(".env")
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


@dataclass
class Config:
    site_url: str
    api_base: str
    token: str
    state_db: str
    parent_name: str
    parent_id: str  # optional override; otherwise discovered by name
    min_locations: int  # abort the run if the scrape returns fewer (broken site / layout change)

    @classmethod
    def from_env(cls) -> "Config":
        _load_dotenv()
        token = os.environ.get("CRM_TOKEN", "")
        if not token:
            raise SystemExit("CRM_TOKEN is not set (put it in .env or the environment)")
        return cls(
            site_url=os.environ.get("SITE_URL", "https://analyst-assessment-production.up.railway.app"),
            api_base=os.environ.get("CRM_API_BASE", "https://analyst-assessment-production.up.railway.app/api/v1"),
            token=token,
            state_db=os.environ.get("STATE_DB", "state/bellhaven_sync.db"),
            parent_name=os.environ.get("PARENT_NAME", "Bellhaven Senior Living"),
            parent_id=os.environ.get("PARENT_ID", ""),
            min_locations=int(os.environ.get("MIN_LOCATIONS", "20")),
        )
