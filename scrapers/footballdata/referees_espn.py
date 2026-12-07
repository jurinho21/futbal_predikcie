"""
espn_referees.py — doplní rozhodcov z ESPN API do matches.csv

ESPN API je verejné, nevyžaduje API kľúč.
Podporované ligy:
    por.1  — Primeira Liga
    esp.1  — La Liga
    tur.1  — Süper Lig
    (rozšíriteľné na ďalšie)

Použitie:
    python -m scrapers.footballdata.referees_espn
    python -m scrapers.footballdata.referees_espn --dry-run
"""

import argparse
import csv
import logging
import time
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from common.http import SESSION, headers
from common.logs import setup_logging
from common.schema import clean_name

logger = logging.getLogger(__name__)

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
from common.seasons import CURRENT_SEASON, code_from_start_year, league_dir, start_year

HEADERS = headers()

LEAGUES = {
    "por.1": {"name": "Primeira Liga", "dir": "primeira_liga"},
    "esp.1": {"name": "La Liga",       "dir": "la_liga"},
    "tur.1": {"name": "Süper Lig",     "dir": "super_lig"},
}

# ESPN názvy tímov → CSV názvy
TEAM_MAP = {
    "Sporting CP":           "Sp Lisbon",
    "C.D. Nacional":         "Nacional",
    "FC Famalicao":          "Famalicao",
    "Braga":                 "Sp Braga",
    "Vitória de Guimaraes":  "Guimaraes",
    "FC Porto":              "Porto",
    "Vitória SC":            "Guimaraes",
    # La Liga
    "Atlético Madrid":       "Ath Madrid",
    "Athletic Club":         "Ath Bilbao",
    "Deportivo":             "La Coruna",
    "Espanyol":              "Espanol",
    "Rayo Vallecano":        "Vallecano",
    # Süper Lig
    "Istanbul Basaksehir":   "Buyuksehyr",
    "Erzurum BB":            "Erzurumspor",
    "Amed SFK":              "Amedspor",
    "Caykur Rizespor":       "Rizespor",
    "Fatih Karagümrük":      "Karagumruk",
    "Goztepe":               "Goztep",
    "Çorum FK":              "Corum",
    "Gaziantep FK":          "Gaziantep",
}


# ---------------------------------------------------------------------------
# Fuzzy matching
# ---------------------------------------------------------------------------

def _norm(s: str) -> str:
    nfkd = unicodedata.normalize("NFKD", s)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


def _map_team(espn_name: str, csv_teams: list[str]) -> str | None:
    if espn_name in TEAM_MAP:
        mapped = TEAM_MAP[espn_name]
        if mapped in csv_teams:
            return mapped
    n = _norm(espn_name)
    for t in csv_teams:
        if _norm(t) == n or _norm(t) in n or n in _norm(t):
            return t
    return None


def _name_tokens(name: str) -> list[str]:
    return _norm(name).replace("-", " ").split()


def canonical_referee(espn_name: str, known: set[str]) -> str:
    """ESPN píše celé meno ("Jon Ander González Esteban"), CSV často skrátené ("Jon González Esteban").
    Vráti známe meno z CSV, ak sú všetky jeho časti v mene z ESPN v rovnakom poradí a zhoda je
    jednoznačná (najdlhšia); inak meno z ESPN. Model rozlišuje rozhodcov podľa mena."""
    target = _name_tokens(espn_name)

    def in_order(short: list[str]) -> bool:
        it = iter(target)
        return all(tok in it for tok in short)

    cands = [k for k in known if k and len(_name_tokens(k)) >= 2 and in_order(_name_tokens(k))]
    if not cands:
        return espn_name
    best = max(len(_name_tokens(c)) for c in cands)
    top = [c for c in cands if len(_name_tokens(c)) == best]
    return top[0] if len(top) == 1 else espn_name


# ---------------------------------------------------------------------------
# ESPN API
# ---------------------------------------------------------------------------

def get_game_ids_for_date(league_code: str, date_str: str) -> list[dict]:
    """Vráti zoznam {id, home, away, date} pre daný dátum."""
    url = f"{ESPN_BASE}/{league_code}/scoreboard?dates={date_str}&limit=20"
    resp = SESSION.get(url, headers=HEADERS, timeout=15)
    if resp.status_code != 200:
        return []
    events = []
    for e in resp.json().get("events", []):
        comps = e.get("competitions", [{}])[0]
        competitors = comps.get("competitors", [])
        if len(competitors) < 2:
            continue
        # ESPN: competitors[0] = away, competitors[1] = home (alebo naopak)
        # Použijeme homeAway flag
        home = next((c["team"]["displayName"] for c in competitors if c.get("homeAway") == "home"), "")
        away = next((c["team"]["displayName"] for c in competitors if c.get("homeAway") == "away"), "")
        events.append({"id": e["id"], "home": home, "away": away, "date": e["date"][:10]})
    return events


def get_referee(league_code: str, game_id: str) -> str:
    """Vráti meno hlavného rozhodcu pre daný game_id."""
    url = f"{ESPN_BASE}/{league_code}/summary?event={game_id}"
    resp = SESSION.get(url, headers=HEADERS, timeout=15)
    if resp.status_code != 200:
        return ""
    officials = resp.json().get("gameInfo", {}).get("officials", [])
    return officials[0]["fullName"] if officials else ""


# ---------------------------------------------------------------------------
# Hlavná logika
# ---------------------------------------------------------------------------

def patch_league(league_code: str, dry_run: bool, season: str = CURRENT_SEASON) -> tuple[int, int, int]:
    meta = LEAGUES[league_code]
    csv_path = league_dir(meta["dir"], season) / "matches.csv"

    with open(csv_path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    fieldnames = list(rows[0].keys())

    # Zisti unikátne dátumy chýbajúcich zápasov
    missing_dates = sorted(set(
        r["date"] for r in rows
        if r.get("status") == "full_time" and not r.get("referee", "").strip()
    ))
    logger.info("%s: %d zápasov bez sudcu, %d unikátnych dátumov", meta["name"],
                sum(1 for r in rows if r.get("status") == "full_time" and not r.get("referee","").strip()),
                len(missing_dates))

    if not missing_dates:
        logger.info("%s: všetko kompletné", meta["name"])
        return 0, 0, 0

    csv_teams = list({r["home_team"] for r in rows} | {r["away_team"] for r in rows})
    # Známe mená rozhodcov (táto aj minulá sezóna) — mená z ESPN sa na ne zjednotia
    known_refs = {r.get("referee", "").strip() for r in rows}
    prev_csv = league_dir(meta["dir"], code_from_start_year(start_year(season) - 1)) / "matches.csv"
    if prev_csv.exists():
        with open(prev_csv, encoding="utf-8", newline="") as f:
            known_refs |= {r.get("referee", "").strip() for r in csv.DictReader(f)}
    # Index CSV riadkov: (date, home_team) → row
    idx = {(r["date"], r["home_team"]): r for r in rows}

    filled = not_found = no_ref = 0

    for i, d in enumerate(missing_dates):
        events = get_game_ids_for_date(league_code, d.replace("-", ""))
        if not events:
            logger.debug("Žiadne zápasy na %s", d)
            continue

        for ev in events:
            csv_home = _map_team(ev["home"], csv_teams)
            if not csv_home:
                logger.debug("Neznámy tím: %s", ev["home"])
                not_found += 1
                continue

            row = idx.get((d, csv_home))
            if not row or row.get("referee", "").strip():
                continue

            referee = get_referee(league_code, ev["id"])
            if not referee:
                no_ref += 1
                continue
            referee = canonical_referee(referee, known_refs)

            if not dry_run:
                row["referee"] = clean_name(referee)
            filled += 1
            logger.debug("%s  %s vs %s → %s", d, csv_home, row.get("away_team",""), referee)

        time.sleep(0.4)
        if (i + 1) % 10 == 0:
            logger.info("Spracovaných %d/%d dátumov, doplnených: %d", i + 1, len(missing_dates), filled)

    if not dry_run and filled > 0:
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        logger.info("%s: zapísané do %s", meta["name"], csv_path)

    return filled, not_found, no_ref


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Doplní rozhodcov z ESPN API")
    parser.add_argument("--league", nargs="+", choices=list(LEAGUES.keys()),
                        default=list(LEAGUES.keys()))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--season", default=CURRENT_SEASON, help="Sezóna, napr. 2627 = 2026/27 (default: aktuálna)")
    args = parser.parse_args()

    for code in args.league:
        filled, not_found, no_ref = patch_league(code, args.dry_run, args.season)
        status = "DRY RUN" if args.dry_run else "zapísané"
        logger.info("%s: doplnených=%d, neznámych tímov=%d, bez rozhodcu v ESPN=%d [%s]",
                    code, filled, not_found, no_ref, status)


if __name__ == "__main__":
    main()
