"""
ESPN API — zápasy, štatistiky a rozpis.

Dve použitia:
  * celé dáta ligy (Nórsko: Eliteserien; football-data.co.uk k nej štatistiky nemá)
        python -m scrapers.espn.season                       # aktuálna sezóna
        python -m scrapers.espn.season --season 2526         # predošlá
  * rozpis budúcich zápasov pre ligu z football-data.co.uk, ktorú football-data.org nemá (Turecko)

Nórsko hrá na kalendárny rok: priečinok eliteserien_2627 = sezóna 2026, eliteserien_2526 = sezóna 2025.
ESPN pri novších zápasoch rozhodcu neuvádza; pri ďalšom sťahovaní sa skúsi doplniť znova.
"""

import argparse
import csv
import logging
import time
from datetime import date, timedelta

from common.http import SESSION, headers
from common.logs import setup_logging
from common.schema import clean_name, local_kickoff
from common.seasons import CURRENT_SEASON, league_dir, start_year
from scrapers.footballdata.fixtures import FIXTURE_FIELDS
from scrapers.footballdata.offsides_espn import blank_missing_offsides
from scrapers.footballdata.referees_espn import _map_team
from scrapers.footballdata.scraper import OUT_COLUMNS

logger = logging.getLogger(__name__)

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
HEADERS = headers()
PAUSE = 0.3
FIXTURE_DAYS = 21
REFEREE_RETRY_DAYS = 30

# ligy, ktorých celé dáta sú z ESPN
LEAGUES = {"eliteserien": {"code": "nor.1", "prefix": "NOR", "name": "Eliteserien"}}

STATS = {"totalShots": "shots", "shotsOnTarget": "shots_on_target", "wonCorners": "corners",
         "foulsCommitted": "fouls", "yellowCards": "yellow", "redCards": "red", "offsides": "offsides"}


def _get(url: str) -> dict:
    resp = SESSION.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    time.sleep(PAUSE)
    return resp.json()


def match_days(code: str, probe: str) -> list[date]:
    """Dni so zápasmi v sezóne, do ktorej patrí dátum `probe` (RRRRMMDD)."""
    league = _get(f"{BASE}/{code}/scoreboard?dates={probe}")["leagues"][0]
    return sorted({date.fromisoformat(d[:10]) for d in league.get("calendar", [])})


def day_events(code: str, day: date) -> list[dict]:
    out = []
    for e in _get(f"{BASE}/{code}/scoreboard?dates={day:%Y%m%d}&limit=30").get("events", []):
        comp = e["competitions"][0]["competitors"]
        by_side = {c["homeAway"]: c for c in comp}
        kind = e["status"]["type"]
        out.append({"id": e["id"], "kickoff": local_kickoff(e["date"]),
                    "completed": bool(kind.get("completed")), "state": kind.get("state"),
                    "home": by_side["home"]["team"]["displayName"], "away": by_side["away"]["team"]["displayName"],
                    "home_score": by_side["home"].get("score", ""), "away_score": by_side["away"].get("score", ""),
                    "sides": {c["team"]["id"]: c["homeAway"] for c in comp}})
    return out


def parse_summary(summary: dict, sides: dict) -> tuple[dict, str]:
    """(stĺpce CSV so štatistikami, rozhodca). Zápas bez faulov aj striel = štatistiky chýbajú."""
    stats = {}
    for t in summary.get("boxscore", {}).get("teams", []):
        side = sides.get(t.get("team", {}).get("id"))
        for s in t.get("statistics", []) if side else []:
            ours = STATS.get(s["name"])
            if ours:
                try:
                    stats[f"{side}_{ours}"] = str(int(float(s["displayValue"])))
                except (ValueError, TypeError, KeyError):
                    pass
    if not any(int(stats.get(f"{s}_{k}", 0)) for s in ("home", "away") for k in ("fouls", "shots")):
        stats = {}
    officials = summary.get("gameInfo", {}).get("officials") or []
    return stats, clean_name(officials[0].get("fullName", "")) if officials else ""


def _read(path):
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _write(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, restval="", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def upcoming_rows(code: str, prefix: str, days: list[date], team=lambda name: name) -> tuple[list[dict], list[str]]:
    """Riadky fixtures.csv na najbližšie dni + názvy tímov, ktoré sa nepodarilo preložiť."""
    first = date.today() - timedelta(days=1)
    rows, unknown = [], set()
    for day in [d for d in days if first <= d <= first + timedelta(days=FIXTURE_DAYS)]:
        for e in day_events(code, day):
            if e["state"] != "pre":
                continue
            home, away = team(e["home"]), team(e["away"])
            if not home or not away:
                unknown.update(n for n, t in ((e["home"], home), (e["away"], away)) if not t)
                continue
            rows.append({"match_id": f"{prefix}_{e['id']}", "date": e["kickoff"], "round": "",
                         "home_team": home, "away_team": away, "referee": "", "status": "pre_match"})
    return sorted(rows, key=lambda r: r["date"]), sorted(unknown)


def update_league(key: str = "eliteserien", season: str = CURRENT_SEASON) -> dict:
    """Doplní nové odohrané zápasy a prepíše rozpis. Vracia {"played", "new", "fixtures", "with_referee"}."""
    meta = LEAGUES[key]
    data_dir = league_dir(key, season)
    path = data_dir / "matches.csv"
    rows = {r["match_id"]: r for r in _read(path)}
    year = start_year(season)
    days = match_days(meta["code"], f"{year}0801")
    new = 0
    retry_from = (date.today() - timedelta(days=REFEREE_RETRY_DAYS)).isoformat()

    for day in [d for d in days if d <= date.today()]:
        for e in day_events(meta["code"], day):
            if not e["completed"]:
                continue
            match_id = f"{meta['prefix']}_{e['id']}"
            old = rows.get(match_id)
            if old and old.get("home_fouls") and (old.get("referee") or old["date"] < retry_from):
                continue
            stats, referee = parse_summary(_get(f"{BASE}/{meta['code']}/summary?event={e['id']}"), e["sides"])
            new += old is None
            rows[match_id] = {"match_id": match_id, "season": year, "date": e["kickoff"][:10], "round": "",
                              "referee": referee or (old or {}).get("referee", ""),
                              "home_team": e["home"], "away_team": e["away"],
                              "home_score": e["home_score"], "away_score": e["away_score"],
                              **stats, "status": "full_time"}

    ordered = sorted(rows.values(), key=lambda r: (r["date"], r["match_id"]))
    blank_missing_offsides(ordered)
    _write(path, OUT_COLUMNS, ordered)
    fixtures = []
    if season == CURRENT_SEASON:
        fixtures, _ = upcoming_rows(meta["code"], meta["prefix"], days)
        _write(data_dir / "fixtures.csv", FIXTURE_FIELDS, fixtures)
    result = {"played": len(ordered), "new": new, "fixtures": len(fixtures),
              "with_referee": sum(1 for r in ordered if r.get("referee"))}
    logger.info("%s %s: %s", meta["name"], season, result)
    return result


def update_fixtures_for(key: str, code: str, prefix: str, season: str = CURRENT_SEASON) -> dict:
    """Rozpis z ESPN pre ligu, ktorej výsledky sú z football-data.co.uk (názvy tímov podľa matches.csv)."""
    data_dir = league_dir(key, season)
    rows = _read(data_dir / "matches.csv")
    if not rows:
        raise RuntimeError(f"{key}: chýba matches.csv — najprv stiahni výsledky")
    teams = sorted({r["home_team"] for r in rows} | {r["away_team"] for r in rows})
    days = match_days(code, f"{start_year(season)}0915")
    fixtures, unknown = upcoming_rows(code, prefix, days, lambda name: _map_team(name, teams))
    _write(data_dir / "fixtures.csv", FIXTURE_FIELDS, fixtures)
    logger.info("%s: %d budúcich zápasov, nepreložené tímy: %s", key, len(fixtures), unknown or "žiadne")
    return {"fixtures": len(fixtures), "unknown_teams": unknown}


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Dáta ligy z ESPN API")
    parser.add_argument("--league", choices=list(LEAGUES), default="eliteserien")
    parser.add_argument("--season", default=CURRENT_SEASON)
    parser.add_argument("--turkey-fixtures", action="store_true", help="len rozpis tureckej Süper Lig")
    args = parser.parse_args()
    if args.turkey_fixtures:
        update_fixtures_for("super_lig", "tur.1", "T1", args.season)
    else:
        update_league(args.league, args.season)


if __name__ == "__main__":
    main()
