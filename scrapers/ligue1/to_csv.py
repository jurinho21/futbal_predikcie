"""
Ligue 1: JSON súbory zápasov → data/ligue1_{sezóna}/matches.csv.

Použitie:
    python -m scrapers.ligue1.to_csv [--season 2627]
"""

import csv
import json
import logging
import argparse

from common.logs import setup_logging
from common.schema import normalize_rows
from common.seasons import CURRENT_SEASON
from scrapers.ligue1.scraper import data_dir_for

logger = logging.getLogger(__name__)

COLUMNS = [
    "match_id", "season", "date", "round",
    "referee", "stadium", "attendance",
    "home_team", "away_team", "home_score", "away_score",
    "home_formation", "away_formation",
    "home_possession", "away_possession",
    "home_shots", "away_shots",
    "home_shots_on_target", "away_shots_on_target",
    "home_shots_off_target", "away_shots_off_target",
    "home_shots_blocked", "away_shots_blocked",
    "home_corners", "away_corners",
    "home_fouls", "away_fouls",
    "home_yellow", "away_yellow",
    "home_red", "away_red",
    "home_xg", "away_xg",
    "home_offsides", "away_offsides",
    "home_passes", "away_passes",
    "home_passes_accurate", "away_passes_accurate",
    "home_tackles", "away_tackles",
    "home_tackles_won", "away_tackles_won",
    "home_saves", "away_saves",
    "home_clearances", "away_clearances",
    "home_big_chances_missed", "away_big_chances_missed",
    "home_aerials_won", "away_aerials_won",
    "status",
]


def export_csv(season: str = CURRENT_SEASON) -> int:
    """Zapíše matches.csv zo všetkých JSON (aj naplánovaných — tie majú status pre_match).
    Vracia počet riadkov."""
    data_dir = data_dir_for(season)
    out_csv = data_dir / "matches.csv"
    rows = []
    for path in sorted(data_dir.glob("*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        rows.append({col: d.get(col, "") for col in COLUMNS})

    def sort_key(r):
        try:
            rnd = int(r["round"])
        except (ValueError, TypeError):
            rnd = 999
        return (rnd, str(r.get("date", "")))

    rows.sort(key=sort_key)
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(normalize_rows(rows, season))

    with_stats = sum(1 for r in rows if r["home_shots"] not in ("", None))
    logger.info("Ligue 1: %d riadkov → %s (so štatistikami %d, so sudcom %d)",
                len(rows), out_csv, with_stats, sum(1 for r in rows if r["referee"]))
    return len(rows)


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Ligue 1 JSON → matches.csv")
    parser.add_argument("--season", default=CURRENT_SEASON, help="Sezóna, napr. 2627 = 2026/27")
    export_csv(parser.parse_args().season)


if __name__ == "__main__":
    main()
