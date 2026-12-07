"""Overenie tipov na žlté karty zo zápasov s červenou kartou (pravidlá: PRAVIDLA_KARIET.md).

    python -m tools.over_zk                                    # čo čaká na overenie
    python -m tools.over_zk TIP_ID DOMACI HOSTIA --zdroj URL   # počty žltých PODĽA KANCELÁRIE tipu

Prepíše stav, skutočnú hodnotu a zisk tipu a pripíše záznam do data/overenie_zk.csv.
Stránku treba potom zostaviť znova.
"""
import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

from common.seasons import DATA_ROOT

LOG_FIELDS = ["checked_at", "tip_id", "match_date", "home_team", "away_team", "book", "bet_type", "line",
              "direction", "stats_actual", "stats_status", "home_cards", "away_cards", "book_status", "source"]


def _read(path: Path):
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader), list(reader.fieldnames or [])


def _files(root: Path):
    return sorted(p for p in Path(root).glob("*/tips.csv") if not p.parent.name.startswith("_"))


def pending(root: Path = DATA_ROOT) -> list:
    return [row for path in _files(root) for row in _read(path)[0] if row.get("card_check") == "overit"]


def report(root: Path = DATA_ROOT) -> None:
    rows = pending(root)
    if not rows:
        return
    print(f"\nTREBA OVERIŤ ŽK ({len(rows)}):")
    for r in rows:
        line = r["direction"] if r["bet_type"] == "1x2" else f"{r['direction']}{r['line']}"
        print(f"  {r['tip_id']}  {r['match_date']}  {r['home_team']} - {r['away_team']}  "
              f"{r['bet_type']} {line}  {r.get('book', '')}  predbežne {r['status']} ({r['actual_value']})")


def outcome(bet_type: str, line: str, direction: str, home: int, away: int) -> tuple:
    if bet_type == "1x2":
        won = {"1": home > away, "X": home == away, "2": away > home}[direction]
        return won, f"{home}:{away}"
    actual = {"total": home + away, "home": home, "away": away}[bet_type]
    won = actual > float(line) if direction == "O" else actual < float(line)
    return won, str(actual)


def confirm(tip_id: str, home: int, away: int, source: str, root: Path = DATA_ROOT) -> dict:
    for path in _files(root):
        rows, fields = _read(path)
        row = next((r for r in rows if r["tip_id"] == tip_id), None)
        if row is None:
            continue
        if row.get("card_check") not in ("overit", "overene"):
            raise ValueError(f"Tip {tip_id} nie je označený na overenie.")
        won, actual = outcome(row["bet_type"], row["line"], row["direction"], home, away)
        before = (row["actual_value"], row["status"])
        odds, stake = float(row["bm_odds"]), float(row["stake"])
        row.update(status="won" if won else "lost", actual_value=actual, card_check="overene",
                   profit=str(round((odds - 1) * stake if won else -stake, 2)))
        newline = "\r\n" if b"\r\n" in path.read_bytes() else "\n"
        temp = path.with_suffix(".tmp")
        with open(temp, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, lineterminator=newline)
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(path)
        log = Path(root) / "overenie_zk.csv"
        new = not log.exists()
        with open(log, "a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=LOG_FIELDS)
            if new:
                writer.writeheader()
            writer.writerow({**{k: row.get(k, "") for k in LOG_FIELDS},
                             "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                             "stats_actual": before[0], "stats_status": before[1], "home_cards": home,
                             "away_cards": away, "book_status": row["status"], "source": source})
        return row
    raise ValueError(f"Tip {tip_id} sa nenašiel.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Overenie tipov na žlté karty")
    parser.add_argument("tip_id", nargs="?")
    parser.add_argument("domaci", nargs="?", type=int)
    parser.add_argument("hostia", nargs="?", type=int)
    parser.add_argument("--zdroj", default="")
    args = parser.parse_args()
    if not args.tip_id:
        report()
        if not pending():
            print("Na overenie nič nečaká.")
        return 0
    if args.domaci is None or args.hostia is None or not args.zdroj:
        parser.error("treba počet kariet domácich, hostí a --zdroj")
    row = confirm(args.tip_id, args.domaci, args.hostia, args.zdroj)
    print(f"{row['home_team']} - {row['away_team']}: {row['status']} ({row['actual_value']}), zisk {row['profit']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
