"""
Ligue 1 — scraper API ma-api.ligue1.fr. Tímové štatistiky sa agregujú z hráčskych Opta štatistík.
Jeden JSON na zápas priamo v data/ligue1_{sezóna}/. API vracia vždy aktuálnu sezónu.

Použitie:
    python -m scrapers.ligue1.scraper                   # nové + neodohrané zápasy
    python -m scrapers.ligue1.scraper --id <match_id>   # jeden konkrétny zápas
    python -m scrapers.ligue1.scraper --force           # stiahne znovu aj existujúce
Potom: python -m scrapers.ligue1.to_csv
"""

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

LEAGUE_KEY      = "ligue1"
BASE_URL        = "https://ma-api.ligue1.fr"
CHAMPIONSHIP_ID = 1   # Ligue 1 McDonald's
# API občas zmení zápis názvu; model aj vyhodnotenie tipov porovnávajú názvy presne.
TEAM_NAMES      = {"Le Mans FC": "LE Mans FC"}


def _team_name(side: dict) -> str:
    name = (side.get("clubIdentity") or {}).get("shortName", "")
    return TEAM_NAMES.get(name, name)

HEADERS = headers(Accept="application/json", Referer="https://ligue1.com/")


def data_dir_for(season: str) -> Path:
    return league_dir(LEAGUE_KEY, season)


# Opta stat kľúče pre agregáciu na tímovú úroveň
TEAM_STATS = [
    "total_scoring_att",
    "ontarget_scoring_att",
    "shot_off_target",
    "blocked_scoring_att",
    "won_corners",
    "corner_taken",
    "fouls",
    "was_fouled",
    "yellow_card",
    "red_card",
    "second_yellow",
    "expected_goals",
    "total_offside",
    "total_pass",
    "accurate_pass",
    "total_tackle",
    "won_tackle",
    "saves",
    "total_clearance",
    "big_chance_missed",
    "big_chance_created",
    "touches",
    "aerial_won",
    "aerial_lost",
    "interception",
    "duel_won",
    "duel_lost",
    "total_distance",
    "hit_woodwork",
]


def _get(endpoint: str) -> dict:
    resp = SESSION.get(BASE_URL + endpoint, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    return resp.json()


def fetch_calendar() -> dict[int, list[str]]:
    """Vráti {gameweek_number: [match_id, ...]} pre celú sezónu."""
    data = _get(f"/championship-calendar/{CHAMPIONSHIP_ID}")
    result = {}
    for gw_num, gw in data.get("gameWeeks", {}).items():
        result[int(gw_num)] = gw.get("matchesIds", [])
    return result


def _get_referee(officials: list) -> str:
    for o in officials or []:
        if isinstance(o, dict) and o.get("type") == 1:
            return o.get("name", "")
    return ""


def _aggregate_stats(players: dict) -> dict:
    """Agreguje hráčske stats do tímových — len pre hráčov čo hrali."""
    agg = {k: 0.0 for k in TEAM_STATS}
    for p in players.values():
        if not p.get("playedMatch"):
            continue
        stats = p.get("stats") or {}
        for k in TEAM_STATS:
            v = stats.get(k)
            if isinstance(v, (int, float)):
                agg[k] += v
    return agg


def _round_stat(v: float, is_float: bool = False) -> int | float | None:
    if v == 0.0:
        return None
    return round(v, 3) if is_float else int(round(v))


def parse_match(raw: dict, match_id: str) -> dict:
    home    = raw.get("home") or {}
    away    = raw.get("away") or {}
    stadium = raw.get("stadium") or {}

    date_str = local_kickoff(raw.get("date", ""))   # API dáva UTC → "RRRR-MM-DD HH:MM" slovenský čas

    status = (raw.get("period") or "").replace("fullTime", "full_time")
    is_played = status == "full_time"

    h_stats = _aggregate_stats(home.get("players") or {}) if is_played else {}
    a_stats = _aggregate_stats(away.get("players") or {}) if is_played else {}

    # Possession z dotykov
    h_touch = h_stats.get("touches") or 0
    a_touch = a_stats.get("touches") or 0
    total_touch = h_touch + a_touch
    home_poss = round(h_touch / total_touch * 100) if total_touch > 0 else None
    away_poss = round(a_touch / total_touch * 100) if total_touch > 0 else None

    def s(stats: dict, key: str, is_float: bool = False):
        if not is_played:
            return None
        v = stats.get(key, 0.0)
        return _round_stat(v, is_float)

    return {
        "match_id":             match_id,
        "season":               raw.get("season"),
        "date":                 date_str,
        "round":                raw.get("gameWeekNumber"),
        "status":               (raw.get("period") or "").replace("fullTime", "full_time"),
        "referee":              _get_referee(raw.get("officials")),
        "attendance":           stadium.get("attendance"),
        "stadium":              stadium.get("name", ""),
        "home_team":            _team_name(home),
        "away_team":            _team_name(away),
        "home_score":           home.get("score"),
        "away_score":           away.get("score"),
        "home_formation":       home.get("formation"),
        "away_formation":       away.get("formation"),
        "home_possession":      home_poss,
        "away_possession":      away_poss,
        "home_shots":           s(h_stats, "total_scoring_att"),
        "away_shots":           s(a_stats, "total_scoring_att"),
        "home_shots_on_target": s(h_stats, "ontarget_scoring_att"),
        "away_shots_on_target": s(a_stats, "ontarget_scoring_att"),
        "home_shots_off_target":s(h_stats, "shot_off_target"),
        "away_shots_off_target":s(a_stats, "shot_off_target"),
        "home_shots_blocked":   s(h_stats, "blocked_scoring_att"),
        "away_shots_blocked":   s(a_stats, "blocked_scoring_att"),
        "home_corners":         s(h_stats, "won_corners"),
        "away_corners":         s(a_stats, "won_corners"),
        "home_fouls":           s(h_stats, "fouls"),
        "away_fouls":           s(a_stats, "fouls"),
        "home_yellow":          s(h_stats, "yellow_card"),
        "away_yellow":          s(a_stats, "yellow_card"),
        "home_red":             s(h_stats, "red_card"),
        "away_red":             s(a_stats, "red_card"),
        "home_xg":              s(h_stats, "expected_goals", is_float=True),
        "away_xg":              s(a_stats, "expected_goals", is_float=True),
        "home_offsides":        s(h_stats, "total_offside"),
        "away_offsides":        s(a_stats, "total_offside"),
        "home_passes":          s(h_stats, "total_pass"),
        "away_passes":          s(a_stats, "total_pass"),
        "home_passes_accurate": s(h_stats, "accurate_pass"),
        "away_passes_accurate": s(a_stats, "accurate_pass"),
        "home_tackles":         s(h_stats, "total_tackle"),
        "away_tackles":         s(a_stats, "total_tackle"),
        "home_tackles_won":     s(h_stats, "won_tackle"),
        "away_tackles_won":     s(a_stats, "won_tackle"),
        "home_saves":           s(h_stats, "saves"),
        "away_saves":           s(a_stats, "saves"),
        "home_clearances":      s(h_stats, "total_clearance"),
        "away_clearances":      s(a_stats, "total_clearance"),
        "home_big_chances_missed": s(h_stats, "big_chance_missed"),
        "away_big_chances_missed": s(a_stats, "big_chance_missed"),
        "home_aerials_won":     s(h_stats, "aerial_won"),
        "away_aerials_won":     s(a_stats, "aerial_won"),
    }


def save_match(parsed: dict, data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / f"{parsed['match_id']}.json"
    path.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_settled(data_dir: Path) -> set[str]:
    """ID zápasov, ktoré netreba znovu sťahovať: odohraté (full_time) a naplánované
    ďalej ako DAYS_AHEAD dní (preMatch)."""
    settled = set()
    for p in data_dir.glob("*.json") if data_dir.exists() else []:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        status = d.get("status", "")
        if status == "full_time":
            settled.add(p.stem)
        elif status == "preMatch" and is_far(d.get("date", "")):
            settled.add(p.stem)
    return settled


def update(season: str = CURRENT_SEASON, force: bool = False, delay: float = 1.2) -> dict:
    """Stiahne zápasy z kalendára, ktoré ešte nie sú odohraté a uložené.
    Vracia {"fetched", "skipped", "errors"}."""
    data_dir = data_dir_for(season)
    calendar = fetch_calendar()
    all_ids = [mid for gw_ids in calendar.values() for mid in gw_ids]
    skip_ids = set() if force else load_settled(data_dir)
    to_fetch = [mid for mid in all_ids if mid not in skip_ids]
    logger.info("Ligue 1: %d zápasov v %d kolách, na stiahnutie %d", len(all_ids), len(calendar), len(to_fetch))

    ok = fail = 0
    for i, match_id in enumerate(to_fetch, 1):
        try:
            raw = _get(f"/championship-match/{match_id}")
            parsed = parse_match(raw, match_id)
            save_match(parsed, data_dir)
            logger.info("[%d/%d] J%s  %s %s-%s %s  (%s)", i, len(to_fetch), raw.get("gameWeekNumber", "?"),
                        parsed.get("home_team", "?"), parsed.get("home_score", "?"),
                        parsed.get("away_score", "?"), parsed.get("away_team", "?"), raw.get("period", ""))
            ok += 1
        except Exception as exc:
            logger.warning("[%d/%d] ✗  %s — %s", i, len(to_fetch), match_id, exc)
            fail += 1
        if i < len(to_fetch):
            time.sleep(delay)

    logger.info("Hotovo: %d OK, %d chýb | Dáta: %s", ok, fail, data_dir)
    return {"fetched": ok, "skipped": len(all_ids) - len(to_fetch), "errors": fail}


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Ligue 1 scraper")
    parser.add_argument("--id",     help="ID konkrétneho zápasu")
    parser.add_argument("--force",  action="store_true", help="Stiahne znovu aj existujúce")
    parser.add_argument("--delay",  type=float, default=1.2, help="Pauza medzi requestmi (s)")
    parser.add_argument("--season", default=CURRENT_SEASON,
                        help="Cieľová sezóna, napr. 2627. API vracia vždy aktuálnu sezónu.")
    args = parser.parse_args()

    if args.id:
        parsed = parse_match(_get(f"/championship-match/{args.id}"), args.id)
        logger.info("Uložené: %s", save_match(parsed, data_dir_for(args.season)))
        sys.stdout.buffer.write(json.dumps(parsed, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
        return

    update(args.season, force=args.force, delay=args.delay)


if __name__ == "__main__":
    main()
