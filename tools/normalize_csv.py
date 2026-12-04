"""
Zjednotí formát existujúcich data/*/matches.csv (dátum, sezóna, status) podľa common.schema.
Exportéry to robia samy — tento nástroj je na staršie súbory alebo ručne upravené CSV.

Použitie:
    python -m tools.normalize_csv               # všetky ligy
    python -m tools.normalize_csv --dry-run     # len vypíše, čo by sa zmenilo
    python -m tools.normalize_csv data/ligue1_2627
"""

import argparse
import logging
from pathlib import Path

import pandas as pd

from common.logs import setup_logging
from common.schema import normalize_dataframe
from common.seasons import DATA_ROOT, code_from_dir

logger = logging.getLogger(__name__)


def normalize_file(csv_path: Path, dry_run: bool = False) -> int:
    """Vráti počet zmenených buniek."""
    df = pd.read_csv(csv_path, dtype=str, keep_default_na=False)
    out = normalize_dataframe(df, code_from_dir(csv_path.parent)).astype(str)
    before = df.reindex(columns=out.columns, fill_value="<chýba>")
    changed = int((before != out).to_numpy().sum())
    if changed and not dry_run:
        out.to_csv(csv_path, index=False)
    return changed


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Zjednotí formát matches.csv")
    parser.add_argument("dirs", nargs="*", help="Priečinky líg (default: všetky v data/)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    dirs = [Path(d) for d in args.dirs] or sorted(p for p in DATA_ROOT.iterdir()
                                                  if p.is_dir() and not p.name.startswith("_"))
    for d in dirs:
        csv_path = d / "matches.csv"
        if csv_path.exists():
            n = normalize_file(csv_path, args.dry_run)
            logger.info("%-28s zmenených buniek: %d%s", d.name, n, " (dry run)" if args.dry_run else "")


if __name__ == "__main__":
    main()
