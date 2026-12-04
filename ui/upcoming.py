"""Nadchádzajúce zápasy ligy podľa spôsobu uloženia dát (League.layout)."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

from common.schema import FULL_TIME, PRE_MATCH, normalize_date, normalize_status, parse_match_date


def _match(home, away, date_str, referee, match_id) -> dict:
    # dátum vždy ISO "RRRR-MM-DD HH:MM" (Niké liga má "sobota 05.12.2026, 15:30", Chance liga "05/12/2026 18:00")
    return {"home": home, "away": away, "date": normalize_date(date_str), "referee": referee or "",
            "match_id": match_id}


def _in_window(date_str: str, now: datetime, cutoff: datetime) -> bool:
    # Zápas bez dátumu (vzdialené kolo, termín ešte nezverejnený) nie je "nadchádzajúci".
    match_date = parse_match_date(date_str) if date_str else None
    return match_date is not None and now <= match_date <= cutoff


def _valid_teams(home: str, away: str) -> bool:
    # "vítěz 7/10" a podobné zástupné názvy ešte nie sú skutočné tímy
    return bool(home and away and "/" not in home and "/" not in away)


def _from_index(data_dir: Path, now: datetime, cutoff: datetime) -> list[dict]:
    """Niké liga / Chance liga: matches_index.json + json/{id}.json."""
    index_path = data_dir / "matches_index.json"
    if not index_path.exists():
        return []
    out = []
    for m in json.loads(index_path.read_text(encoding="utf-8")):
        json_path = data_dir / "json" / f"{m['id']}.json"
        if not json_path.exists():
            continue
        meta = json.loads(json_path.read_text(encoding="utf-8")).get("meta", {})
        if meta.get("home_score") is not None:
            continue
        home, away = meta.get("home_team", ""), meta.get("away_team", "")
        date_str = meta.get("date") or m.get("date", "")
        if _valid_teams(home, away) and _in_window(date_str, now, cutoff):
            out.append(_match(home, away, date_str, meta.get("referee"), m["id"]))
    return out


def _read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _from_csv(data_dir: Path, now: datetime, cutoff: datetime) -> list[dict]:
    """football-data.co.uk: riadky so status=pre_match v matches.csv a rozpis fixtures.csv
    (football-data.org). Zápas, ktorý už v matches.csv má výsledok, sa vynechá."""
    results = _read_rows(data_dir / "matches.csv")
    played = {(r.get("home_team", "").strip(), r.get("away_team", "").strip())
              for r in results if normalize_status(r.get("status")) == FULL_TIME}
    out, seen = [], set()
    for row in results + _read_rows(data_dir / "fixtures.csv"):
        if normalize_status(row.get("status")) != PRE_MATCH:
            continue
        home, away = row.get("home_team", "").strip(), row.get("away_team", "").strip()
        if (home, away) in played or (home, away) in seen:
            continue
        date_str = row.get("date", "").strip()
        if _valid_teams(home, away) and _in_window(date_str, now, cutoff):
            seen.add((home, away))
            out.append(_match(home, away, date_str, row.get("referee", "").strip(), row.get("match_id", "")))
    return out


def _from_flat_json(data_dir: Path, now: datetime, cutoff: datetime) -> list[dict]:
    """Eredivisie / Ligue 1 / Pro League: {id}.json priamo v priečinku."""
    played: set[str] = set()
    csv_path = data_dir / "matches.csv"
    if csv_path.exists():   # odohraté zápasy netreba čítať z JSON
        with open(csv_path, encoding="utf-8") as f:
            played = {str(r.get("match_id", "")) for r in csv.DictReader(f)
                      if normalize_status(r.get("status")) == FULL_TIME}
    out = []
    for json_path in sorted(data_dir.glob("*.json")):
        if json_path.stem in played:
            continue
        try:
            d = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if normalize_status(d.get("status")) == FULL_TIME:
            continue
        home, away = d.get("home_team", ""), d.get("away_team", "")
        date_str = d.get("date", "")
        if _valid_teams(home, away) and _in_window(date_str, now, cutoff):
            out.append(_match(home, away, date_str, d.get("referee"), d.get("oid", json_path.stem)))
    return out


_LOADERS = {"index": _from_index, "csv": _from_csv, "flat_json": _from_flat_json}


def load_upcoming(data_dir: Path, layout: str, days_ahead: int = 5) -> list[dict]:
    now = datetime.now()
    return _LOADERS[layout](Path(data_dir), now, now + timedelta(days=days_ahead))
