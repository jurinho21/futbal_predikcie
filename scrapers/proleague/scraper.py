"""
Jupiler Pro League — scraper proleague.be (SSR JSON __NEXT_DATA__ zo stránok zápasov).
Jeden JSON na zápas priamo v data/proleague_{sezóna}/.

Zápasy sa objavujú z kalendára (aktuálne kolo) a potom prehľadávaním do šírky:
každá stránka zápasu odkazuje na ďalšie zápasy. Server vracia len aktuálne kolo,
staršie kolá si stránka načíta v prehliadači — tie sa dajú doplniť len ak na ne
vedú odkazy z už známych zápasov.

Použitie:
    python -m scrapers.proleague.scraper                  # nové + neodohrané zápasy
    python -m scrapers.proleague.scraper --slug <slug>    # jeden konkrétny zápas
    python -m scrapers.proleague.scraper --force          # stiahne znovu aj existujúce
Potom: python -m scrapers.proleague.to_csv
"""

import sys
import json
import re
import time
import logging
import argparse
from pathlib import Path
from datetime import datetime
from collections import deque

from common.http import SESSION, headers
from common.logs import setup_logging
from common.seasons import CURRENT_SEASON, league_dir, start_year
from scrapers.window import is_far

logger = logging.getLogger(__name__)

LEAGUE_KEY = "proleague"
BASE_URL   = "https://www.proleague.be"
MATCH_URL  = BASE_URL + "/fr/matchs/{slug}"


def data_dir_for(season: str) -> Path:
    return league_dir(LEAGUE_KEY, season)


def slug_season(season: str) -> str:
    """'2627' → '2026-2027' (formát v slugoch zápasov)."""
    y = start_year(season)
    return f"{y}-{y + 1}"


SLUG_RE = re.compile(
    r'saison-\d{4}-\d{4}-jupiler-pro-league-\d+-[a-z0-9-]+-vs-[a-z0-9-]+'
)

HEADERS = headers(Accept="text/html,application/xhtml+xml")

STAT_MAP = {
    "totalScoringAtt":      "shots",
    "ontargetScoringAtt":   "shots_on_target",
    "shotOffTarget":        "shots_off_target",
    "blockedScoringAtt":    "shots_blocked",
    "wonCorners":           "corners",
    "cornerTaken":          "corners_taken",
    "lostCorners":          "corners_conceded",
    "fkFoulLost":           "fouls",
    "fkFoulWon":            "fouls_won",
    "totalYelCard":         "yellow_cards",
    "totalRedCard":         "red_cards",
    "possessionPercentage": "possession",
    "totalPass":            "passes",
    "accuratePass":         "passes_accurate",
    "totalOffside":         "offsides",
    "wonTackle":            "tackles_won",
    "totalTackle":          "tackles",
    "saves":                "saves",
    "totalClearance":       "clearances",
    "bigChanceMissed":      "big_chances_missed",
    "goals":                "goals",
    "goalAssist":           "assists",
}


# ---------------------------------------------------------------------------
# Sieťové funkcie
# ---------------------------------------------------------------------------

def _get_html(url: str) -> str:
    resp = SESSION.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.text


def _get_build_hash(html: str) -> str | None:
    m = re.search(r'/_next/static/([^/]+)/_buildManifest', html)
    return m.group(1) if m else None


def _extract_next_data(html: str) -> dict:
    m = re.search(r'__NEXT_DATA__[^>]+>(.*?)</script>', html, re.DOTALL)
    if not m:
        raise ValueError("__NEXT_DATA__ nenájdené")
    return json.loads(m.group(1))


def extract_slugs_from_html(html: str, season: str) -> set[str]:
    """Extrahuje všetky match slugy z HTML stránky."""
    found = set(SLUG_RE.findall(html))
    return {s for s in found if season in s}


def _collect_slugs(obj, season: str, out: set):
    """Rekurzívne prehľadá JSON štruktúru a zbiera match slugy."""
    if isinstance(obj, str):
        if season in obj and SLUG_RE.search(obj):
            out.add(SLUG_RE.search(obj).group(0))
    elif isinstance(obj, dict):
        slug = obj.get("slug")
        if isinstance(slug, str) and season in slug and SLUG_RE.fullmatch(slug):
            out.add(slug)
        for v in obj.values():
            _collect_slugs(v, season, out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_slugs(item, season, out)


def extract_slugs_from_next_data(html: str, season: str) -> set[str]:
    """Extrahuje slugy z __NEXT_DATA__ JSON bloku — zachytí aj nadchádzajúce zápasy."""
    try:
        nd = _extract_next_data(html)
        found: set[str] = set()
        _collect_slugs(nd, season, found)
        return found
    except Exception as exc:
        logger.warning("Chyba pri parsovaní __NEXT_DATA__: %s", exc)
        return set()


# ---------------------------------------------------------------------------
# Parsovanie
# ---------------------------------------------------------------------------

def _extract_team_stats(team_stats: dict) -> dict:
    raw = team_stats.get("stats") or {}
    return {
        our_key: raw[opta_key]
        for opta_key, our_key in STAT_MAP.items()
        if raw.get(opta_key) is not None
    }


def _get_referee(referees: list) -> str:
    for r in referees or []:
        if isinstance(r, dict) and (r.get("role") or {}).get("type") == "Referee":
            return (r.get("referee") or {}).get("name", "")
    return ""


def parse_match(html: str, slug: str = "") -> dict:
    nd   = _extract_next_data(html)
    data = nd["props"]["pageProps"]["data"]
    game  = data.get("game") or {}
    stats = data.get("stats") or {}

    home_info = game.get("homeTeam") or {}
    away_info = game.get("awayTeam") or {}
    gameweek  = game.get("gameweek") or {}

    date_raw = game.get("date", "")
    try:
        date_str = datetime.fromisoformat(date_raw).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        date_str = str(date_raw)[:10]

    period = (game.get("period") or {}).get("type", "")

    return {
        "slug":           slug,
        "date":           date_str,
        "round":          gameweek.get("week"),
        "round_name":     gameweek.get("name", ""),
        "status":         period,
        "referee":        _get_referee(game.get("referees")),
        "attendance":     game.get("attendance"),
        "home_team":      home_info.get("name", ""),
        "away_team":      away_info.get("name", ""),
        "home_score":     game.get("homeScore"),
        "away_score":     game.get("awayScore"),
        "home_formation": game.get("homeFormation"),
        "away_formation": game.get("awayFormation"),
        "home":           _extract_team_stats(stats.get("homeTeamStats") or {}),
        "away":           _extract_team_stats(stats.get("awayTeamStats") or {}),
    }


# ---------------------------------------------------------------------------
# Ukladanie
# ---------------------------------------------------------------------------

def save_match(parsed: dict, data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / f"{parsed['slug']}.json"
    path.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_existing_slugs(data_dir: Path) -> set[str]:
    return {p.stem for p in data_dir.glob("*.json")} if data_dir.exists() else set()


def load_unfinished_slugs(data_dir: Path) -> set[str]:
    """Slugy uložených zápasov, ktoré ešte neboli odohraté (na re-fetch)."""
    unfinished = set()
    for p in data_dir.glob("*.json") if data_dir.exists() else []:
        try:
            if json.loads(p.read_text(encoding="utf-8")).get("home_score") is None:
                unfinished.add(p.stem)
        except Exception:
            pass
    return unfinished


def load_far_slugs(data_dir: Path) -> set[str]:
    """Uložené neodohrané zápasy s termínom ďaleko vpredu."""
    out = set()
    for slug in load_unfinished_slugs(data_dir):
        try:
            d = json.loads((data_dir / f"{slug}.json").read_text(encoding="utf-8"))
        except Exception:
            continue
        if is_far(d.get("date", "")):
            out.add(slug)
    return out


def discover_seed_slugs(season: str) -> set[str]:
    """Slugy zápasov z kalendára (aktuálne kolo + odkazy v __NEXT_DATA__)."""
    cal_html = _get_html(BASE_URL + "/fr/jpl-calendar")
    return extract_slugs_from_html(cal_html, season) | extract_slugs_from_next_data(cal_html, season)


def update(season: str = CURRENT_SEASON, force: bool = False, delay: float = 1.5) -> dict:
    """Stiahne nové a neodohrané zápasy sezóny (BFS po odkazoch medzi zápasmi).
    Vracia {"fetched", "skipped", "errors", "discovered"}."""
    data_dir = data_dir_for(season)
    slug_s = slug_season(season)
    try:
        seeds = discover_seed_slugs(slug_s)
    except Exception as exc:
        logger.warning("Kalendár nedostupný (%s) — pokračujem len s uloženými zápasmi", exc)
        seeds = set()

    existing = set() if force else load_existing_slugs(data_dir)
    unfinished = set() if force else load_unfinished_slugs(data_dir)
    if not force:
        unfinished -= load_far_slugs(data_dir)
    to_skip = existing - unfinished

    discovered: set[str] = seeds | existing
    queue: deque[str] = deque(sorted((seeds - to_skip) | unfinished))
    logger.info("Pro League: seed %d, uložených %d, na re-fetch %d", len(seeds), len(existing), len(unfinished))

    ok = fail = 0
    while queue:
        slug = queue.popleft()
        try:
            html = _get_html(MATCH_URL.format(slug=slug))
            new_slugs = (extract_slugs_from_html(html, slug_s) |
                         extract_slugs_from_next_data(html, slug_s)) - discovered
            discovered |= new_slugs
            queue.extend(sorted(new_slugs))
            parsed = parse_match(html, slug=slug)
            save_match(parsed, data_dir)
            logger.info("[Q:%d] ✓  %s  (%s vs %s  %s-%s  status:%s  +%d nových)", len(queue), slug[:65],
                        parsed.get("home_team", "?"), parsed.get("away_team", "?"),
                        parsed.get("home_score", "?"), parsed.get("away_score", "?"),
                        parsed.get("status", ""), len(new_slugs))
            ok += 1
        except Exception as exc:
            logger.warning("[Q:%d] ✗  %s — %s", len(queue), slug[:65], exc)
            fail += 1
        if queue:
            time.sleep(delay)

    logger.info("Hotovo: %d OK, %d chýb | objavených %d | Dáta: %s", ok, fail, len(discovered), data_dir)
    return {"fetched": ok, "skipped": len(to_skip), "errors": fail, "discovered": len(discovered)}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Jupiler Pro League scraper")
    parser.add_argument("--slug",   help="Slug konkrétneho zápasu")
    parser.add_argument("--force",  action="store_true", help="Stiahne znovu aj existujúce zápasy")
    parser.add_argument("--delay",  type=float, default=1.5, help="Pauza medzi requestmi (s)")
    parser.add_argument("--season", default=CURRENT_SEASON,
                        help=f"Sezóna, napr. 2627 = 2026/27 (default: {CURRENT_SEASON})")
    args = parser.parse_args()

    if args.slug:
        parsed = parse_match(_get_html(MATCH_URL.format(slug=args.slug)), slug=args.slug)
        logger.info("Uložené: %s", save_match(parsed, data_dir_for(args.season)))
        sys.stdout.buffer.write(json.dumps(parsed, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
        return

    update(args.season, force=args.force, delay=args.delay)


if __name__ == "__main__":
    main()
