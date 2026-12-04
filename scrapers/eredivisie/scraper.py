"""
Eredivisie — scraper JSON API eredivisie.nl. Jeden JSON na zápas priamo v data/eredivisie_{sezóna}/.

Použitie:
    python -m scrapers.eredivisie.scraper                  # stiahne/aktualizuje aktuálnu sezónu
    python -m scrapers.eredivisie.scraper --oid <oid>      # jeden konkrétny zápas
    python -m scrapers.eredivisie.scraper --debug <oid>    # vypíše surový JSON
    python -m scrapers.eredivisie.scraper --force          # stiahne znovu aj existujúce
Potom: python -m scrapers.eredivisie.to_csv
"""

import re
import sys
import json
import time
import logging
import argparse
from pathlib import Path

from common.http import SESSION, headers
from common.logs import setup_logging
from common.schema import local_kickoff
from common.seasons import CURRENT_SEASON, league_dir
from scrapers.window import is_far

logger = logging.getLogger(__name__)

LEAGUE_KEY = "eredivisie"
FIXTURES_URL = "https://eredivisie.eu/cache/site/EredivisieEN/json/fixtures.json"
MATCH_URL = (
    "https://eredivisie.nl/cache/site/EredivisieNL/json/matches"
    "/{season_id}/{oid}.json"
)
# Opta ID sezóny v URL zápasu. Pre aktuálnu sezónu sa zistí z eredivisie.nl.
SEASON_IDS = {"2526": "aouykkl1rt7zo06sg0kbzkbh0", "2627": "56cvval3nf96u0bf9rzs9h6vo"}

HEADERS = headers(Accept="application/json, */*", Referer="https://eredivisie.eu/")

# Mapovanie Opta stat typov na naše kľúče
STAT_MAP = {
    "accuratePass":         "passes_accurate",
    "blockedScoringAtt":    "shots_blocked",
    "wonCorners":           "corners",
    "cornerTaken":          "corners_taken",
    "fkFoulLost":           "fouls",
    "fkFoulWon":            "fouls_won",
    "goalAssist":           "assists",
    "goals":                "goals",
    "goalsConceded":        "goals_conceded",
    "lostCorners":          "corners_conceded",
    "ontargetScoringAtt":   "shots_on_target",
    "possessionPercentage": "possession",
    "saves":                "saves",
    "shotOffTarget":        "shots_off_target",
    "subsMade":             "substitutions",
    "totalClearance":       "clearances",
    "totalOffside":         "offsides",
    "totalPass":            "passes",
    "totalScoringAtt":      "shots",
    "totalTackle":          "tackles",
    "totalYellowCard":      "yellow_cards",
    "wonTackle":            "tackles_won",
    "formationUsed":        "formation",
}


# ---------------------------------------------------------------------------
# Sieťové funkcie
# ---------------------------------------------------------------------------

def data_dir_for(season: str) -> Path:
    return league_dir(LEAGUE_KEY, season)


def current_season_id() -> str:
    """Opta ID aktuálnej sezóny z atribútu data-current-season na eredivisie.nl."""
    html = SESSION.get("https://eredivisie.nl/", headers={**HEADERS, "Accept": "text/html"}, timeout=20).text
    m = re.search(r'data-current-season="([a-z0-9]+)"', html)
    if not m:
        raise RuntimeError("Nenašiel som data-current-season na eredivisie.nl")
    return m.group(1)


def season_id_for(season: str) -> str:
    return SEASON_IDS.get(season) or current_season_id()


def _get(url: str) -> dict:
    resp = SESSION.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.json()


def fetch_fixtures() -> list[dict]:
    """Vráti zoznam všetkých zápasov zo všetkých 34 kôl."""
    data = _get(FIXTURES_URL)
    matches = []
    for round_key, round_data in data.items():
        if not isinstance(round_data, dict):
            continue
        for m in round_data.get("matches", []):
            if not isinstance(m, dict) or not m.get("oid"):
                continue
            home = m.get("home") or {}
            away = m.get("away") or {}
            matches.append({
                "oid":    m["oid"],
                "round":  m.get("round") or round_key,
                "date":   local_kickoff(m.get("date", "")),
                "status": m.get("status", ""),
                "home":   home.get("name", ""),
                "away":   away.get("name", ""),
                "slug":   m.get("detail", ""),
            })
    return matches


def fetch_match_raw(oid: str, season_id: str) -> dict:
    return _get(MATCH_URL.format(season_id=season_id, oid=oid))


# ---------------------------------------------------------------------------
# Parsovanie
# ---------------------------------------------------------------------------

def _extract_stats(team_stats_list: list) -> dict:
    """Prevedie pole [{type, first_half, second_half, total}] na slovník."""
    result = {}
    for item in team_stats_list:
        stat_type = item.get("type")
        if not stat_type:
            continue
        key = STAT_MAP.get(stat_type, stat_type)
        result[key] = {
            "total":       item.get("total"),
            "first_half":  item.get("first_half"),
            "second_half": item.get("second_half"),
        }
    return result


def _parse_goals(goals_list: list, home_oid: str) -> list[dict]:
    parsed = []
    for g in goals_list:
        if not isinstance(g, dict):
            continue
        player = g.get("player") or {}
        assist = g.get("assist") or {}
        parsed.append({
            "minute": g.get("scored_minute"),
            "team":   "home" if g.get("team") == home_oid else "away",
            "player": player.get("name", ""),
            "assist": assist.get("name", ""),
            "type":   g.get("type", "goal"),
            "period": g.get("period"),
        })
    return parsed


def parse_match(raw: dict, oid: str = "", slug: str = "") -> dict:
    home_info = raw.get("home") or {}
    away_info = raw.get("away") or {}
    stats     = raw.get("stats") or {}

    home_stats = _extract_stats(
        (stats.get("home_team") or {}).get("team_stats", [])
    )
    away_stats = _extract_stats(
        (stats.get("away_team") or {}).get("team_stats", [])
    )

    date_str = local_kickoff(raw.get("date", ""))   # "RRRR-MM-DD HH:MM" slovenský čas

    officials = raw.get("officials") or []
    referee = next(
        (f"{o.get('given_name', '')} {o.get('family_name', '')}".strip()
         for o in officials if isinstance(o, dict) and o.get("type") == "Main"),
        ""
    )

    raw_status = raw.get("progress") or raw.get("status")
    has_stats = bool((stats.get("home_team") or {}).get("team_stats"))
    if (home_info.get("score") is not None and
            away_info.get("score") is not None and has_stats):
        computed_status = "full_time"
    else:
        computed_status = raw_status

    return {
        "oid":        oid,
        "slug":       slug,
        "date":       date_str,
        "status":     computed_status,
        "attendance": raw.get("attendance"),
        "referee":    referee,
        "home_team":  home_info.get("name", ""),
        "away_team":  away_info.get("name", ""),
        "home_score": home_info.get("score"),
        "away_score": away_info.get("score"),
        "home":       home_stats,
        "away":       away_stats,
        "goals":      _parse_goals(raw.get("goals") or [], home_info.get("oid", "")),
    }


# ---------------------------------------------------------------------------
# Ukladanie
# ---------------------------------------------------------------------------

def save_match(parsed: dict, data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / f"{parsed['oid']}.json"
    path.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_existing_oids(data_dir: Path) -> set[str]:
    return {p.stem for p in data_dir.glob("*.json")} if data_dir.exists() else set()


def load_unfinished_oids(data_dir: Path) -> set[str]:
    """Vráti OID uložených zápasov, ktoré ešte neboli odohraté (na re-fetch)."""
    unfinished = set()
    for p in data_dir.glob("*.json") if data_dir.exists() else []:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            status = (d.get("status") or "").lower()
            if d.get("home_score") is None or status not in ("full_time", "played"):
                unfinished.add(p.stem)
        except Exception:
            pass
    return unfinished


def unchanged_far(data_dir: Path, fixtures: list[dict]) -> set[str]:
    """Uložené zápasy s termínom ďaleko vpredu, ktorý sa podľa rozpisu nezmenil."""
    out = set()
    for fix in fixtures:
        path = data_dir / f"{fix['oid']}.json"
        if not path.exists() or not is_far(fix.get("date", "")):
            continue
        try:
            stored = str(json.loads(path.read_text(encoding="utf-8")).get("date", ""))[:10]
        except Exception:
            continue
        if stored == fix["date"][:10]:
            out.add(fix["oid"])
    return out


def update(season: str = CURRENT_SEASON, force: bool = False, delay: float = 1.5) -> dict:
    """Stiahne nové, odohrané bez výsledku a blízke zápasy sezóny. fixtures.json obsahuje len aktuálnu sezónu.
    Vracia {"fetched", "skipped", "errors"}."""
    data_dir = data_dir_for(season)
    season_id = season_id_for(season)
    fixtures = fetch_fixtures()
    logger.info("Sezóna %s (id %s): %d zápasov vo fixtures", season, season_id, len(fixtures))

    to_skip = set() if force else ((load_existing_oids(data_dir) - load_unfinished_oids(data_dir))
                                   | unchanged_far(data_dir, fixtures))
    to_fetch = [f for f in fixtures if f["oid"] not in to_skip]

    ok = fail = 0
    for i, fix in enumerate(to_fetch, 1):
        oid = fix["oid"]
        label = f"kolo {fix.get('round', '?'):>2}  {fix.get('home', '?')} vs {fix.get('away', '?')}"
        try:
            parsed = parse_match(fetch_match_raw(oid, season_id), oid=oid, slug=fix.get("slug", ""))
            if not parsed.get("date") or parsed["date"].startswith("None"):
                parsed["date"] = fix.get("date", "")
            save_match(parsed, data_dir)
            logger.info("[%d/%d] ✓  %s", i, len(to_fetch), label)
            ok += 1
        except Exception as exc:
            logger.warning("[%d/%d] ✗  %s — %s", i, len(to_fetch), label, exc)
            fail += 1
        if i < len(to_fetch):
            time.sleep(delay)

    logger.info("Hotovo: %d OK, %d chýb | Dáta: %s", ok, fail, data_dir)
    return {"fetched": ok, "skipped": len(fixtures) - len(to_fetch), "errors": fail}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Eredivisie scraper")
    parser.add_argument("--oid",   help="OID konkrétneho zápasu")
    parser.add_argument("--debug", metavar="OID", help="Vypíše surový JSON")
    parser.add_argument("--delay", type=float, default=1.5, help="Pauza medzi requestmi (s)")
    parser.add_argument("--force", action="store_true", help="Stiahne znovu aj už existujúce zápasy")
    parser.add_argument("--season", default=CURRENT_SEASON,
                        help=f"Sezóna, napr. 2627 = 2026/27 (default: {CURRENT_SEASON})")
    args = parser.parse_args()

    if args.debug or args.oid:
        raw = fetch_match_raw(args.debug or args.oid, season_id_for(args.season))
        out = raw if args.debug else parse_match(raw, oid=args.oid)
        if args.oid:
            logger.info("Uložené: %s", save_match(out, data_dir_for(args.season)))
        sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
        return

    update(args.season, force=args.force, delay=args.delay)


if __name__ == "__main__":
    main()
