"""
Doplní ofsajdy z ESPN API do matches.csv piatich líg z football-data.co.uk (ten ofsajdy neuvádza).

Overenie 7. 12. 2026: ofsajdy z ESPN sa zhodovali s Opta údajmi líg v Eredivisie (141 zo 141 tímových
hodnôt) a Ligue 1 (69 zo 69). V Pro League ESPN ofsajdy nemá (píše 0), preto sa tam nepoužíva.

Zapisuje len zápas, ktorého fauly a strely z ESPN sedia s tými v CSV (poistka proti zlému spárovaniu).

Použitie:
    python -m scrapers.footballdata.offsides_espn                  # všetkých 5 líg, aktuálna sezóna
    python -m scrapers.footballdata.offsides_espn --league E0 --season 2526 --dry-run
"""

import argparse
import csv
import logging
import time

from common.http import SESSION
from common.logs import setup_logging
from common.seasons import CURRENT_SEASON, league_dir
from scrapers.footballdata.referees_espn import ESPN_BASE, HEADERS, _map_team
from scrapers.footballdata.scraper import LEAGUES, OUT_COLUMNS, OFFSIDE_COLUMNS

logger = logging.getLogger(__name__)

ESPN_CODES = {"E0": "eng.1", "D1": "ger.1", "SP1": "esp.1", "I1": "ita.1", "P1": "por.1", "T1": "tur.1"}

# ESPN názvy tímov, ktoré sa nedajú spárovať podľa časti mena
TEAM_ALIASES = {
    "Manchester City": "Man City",
    "Manchester United": "Man United",
    "Nottingham Forest": "Nott'm Forest",
    "Wolverhampton Wanderers": "Wolves",
    "Borussia Mönchengladbach": "M'gladbach",
    "Eintracht Frankfurt": "Ein Frankfurt",
    "FC Cologne": "FC Koln",
    "Académico de Viseu": "Academico Viseu",
    "St. Pauli": "St Pauli",
}

CHECK_STATS = {"foulsCommitted": "fouls", "totalShots": "shots"}
MAX_CHECK_DIFF = 6      # súčet rozdielov faulov a striel oboch tímov; viac = iný zápas


def _team(name: str, teams: list[str]) -> str | None:
    alias = TEAM_ALIASES.get(name)
    return alias if alias in teams else _map_team(name, teams)


def _get(url: str) -> dict | None:
    resp = SESSION.get(url, headers=HEADERS, timeout=15)
    return resp.json() if resp.status_code == 200 else None


def offsides_from_summary(summary: dict, sides: dict, row: dict) -> tuple[str, str] | None:
    """(domáci, hostia) zo súhrnu zápasu; None, ak údaj chýba alebo kontrolné štatistiky nesedia."""
    stats = {}
    for t in summary.get("boxscore", {}).get("teams", []):
        side = sides.get(t.get("team", {}).get("id"))
        if side:
            stats[side] = {s["name"]: s.get("displayValue") for s in t.get("statistics", [])}
    try:
        values = {side: int(float(stats[side]["offsides"])) for side in ("home", "away")}
        diff = sum(abs(float(stats[side][espn]) - float(row[f"{side}_{ours}"]))
                   for side in ("home", "away") for espn, ours in CHECK_STATS.items())
    except (KeyError, ValueError, TypeError):
        return None
    if diff > MAX_CHECK_DIFF:
        return None
    return str(values["home"]), str(values["away"])


def blank_missing_offsides(rows: list[dict], share: float = 0.3) -> int:
    """ESPN píše 0:0 aj tam, kde ofsajdy nemá (Nórsko a Turecko 2025). Ak v mesiaci s aspoň 8
    zápasmi tvoria nuly a prázdne hodnoty viac než `share`, nulové dvojice vyprázdni."""
    months: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("status", "full_time") == "full_time":
            months.setdefault(r["date"][:7], []).append(r)
    blanked = 0
    for group in months.values():
        pairs = [(str(r.get("home_offsides") or ""), str(r.get("away_offsides") or "")) for r in group]
        if len(group) < 8 or sum(p in (("0", "0"), ("", "")) for p in pairs) <= share * len(group):
            continue
        for r, pair in zip(group, pairs):
            if pair == ("0", "0"):
                r["home_offsides"] = r["away_offsides"] = ""
                blanked += 1
    return blanked


def patch_offsides(code: str, season: str = CURRENT_SEASON, dry_run: bool = False) -> dict:
    """Doplní odohrané zápasy bez ofsajdov. Vracia {"filled", "missing", "unknown_teams"}."""
    espn = ESPN_CODES[code]
    path = league_dir(LEAGUES[code]["dir"], season) / "matches.csv"
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))

    todo = {(r["date"][:10], r["home_team"], r["away_team"]): r for r in rows
            if r.get("status") == "full_time" and not (r.get("home_offsides") or "").strip()}
    teams = sorted({r["home_team"] for r in rows} | {r["away_team"] for r in rows})
    filled, unknown = 0, set()

    for date in sorted({k[0] for k in todo}):
        board = _get(f"{ESPN_BASE}/{espn}/scoreboard?dates={date.replace('-', '')}&limit=30")
        for event in (board or {}).get("events", []):
            comp = event["competitions"][0]["competitors"]
            names = {c["homeAway"]: c["team"]["displayName"] for c in comp}
            home, away = _team(names["home"], teams), _team(names["away"], teams)
            unknown.update(n for n, t in ((names["home"], home), (names["away"], away)) if not t)
            row = todo.get((date, home, away))
            if row is None:
                continue
            summary = _get(f"{ESPN_BASE}/{espn}/summary?event={event['id']}")
            time.sleep(0.4)
            sides = {c["team"]["id"]: c["homeAway"] for c in comp}
            values = offsides_from_summary(summary or {}, sides, row)
            if values:
                row["home_offsides"], row["away_offsides"] = values
                filled += 1
        time.sleep(0.4)

    blanked = blank_missing_offsides(rows)
    if (filled or blanked) and not dry_run:
        fields = list(OUT_COLUMNS) + [c for c in rows[0] if c not in OUT_COLUMNS]
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, restval="")
            writer.writeheader()
            writer.writerows(rows)
    missing = sum(1 for r in todo.values() if not (r.get(OFFSIDE_COLUMNS[0]) or "").strip())
    return {"filled": filled, "blanked": blanked, "missing": missing, "unknown_teams": sorted(unknown)}


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Doplní ofsajdy z ESPN API")
    parser.add_argument("--league", nargs="+", choices=list(ESPN_CODES), default=list(ESPN_CODES))
    parser.add_argument("--season", default=CURRENT_SEASON)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    for code in args.league:
        logger.info("%s %s: %s", code, args.season, patch_offsides(code, args.season, args.dry_run))


if __name__ == "__main__":
    main()
