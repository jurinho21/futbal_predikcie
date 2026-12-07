"""
football-data.co.uk — výsledky a štatistiky pre 5 veľkých líg (Premier League,
Bundesliga, La Liga, Serie A, Primeira Liga). Výstup priamo data/{liga}_{sezóna}/matches.csv.

Použitie:
    python -m scrapers.footballdata.scraper                    # všetky ligy, aktuálna sezóna
    python -m scrapers.footballdata.scraper --league E0 D1     # vybrané ligy
    python -m scrapers.footballdata.scraper --season 2526      # iná sezóna
"""

import csv
import time
import logging
import argparse
from io import StringIO
from pathlib import Path
from datetime import datetime

from common.http import SESSION, headers
from common.logs import setup_logging
from common.schema import normalize_rows
from common.seasons import CURRENT_SEASON, league_dir, label

logger = logging.getLogger(__name__)

BASE_URL = "https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"
HEADERS = headers()

LEAGUES = {
    "E0":  {"name": "Premier League",  "dir": "premier_league"},
    "D1":  {"name": "Bundesliga",      "dir": "bundesliga"},
    "SP1": {"name": "La Liga",         "dir": "la_liga"},
    "I1":  {"name": "Serie A",         "dir": "serie_a"},
    "P1":  {"name": "Primeira Liga",   "dir": "primeira_liga"},
    "T1":  {"name": "Süper Lig",       "dir": "super_lig"},
}

# Mapovanie stĺpcov football-data.co.uk → náš formát
COL_MAP = {
    "HS":       "home_shots",
    "AS":       "away_shots",
    "HST":      "home_shots_on_target",
    "AST":      "away_shots_on_target",
    "HF":       "home_fouls",
    "AF":       "away_fouls",
    "HC":       "home_corners",
    "AC":       "away_corners",
    "HY":       "home_yellow",
    "AY":       "away_yellow",
    "HR":       "home_red",
    "AR":       "away_red",
}

# football-data.co.uk ich nemá, dopĺňa ich offsides_espn.py
OFFSIDE_COLUMNS = ["home_offsides", "away_offsides"]

OUT_COLUMNS = [
    "match_id", "season", "date", "round",
    "referee", "home_team", "away_team", "home_score", "away_score",
    "home_shots", "away_shots",
    "home_shots_on_target", "away_shots_on_target",
    "home_corners", "away_corners",
    "home_fouls", "away_fouls",
    "home_yellow", "away_yellow",
    "home_red", "away_red",
    "home_offsides", "away_offsides",
    "status",
]


def _parse_date(raw: str) -> str:
    """Konvertuje DD/MM/YYYY na YYYY-MM-DD."""
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(raw.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw.strip()


def _int_or_empty(val: str) -> str:
    v = val.strip()
    if not v:
        return ""
    try:
        return str(int(float(v)))
    except (ValueError, TypeError):
        return ""


def _make_match_id(code: str, date: str, home: str, away: str) -> str:
    h = home.replace(" ", "")[:8].upper()
    a = away.replace(" ", "")[:8].upper()
    d = date.replace("-", "")
    return f"{code}_{d}_{h}_{a}"


def parse_csv(content: str, code: str, season_label: str) -> list[dict]:
    reader = csv.DictReader(StringIO(content))
    rows = []
    for i, r in enumerate(reader):
        home = r.get("HomeTeam", "").strip()
        away = r.get("AwayTeam", "").strip()
        if not home or not away:
            continue

        date_raw = r.get("Date", "").strip()
        date = _parse_date(date_raw) if date_raw else ""

        fthg = r.get("FTHG", "").strip()
        ftag = r.get("FTAG", "").strip()
        is_played = bool(fthg and ftag)

        row = {
            "match_id":  _make_match_id(code, date, home, away),
            "season":    season_label,
            "date":      date,
            "round":     "",
            "referee":   r.get("Referee", "").strip(),
            "home_team": home,
            "away_team": away,
            "home_score": fthg if is_played else "",
            "away_score": ftag if is_played else "",
            "status":    "full_time" if is_played else "pre_match",
        }

        for src, dst in COL_MAP.items():
            row[dst] = _int_or_empty(r.get(src, "")) if is_played else ""

        rows.append(row)

    return rows


def fetch_league(code: str, season: str) -> str:
    url = BASE_URL.format(season=season, code=code)
    logger.info("Sťahujem %s …", url)
    resp = SESSION.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = "utf-8-sig"
    return resp.text


def apply_corrections(rows: list[dict], league_dir: Path) -> int:
    """Aplikuje manuálne korekcie z corrections.json. Vracia počet aplikovaných opráv."""
    corrections_path = league_dir / "corrections.json"
    if not corrections_path.exists():
        return 0
    import json
    corrections = json.loads(corrections_path.read_text(encoding="utf-8"))
    idx = {r["match_id"]: r for r in rows}
    applied = 0
    for c in corrections:
        match_id = c.get("match_id")
        field = c.get("field")
        value = c.get("value")
        if match_id in idx and field in OUT_COLUMNS:
            idx[match_id][field] = str(value)
            applied += 1
            logger.info("Korekcia: %s.%s = %s (%s)", match_id, field, value, c.get("note", ""))
    return applied


def save_matches(rows: list[dict], out_csv: Path, season: str | None = None):
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=OUT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(normalize_rows(rows, season))


def preserve_referees(rows: list[dict], out_csv: Path) -> int:
    """Prenesie rozhodcov z existujúceho CSV do nových riadkov podľa match_id."""
    if not out_csv.exists():
        return 0
    with open(out_csv, encoding="utf-8", newline="") as f:
        existing = {r["match_id"]: r.get("referee", "") for r in csv.DictReader(f)}
    preserved = 0
    for row in rows:
        ref = existing.get(row["match_id"], "")
        if ref and not row.get("referee"):
            row["referee"] = ref
            preserved += 1
    return preserved


def preserve_offsides(rows: list[dict], out_csv: Path) -> int:
    """Prenesie ofsajdy z existujúceho CSV (zdroj sťahovania ich neobsahuje)."""
    if not out_csv.exists():
        return 0
    with open(out_csv, encoding="utf-8", newline="") as f:
        existing = {r["match_id"]: r for r in csv.DictReader(f)}
    preserved = 0
    for row in rows:
        old = existing.get(row["match_id"], {})
        if row["status"] == "full_time" and all(old.get(c) for c in OFFSIDE_COLUMNS):
            row.update({c: old[c] for c in OFFSIDE_COLUMNS})
            preserved += 1
    return preserved


def update_league(code: str, season: str = CURRENT_SEASON) -> dict:
    """Stiahne CSV ligy a prepíše matches.csv (rozhodcovia doplnení inými skriptami sa zachovajú).
    Vracia štatistiku {"matches", "played", "scheduled", "with_referee"}."""
    meta = LEAGUES[code]
    data_dir = league_dir(meta["dir"], season)
    out_csv = data_dir / "matches.csv"

    rows = parse_csv(fetch_league(code, season), code, label(season))
    n_preserved = preserve_referees(rows, out_csv)
    preserve_offsides(rows, out_csv)
    n_corrections = apply_corrections(rows, data_dir)
    save_matches(rows, out_csv, season)

    stats = {
        "matches": len(rows),
        "played": sum(1 for r in rows if r["status"] == "full_time"),
        "scheduled": sum(1 for r in rows if r["status"] == "pre_match"),
        "with_referee": sum(1 for r in rows if r.get("referee")),
    }
    logger.info("%s: %s, zachovaných sudcov %d, korekcií %d → %s",
                meta["name"], stats, n_preserved, n_corrections, out_csv)
    return stats


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="football-data.co.uk scraper")
    parser.add_argument("--league", nargs="+", choices=list(LEAGUES.keys()),
                        default=list(LEAGUES.keys()), help="Liga(y) na stiahnutie (default: všetky)")
    parser.add_argument("--season", default=CURRENT_SEASON,
                        help=f"Sezóna, napr. 2627 = 2026/27 (default: {CURRENT_SEASON})")
    args = parser.parse_args()

    for i, code in enumerate(args.league):
        update_league(code, args.season)
        if i < len(args.league) - 1:
            time.sleep(1.0)
    logger.info("Hotovo.")


if __name__ == "__main__":
    main()
