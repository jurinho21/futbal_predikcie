"""
Jednotný formát matches.csv pre všetky ligy.

Každý exportér pred zápisom prežene riadky cez normalize_rows(), takže všetky
CSV majú rovnaký zápis týchto stĺpcov:

    date    ISO: "2026-08-21" alebo "2026-08-21 20:00" (ak je známy čas)
    season  rok začiatku sezóny ako číslo: 2026 (= 2026/27)
    status  full_time | pre_match | postponed

Ostatné stĺpce (štatistiky) sa nemenia.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable

from common.seasons import season_start_year, start_year

FULL_TIME = "full_time"
PRE_MATCH = "pre_match"
POSTPONED = "postponed"
STATUSES = (FULL_TIME, PRE_MATCH, POSTPONED)

_STATUS_ALIASES = {
    "fulltime": FULL_TIME, "ft": FULL_TIME, "played": FULL_TIME, "finished": FULL_TIME,
    "ended": FULL_TIME, "aet": FULL_TIME, "pen": FULL_TIME,
    "prematch": PRE_MATCH, "scheduled": PRE_MATCH, "notstarted": PRE_MATCH,
    "fixture": PRE_MATCH, "upcoming": PRE_MATCH, "tbd": PRE_MATCH,
    "postponed": POSTPONED, "cancelled": POSTPONED, "canceled": POSTPONED,
    "suspended": POSTPONED, "abandoned": POSTPONED,
}


def _blank(v) -> bool:
    return v is None or (isinstance(v, float) and v != v) or str(v).strip() in ("", "nan", "None", "NaN")


def normalize_status(value, has_score: bool | None = None) -> str:
    """Zjednotí status. Prázdny status sa odvodí zo skóre (ak je známe)."""
    if _blank(value):
        if has_score is None:
            return ""
        return FULL_TIME if has_score else PRE_MATCH
    key = re.sub(r"[^a-z]", "", str(value).lower())
    return _STATUS_ALIASES.get(key, str(value).strip().lower().replace(" ", "_"))


def normalize_date(value) -> str:
    """Prevedie dátumy zo všetkých zdrojov na ISO.
      'sobota 26.07.2025, 18:03'   → '2025-07-26 18:03'   (Niké liga)
      '19/07/2025 17:00'           → '2025-07-19 17:00'   (Chance liga)
      '2026-08-09T12:15:00+02:00'  → '2026-08-09 12:15'
      '2025-08-15'                 → '2025-08-15'
    Neznámy formát vráti nezmenený."""
    if _blank(value):
        return ""
    s = str(value).strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        rest = s[m.end():]
    else:
        m = re.search(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s)
        if not m:
            return s
        date = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
        rest = s[m.end():]
    t = re.search(r"(\d{1,2}):(\d{2})", rest)
    return f"{date} {int(t.group(1)):02d}:{t.group(2)}" if t else date


def local_kickoff(value) -> str:
    """ISO čas výkopu s časovou zónou ('2026-12-05T19:45:00.000Z', '2026-12-06T14:30:00+01:00')
    → slovenský čas '2026-12-05 20:45'. Bez zóny / nečitateľné → len dátum (prvých 10 znakov)."""
    s = str(value or "").strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return s[:10]
    if dt.tzinfo is None:
        return s[:10]
    try:
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo("Europe/Bratislava"))
    except Exception:   # chýba tzdata → časová zóna počítača
        dt = dt.astimezone()
    return dt.strftime("%Y-%m-%d %H:%M")


def normalize_season(value, season_code: str | None = None) -> int | str:
    """Sezóna ako rok začiatku (2026). Ak hodnota chýba, použije kód sezóny priečinka."""
    year = season_start_year(value)
    if year is None and season_code:
        year = start_year(season_code)
    return year if year is not None else ""


def _has_score(row: dict) -> bool | None:
    if "home_score" not in row and "away_score" not in row:
        return None
    return not _blank(row.get("home_score")) and not _blank(row.get("away_score"))


_INVISIBLE = re.compile(r"[­​-‏⁠﻿]")   # mäkké delenie, nulové medzery …
NAME_COLUMNS = ("home_team", "away_team", "referee")


def clean_name(value):
    """Názov tímu / rozhodcu bez neviditeľných znakov a nadbytočných medzier.
    'Luí\\xads Carlos  Mateus ' → 'Luís Carlos Mateus'. Iné hodnoty než text vráti nezmenené."""
    if not isinstance(value, str):
        return value
    return " ".join(_INVISIBLE.sub("", value).split())


def normalize_row(row: dict, season_code: str | None = None) -> dict:
    out = dict(row)
    for col in NAME_COLUMNS:
        if col in out:
            out[col] = clean_name(out[col])
    if "date" in out:
        out["date"] = normalize_date(out["date"])
    out["season"] = normalize_season(out.get("season"), season_code)
    out["status"] = normalize_status(out.get("status"), _has_score(out))
    return out


def normalize_rows(rows: Iterable[dict], season_code: str | None = None) -> list[dict]:
    return [normalize_row(r, season_code) for r in rows]


def with_status_column(fields: list[str]) -> list[str]:
    """Pridá stĺpec status do zoznamu stĺpcov exportu, ak tam ešte nie je."""
    return fields if "status" in fields else [*fields, "status"]


def normalize_dataframe(df, season_code: str | None = None):
    """To isté pre pandas DataFrame (použité pri migrácii existujúcich CSV)."""
    rows = normalize_rows(df.to_dict("records"), season_code)
    import pandas as pd
    cols = list(df.columns) + [c for c in ("season", "status") if c not in df.columns]
    return pd.DataFrame(rows, columns=cols)


def parse_match_date(date_str: str) -> datetime | None:
    """Dátum zápasu na datetime. Formáty: ISO "2026-08-21[ 20:00]" (CSV), "21.08.2026, 20:00"
    (Niké liga), "21/08/2026 20:00" (Chance liga). Bez času → 23:59 (zápas je v ten deň ešte budúci)."""
    s = str(date_str or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm = (int(m.group(4)), int(m.group(5))) if m.group(4) else (23, 59)
    else:
        m = re.search(r"(\d{2})[./](\d{2})[./](\d{4}),?\s*(\d{2}):(\d{2})", s)
        if not m:
            return None
        d, mo, y, hh, mm = (int(x) for x in m.groups())
    try:
        return datetime(y, mo, d, hh, mm)
    except ValueError:
        return None
