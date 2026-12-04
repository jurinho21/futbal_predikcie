"""
Cesty k dátam a práca so sezónami.

Sezóna sa v kóde zapisuje ako 4-miestny kód "2627" (= 2026/27).
Dáta ligy pre sezónu ležia v data/{liga}_{kód}/, napr. data/premier_league_2627/.
V CSV sa sezóna ukladá ako rok začiatku (2026) — tak ju očakáva model.
"""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = PROJECT_ROOT / "data"

CURRENT_SEASON = "2627"


def start_year(code: str) -> int:
    """'2627' → 2026"""
    return 2000 + int(code[:2])


def label(code: str) -> str:
    """'2627' → '2026/27'"""
    return f"{start_year(code)}/{code[2:]}"


def code_from_start_year(year: int) -> str:
    """2026 → '2627'"""
    return f"{year % 100:02d}{(year + 1) % 100:02d}"


def league_dir(key: str, code: str) -> Path:
    """('premier_league', '2627') → data/premier_league_2627"""
    return DATA_ROOT / f"{key}_{code}"


def code_from_dir(data_dir: Path | str) -> str | None:
    """data/premier_league_2627 → '2627' (None ak priečinok nemá kód sezóny)."""
    m = re.search(r"_(\d{4})$", Path(data_dir).name)
    return m.group(1) if m else None


def season_start_year(value) -> int | None:
    """Prevedie rôzne zápisy sezóny na rok začiatku.
    2026, '2026', '2026/27', '2026-2027', 'Saison 2026/2027' → 2026."""
    if value is None:
        return None
    s = str(value).strip()
    if s.endswith(".0"):                      # 2026.0 z pandas
        s = s[:-2]
    m = re.fullmatch(r"(\d{2})(\d{2})", s)
    if m and int(m.group(2)) == (int(m.group(1)) + 1) % 100 and not s.startswith("20"):
        return start_year(s)                  # kód sezóny '2627' (nie rok 2026)
    m = re.search(r"(20\d{2})", s)
    if m:
        return int(m.group(1))
    return None
