"""
Zapíše tipy vybrané na statickej stránke (tlačidlo „Uložiť vybrané tipy“) do tips.csv ligy.

Stránka nemôže sama zapisovať na disk, preto vybrané tipy stiahne ako tipy_*.csv.
Tento príkaz ich zapíše cez model.tips.save_tips — rovnako ako Streamlit apka
(duplicity sa preskočia, takže opakovaný import nič nepokazí).

Použitie:
    python -m tools.import_tips                     # najnovšie tipy_*.csv a zaverecne_kurzy_*.csv zo Stiahnutých
    python -m tools.import_tips cesta/k/tipy.csv    # konkrétny súbor (aj viac)
    python -m tools.import_tips --dry-run           # len vypíše, čo by zapísal
"""

from __future__ import annotations

import argparse
import csv
import logging
from collections import defaultdict
from pathlib import Path

from common.logs import setup_logging
from leagues import BY_KEY
from model.tips import save_tips, set_closing_odds

logger = logging.getLogger(__name__)

DOWNLOADS = Path.home() / "Downloads"
REQUIRED = ["league_key", "season", "match_id", "home_team", "away_team", "market", "bet_type",
            "line", "direction", "model_prob", "bm_odds", "edge", "stake"]


CLOSING_REQUIRED = ["league_key", "season", "tip_id", "closing_odds", "closing_other_odds"]


def newest_export(folder: Path = DOWNLOADS, pattern: str = "tipy_*.csv") -> Path | None:
    files = sorted(folder.glob(pattern), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def is_closing(rows: list[dict]) -> bool:
    return bool(rows) and "tip_id" in rows[0] and "closing_odds" in rows[0] and "market" not in rows[0]


def import_closing(rows: list[dict], dry_run: bool = False) -> int:
    """Doplní záverečné kurzy do tips.csv príslušných líg. Vracia počet zmenených tipov."""
    groups: dict[Path, list[dict]] = defaultdict(list)
    for r in rows:
        lg = BY_KEY.get(r["league_key"])
        if lg is None:
            raise ValueError(f"Neznáma liga {r['league_key']!r}")
        groups[lg.data_dir(r["season"])].append(r)
    return sum(set_closing_odds(d, part, dry_run=dry_run) for d, part in groups.items())


def read_export(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if rows:
        required = CLOSING_REQUIRED if is_closing(rows) else REQUIRED
        missing = [c for c in required if c not in rows[0]]
        if missing:
            raise ValueError(f"{path.name}: chýbajú stĺpce {missing} — je to súbor zo statickej stránky?")
    return rows


def import_rows(rows: list[dict], dry_run: bool = False) -> dict[str, int]:
    """Zapíše tipy do tips.csv príslušných líg. Vracia {liga: počet nových}."""
    groups: dict[tuple[Path, float], list[dict]] = defaultdict(list)
    labels: dict[Path, str] = {}
    for r in rows:
        lg = BY_KEY.get(r["league_key"])
        if lg is None:
            raise ValueError(f"Neznáma liga {r['league_key']!r}")
        data_dir = lg.data_dir(r["season"])
        if not data_dir.exists():
            raise ValueError(f"Priečinok {data_dir} neexistuje")
        labels[data_dir] = lg.label(r["season"])
        tip = {k: r.get(k, "") for k in ("match_id", "home_team", "away_team", "match_date", "market", "bet_type",
                                         "line", "direction", "model_prob", "bm_odds", "edge",
                                         "recommendation", "flag", "recorded_at", "other_odds", "book")}
        groups[(data_dir, round(float(r["stake"]), 2))].append(tip)

    saved: dict[str, int] = defaultdict(int)
    for (data_dir, stake), tips in groups.items():
        n = len(tips) if dry_run else save_tips(data_dir, tips, stake=stake)
        saved[labels[data_dir]] += n
    return dict(saved)


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Zapíše tipy zo statickej stránky do tips.csv")
    parser.add_argument("files", nargs="*", type=Path, help=f"tipy_*.csv (default: najnovší v {DOWNLOADS})")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    files = args.files or [f for f in (newest_export(), newest_export(pattern="zaverecne_kurzy_*.csv")) if f]
    if not files:
        raise SystemExit(f"V {DOWNLOADS} nie je žiadny export zo stránky — ulož tipy alebo zadaj cestu k súboru.")
    rows, closing = [], []
    for f in files:
        part = read_export(f)
        logger.info("%s: %d riadkov", f, len(part))
        (closing if is_closing(part) else rows).extend(part)

    saved = import_rows(rows, dry_run=args.dry_run)
    total = sum(saved.values())
    for label, n in saved.items():
        logger.info("  %-28s %s %d", label, "zapísal by" if args.dry_run else "nových", n)
    skipped = len(rows) - total
    logger.info("Spolu %s: %d%s", "na zápis" if args.dry_run else "zapísaných", total,
                f", už uložených (preskočené): {skipped}" if skipped and not args.dry_run else "")
    updated = import_closing(closing, dry_run=args.dry_run) if closing else 0
    if closing:
        logger.info("Záverečné kurzy: %d tipov %s", updated, "by sa doplnilo" if args.dry_run else "doplnených")
    if (total or updated) and not args.dry_run:
        logger.info("Stránku obnovíš príkazom: python -m web.build")


if __name__ == "__main__":
    main()
