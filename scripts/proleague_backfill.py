"""
Jednorazový skript: dohľadá zápasy Pro League, ktoré BFS scraper nenašiel (napr. prvé kolá sezóny).

proleague.be otvorí zápas len pod presnou adresou:
    saison-2026-2027-jupiler-pro-league-{kolo}-{domáci}-vs-{hostia}-{číslo}
Kto s kým a kedy hral, vieme z football-data.co.uk (B1.csv); tvar názvov tímov v adrese
z už stiahnutých zápasov; čísla zápasov idú po kolách za sebou (9 na kolo). Pre každý
chýbajúci zápas sa skúšajú voľné čísla jeho kola — stačí pár požiadaviek na zápas.

Spustenie z koreňa projektu:
    python -m scripts.proleague_backfill              # aktuálna sezóna
    python -m scripts.proleague_backfill --dry-run    # len vypíše, čo chýba
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import re
import time
from collections import Counter, defaultdict
from datetime import datetime

from common.http import SESSION, headers
from common.logs import setup_logging
from common.seasons import CURRENT_SEASON
from scrapers.proleague.scraper import (
    HEADERS, MATCH_URL, data_dir_for, parse_match, save_match, slug_season,
)
from scrapers.proleague.to_csv import export_csv

logger = logging.getLogger(__name__)

PER_ROUND = 9
SLUG_PARTS = re.compile(r"jupiler-pro-league-(\d+)-(.+)-vs-(.+)-(\d+)$")


def load_existing(data_dir) -> list[dict]:
    out = []
    for p in sorted(data_dir.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        m = SLUG_PARTS.search(d.get("slug", ""))
        if m:
            d["_round"], d["_home_slug"], d["_away_slug"], d["_id"] = int(m[1]), m[2], m[3], int(m[4])
            out.append(d)
    return out


def fetch_b1(season: str) -> list[dict]:
    url = f"https://www.football-data.co.uk/mmz4281/{season}/B1.csv"
    resp = SESSION.get(url, headers=headers(), timeout=20)
    resp.raise_for_status()
    resp.encoding = "utf-8-sig"
    rows = []
    for r in csv.DictReader(io.StringIO(resp.text)):
        if not r.get("HomeTeam") or not r.get("FTHG"):
            continue
        rows.append({"date": datetime.strptime(r["Date"], "%d/%m/%Y").strftime("%Y-%m-%d"),
                     "time": r.get("Time", ""), "home": r["HomeTeam"].strip(), "away": r["AwayTeam"].strip(),
                     "hs": int(r["FTHG"]), "as": int(r["FTAG"])})
    return rows


def learn_names(b1: list[dict], existing: list[dict]) -> dict[str, tuple[str, str]]:
    """{názov v B1: (názov na proleague.be, tvar v adrese)} podľa zápasov zhodných dátumom a skóre."""
    by_key = defaultdict(list)
    for d in existing:
        if d.get("home_score") is not None:
            by_key[(d["date"], d["home_score"], d["away_score"])].append(d)
    votes: dict[str, Counter] = defaultdict(Counter)
    for r in b1:
        cands = by_key.get((r["date"], r["hs"], r["as"]), [])
        if len(cands) == 1:
            d = cands[0]
            votes[r["home"]][(d["home_team"], d["_home_slug"])] += 1
            votes[r["away"]][(d["away_team"], d["_away_slug"])] += 1
    return {name: c.most_common(1)[0][0] for name, c in votes.items()}


def try_fetch(slug: str) -> dict | None:
    resp = SESSION.get(MATCH_URL.format(slug=slug), headers=HEADERS, timeout=20)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return parse_match(resp.text, slug=slug)


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Dohľadá chýbajúce zápasy Pro League")
    parser.add_argument("--season", default=CURRENT_SEASON)
    parser.add_argument("--delay", type=float, default=0.7)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    data_dir = data_dir_for(args.season)
    existing = load_existing(data_dir)
    b1 = fetch_b1(args.season)
    names = learn_names(b1, existing)
    unknown = sorted({t for r in b1 for t in (r["home"], r["away"])} - set(names))
    if unknown:
        raise SystemExit(f"Nepreložené tímy z B1: {unknown}")

    have_pairs = {(d["home_team"], d["away_team"]) for d in existing}
    missing = [r for r in sorted(b1, key=lambda r: (r["date"], r["time"]))
               if (names[r["home"]][0], names[r["away"]][0]) not in have_pairs]
    used_ids = {d["_id"] for d in existing}
    rounds_have = {d["_round"] for d in existing}
    first_known = min(d["_id"] - (d["_round"] - 1) * PER_ROUND for d in existing)   # číslo 1. zápasu 1. kola
    missing_rounds = [r for r in range(1, max(rounds_have)) if r not in rounds_have]
    logger.info("B1: %d odohraných, máme %d, chýba %d; chýbajúce kolá %s; čísla od %d",
                len(b1), len(existing), len(missing), missing_rounds, first_known)
    if args.dry_run:
        for r in missing:
            logger.info("  %s %s — %s (%d:%d)", r["date"], r["home"], r["away"], r["hs"], r["as"])
        return

    # Odhad kola podľa poradia dátumov (9 zápasov na kolo); pri neúspechu sa skúsia aj ostatné chýbajúce kolá.
    found = failed = requests = 0
    season_slug = slug_season(args.season)
    for i, r in enumerate(missing):
        guess = missing_rounds[min(i // PER_ROUND, len(missing_rounds) - 1)]
        order = [guess] + [x for x in missing_rounds if x != guess]
        (home_name, home_slug), (away_name, away_slug) = names[r["home"]], names[r["away"]]
        hit = None
        for rnd in order:
            ids = [first_known + (rnd - 1) * PER_ROUND + k for k in range(PER_ROUND)]
            for mid in (x for x in ids if x not in used_ids):
                slug = f"saison-{season_slug}-jupiler-pro-league-{rnd}-{home_slug}-vs-{away_slug}-{mid}"
                requests += 1
                parsed = try_fetch(slug)
                time.sleep(args.delay)
                if parsed:
                    hit = (parsed, mid)
                    break
            if hit:
                break
        if not hit:
            failed += 1
            logger.warning("✗ %s %s — %s: nenájdené", r["date"], home_name, away_name)
            continue
        parsed, mid = hit
        used_ids.add(mid)
        ok = parsed["date"] == r["date"] and (parsed["home_score"], parsed["away_score"]) == (r["hs"], r["as"])
        save_match(parsed, data_dir)
        found += 1
        logger.info("✓ kolo %s  %s — %s %s:%s  rozhodca %s%s", parsed["round"], parsed["home_team"], parsed["away_team"],
                    parsed["home_score"], parsed["away_score"], parsed["referee"] or "—",
                    "" if ok else "  (POZOR: dátum/skóre nesedí s B1)")

    rows = export_csv(args.season)
    logger.info("Hotovo: nájdených %d, nenájdených %d, požiadaviek %d; matches.csv %d riadkov",
                found, failed, requests, rows)


if __name__ == "__main__":
    main()
