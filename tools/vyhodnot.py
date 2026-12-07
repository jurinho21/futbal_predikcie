"""Stiahne výsledky a vyhodnotí tipy len v ligách, kde čaká tip na už odohraný zápas.
V stránke prepočíta iba tieto ligy a prehľad tipov. Nové tipy ani záverečné kurzy nezapisuje.

    python -m tools.vyhodnot          # aktualizácia + vyhodnotenie + úprava stránky
    python -m tools.vyhodnot --plan   # len vypíše, ktoré ligy by aktualizoval
"""
import csv
import json
import logging
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta

from common.logs import setup_logging
from common.seasons import CURRENT_SEASON, PROJECT_ROOT, league_dir
from leagues import LEAGUES
from tools import over_zk

MATCH_LENGTH = timedelta(hours=2)


def waiting(league) -> set:
    path = league_dir(league.key, CURRENT_SEASON) / "tips.csv"
    if not path.exists():
        return set()
    limit = (datetime.now() - MATCH_LENGTH).strftime("%Y-%m-%d %H:%M")
    with open(path, encoding="utf-8", newline="") as f:
        return {(r["match_date"], r["home_team"], r["away_team"]) for r in csv.DictReader(f)
                if r["status"] == "pending" and r["match_date"] <= limit}


def merge_payload(old: dict, new: dict, keys: set) -> dict:
    """Do dát starej stránky vloží nové údaje len pre ligy `keys` a nový prehľad tipov."""
    def ours(name: str) -> bool:
        return name.split(":", 1)[0] in keys

    def swap(before: dict, after: dict) -> dict:
        return {**{k: v for k, v in before.items() if not ours(k)}, **{k: v for k, v in after.items() if ours(k)}}

    fresh = {lg["key"]: lg for lg in new["leagues"]}
    leagues = [fresh.pop(lg["key"], lg) for lg in old["leagues"]] + list(fresh.values())
    book = dict(new["book"])
    for part in ("odds", "alt", "src"):
        book[part] = swap(old["book"][part], new["book"][part])
    before = {b["name"]: b for b in old["book"]["books"]}
    book["books"] = [{**b, "odds": swap(before.get(b["name"], {}).get("odds", {}), b["odds"])}
                     for b in new["book"]["books"]]
    book["matches"] = len({k.split("|", 1)[0] for k in book["alt"]})
    return {**new, "leagues": leagues, "book": book}


def rebuild_page(leagues: list) -> bool:
    """Prepočíta v stránke len dané ligy. False = stará stránka sa nedá použiť."""
    from web import build

    page = build.DEFAULT_OUT
    if not page.exists():
        return False
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>',
                      page.read_text(encoding="utf-8"), re.S)
    if not found:
        return False
    try:
        old = json.loads(found.group(1))
    except ValueError:
        return False
    if old.get("season") != CURRENT_SEASON or "book" not in old:
        return False
    new = build.build_payload(CURRENT_SEASON, old["days"], leagues)
    html = build.render(merge_payload(old, new, {lg.key for lg in leagues}))
    backup = PROJECT_ROOT / "_zalohy"
    backup.mkdir(exist_ok=True)
    shutil.copy2(page, backup / "index_pred_vyhodnotenim.html")
    temp = page.with_suffix(".tmp")
    temp.write_text(html, encoding="utf-8")
    temp.replace(page)
    print(f"Stránka obnovená: {page}")
    return True


def main() -> int:
    setup_logging()
    # informácie o doplnených nulách v dátach pri vyhodnotení netreba
    logging.getLogger("model.core").setLevel(logging.WARNING)
    todo = [(lg, waiting(lg)) for lg in LEAGUES]
    todo = [(lg, matches) for lg, matches in todo if matches]
    if not todo:
        print("Žiadne tipy na odohrané zápasy nečakajú.")
        over_zk.report()
        return 0
    for lg, matches in todo:
        print(f"{lg.name}: čakajúce zápasy {len(matches)}")
        for when, home, away in sorted(matches):
            print(f"  {when}  {home} - {away}")
    if "--plan" in sys.argv:
        return 0
    from model.tips import settle_tips, void_stale

    for lg, _ in todo:
        result = lg.update(CURRENT_SEASON)
        print(f"{lg.name}: {result.message}")
        for error in result.errors:
            print("  CHYBA:", error)
        data_dir = league_dir(lg.key, CURRENT_SEASON)
        settled, errors = settle_tips(data_dir)
        voided = void_stale(data_dir)
        print(f"{lg.name}: vyhodnotených tipov {settled}, vrátených {voided}, chýb {errors}")
    over_zk.report()
    if rebuild_page([lg for lg, _ in todo]):
        return 0
    print("Stará stránka sa nedá použiť, zostavujem celú.")
    return subprocess.run([sys.executable, "-m", "web.build"]).returncode


if __name__ == "__main__":
    sys.exit(main())
