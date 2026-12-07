"""Stiahne dáta odohraných zápasov všetkých líg aktuálnej sezóny. Tipy ani stránku nemení.
Spúšťa ho naplánovaná úloha Windows (pondelok a utorok); záznam je v _zalohy/stiahni_data.log.

    python -m tools.stiahni_data
"""
import sys
from datetime import datetime

import pandas as pd

from common.logs import setup_logging
from common.schema import FULL_TIME, normalize_status
from common.seasons import CURRENT_SEASON, PROJECT_ROOT
from leagues import LEAGUES

LOG = PROJECT_ROOT / "_zalohy" / "stiahni_data.log"


def played(league) -> pd.DataFrame:
    path = league.data_dir(CURRENT_SEASON) / "matches.csv"
    if not path.exists():
        return pd.DataFrame(columns=["date", "referee", "status"])
    df = pd.read_csv(path, dtype=str).fillna("")
    return df[[normalize_status(v) == FULL_TIME for v in df["status"]]]


def main() -> int:
    setup_logging()
    LOG.parent.mkdir(exist_ok=True)
    lines = [f"=== {datetime.now():%Y-%m-%d %H:%M}"]
    failed = False
    for lg in LEAGUES:
        before = len(played(lg))
        result = lg.update(CURRENT_SEASON)
        after = played(lg)
        no_referee = int((after["referee"].str.strip() == "").sum())
        last = after["date"].max()[:10] if len(after) else "-"
        lines.append(f"{lg.name}: pribudlo {len(after) - before}, posledný zápas {last}, "
                     f"bez rozhodcu {no_referee}")
        lines += [f"  CHYBA: {error}" for error in result.errors]
        failed = failed or bool(result.errors)
    text = "\n".join(lines)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(text + "\n")
    sys.stdout.reconfigure(errors="replace")
    print(text)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
