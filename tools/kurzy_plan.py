"""Čo a v akom poradí čítať, aby sa dopĺňali len chýbajúce kurzy.

Použitie (v koreni projektu):
  python tools/kurzy_plan.py T --zoznam zoznam.txt      (riadky z tipsport_zoznam.js)
  python tools/kurzy_plan.py F                          (zápasy z rozpisu projektu)
Prepínače:
  --precitane vstup.txt  vynechá už prečítané a ligy, kde dva zápasy po sebe nemali žiadne trhy
  --obnov                zaradí aj dnešné už prečítané zápasy bez tipu
  --dni 3                koľko dní dopredu
  --odkazy odkazy.txt    (len F) cesty zápasov zo stránok súťaží, jedna na riadok; plán k nim vypíše DÁVKA
                         pre fortuna_api.js (najviac 6 ciest), zápasy bez odkazu vypíše zvlášť

Zápas je neúplný, kým nemá všetky štyri trhy (fauly, strely na bránu, rohy, žlté karty). Neúplný sa číta
znova najskôr po 2 hodinách, aj keď už naň je tip (chýbajúce trhy ešte môžu priniesť tipy).
Zápas s tipom od danej kancelárie (data/*/tips.csv) sa najviac 12 hodín pred výkopom číta ako
záverečný, a to automaticky. Zápas s tipom a všetkými trhmi sa skôr nečíta.

Poradie: záverečné prvé; potom dnes a zajtra pred neskoršími, v rámci toho chýbajúce, neúplné,
úplné; potom podľa výkopu.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kurzy_import as ki  # noqa: E402

EMPTY_LIMIT = 2                    # toľko zápasov po sebe bez trhov ukončí ligu
RECHECK = timedelta(hours=2)       # neúplný zápas sa nečíta znova skôr
STATUS = ("chýba", "neúplný", "úplný")
CLOSING = "záverečný"
CLOSING_WINDOW = timedelta(hours=12)   # rovnaké ako config.CLOSING_MAX_HOURS
DATE_SHIFT = 3                         # o koľko dní sa môže líšiť termín pri tipe


def _tip_time(text: str) -> datetime | None:
    for pattern in ("%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            when = datetime.strptime(text.strip(), pattern)
        except ValueError:
            continue
        if "%H" not in pattern or (when.hour, when.minute) == (23, 59):   # čas neznámy: poludnie
            when = when.replace(hour=12, minute=0)
        return when
    return None


def load_tipped(project: Path, book: str) -> dict:
    """Kľúč zápasu → výkopy, na ktoré už sú tipy od kancelárie `book`."""
    out: dict = {}
    for path in sorted(project.glob("data/*/tips.csv")):
        league = re.sub(r"_\d{4}$", "", path.parent.name)
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                when = _tip_time(row.get("match_date") or "")
                if when and row.get("book") == book:
                    out.setdefault(f"{league}:{row['home_team']}_{row['away_team']}", set()).add(when)
    return out


def load_seen(project: Path, book: str) -> dict:
    """Kľúč zápasu → (termín, trhy, ktoré sa pri ňom od kancelárie `book` už posudzovali)."""
    try:
        state = json.loads((project / "data" / "auto_tipy.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for name, entry in state.get("seen", {}).items():
        source, key = name.split("|", 1)
        if source == book:
            out[key] = (_tip_time((entry.get("date") or "")) or _iso_date(entry.get("date")), set(entry["markets"]))
    return out


def load_waiting(project: Path, book: str) -> dict:
    """Kľúč zápasu → trhy, ktoré čakajú na rozhodcu; po jeho doplnení ich treba prečítať znova."""
    try:
        state = json.loads((project / "data" / "auto_tipy.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {name.split("|", 1)[1]: set(entry["waiting"]) for name, entry in state.get("seen", {}).items()
            if name.split("|", 1)[0] == book and entry.get("waiting")}


def _iso_date(text) -> datetime | None:
    found = re.search(r"(\d\d)\.(\d\d)\.(\d{4})", text or "")
    return datetime(int(found[3]), int(found[2]), int(found[1]), 12) if found else None


# súťaž z adresy zápasu na Fortune → kľúč ligy v projekte
FORTUNA_LEAGUES = {"anglicko/1-anglicko-1": "premier_league", "germany-1/1-nemecko-2": "bundesliga",
                   "spanielsko-6/1-spanielsko-2": "la_liga", "taliansko-5/1-taliansko-2": "serie_a",
                   "francuzsko-6/1-francuzsko-1": "ligue1", "holandsko/1-holandsko": "eredivisie",
                   "portugal/1-portugalsko-1": "primeira_liga", "cesko-3/1-cesko-1": "chanceliga",
                   "slovensko-6/1-slovensko-2": "nikeliga",
                   "turecko-3/1-turecko-1": "super_lig", "norsko-5/1-norsko-1": "eliteserien"}


def _name_tokens(name: str, aliases: dict) -> set:
    """Slová z názvu tímu v projekte aj zo všetkých jeho názvov v kanceláriách (aliasy)."""
    names = {name} | {k for k, v in aliases.items() if v == name}
    return {t for n in names for t in re.split(r"[^a-z0-9]+", ki.unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode().lower()) if len(t) >= 2}


def _side_ok(tokens: list, team: set) -> bool:
    """Aspoň jedno slovo z adresy patrí k tímu a aspoň polovica slov (zvyšok býva mesto alebo prívlastok)."""
    hit = sum(any(w.startswith(t) or (len(w) >= 2 and t.startswith(w)) for w in team) for t in tokens)
    return hit >= 1 and hit * 2 >= len(tokens)


def slug_for(item: dict, paths: list[str], aliases: dict) -> str | None:
    """Cesta zápasu na Fortune k zápasu z plánu: súťaž z adresy musí sedieť s ligou zápasu a slová v adrese sa
    musia dať rozdeliť na domáceho a hosťa tak, aby každé slovo patrilo k názvu daného tímu (aj v skratke).
    Páruje sa len jednoznačná zhoda."""
    home, away = item["name"].split(" - ", 1)
    th, ta = _name_tokens(home, aliases), _name_tokens(away, aliases)
    found = []
    for path in paths:
        parts = path.strip("/").split("/")
        league = FORTUNA_LEAGUES.get("/".join(parts[:2]))
        if league and item.get("league") and league != item["league"]:
            continue
        words = parts[-1].split("-")
        if any(_side_ok(words[:k], th) and _side_ok(words[k:], ta) for k in range(1, len(words))):
            found.append(path)
    return found[0] if len(found) == 1 else None


def key_of(fixture: dict) -> str:
    return f"{fixture['league']}:{fixture['home']}_{fixture['away']}"


def closed_leagues(text: str, fixtures: list[dict], aliases: dict, stored: dict) -> tuple[set, set]:
    """(kľúče už prečítaných zápasov, ligy ukončené pravidlom o prázdnych zápasoch)."""
    done, closed, streak = set(), set(), {}
    for line in text.splitlines():
        if not line.startswith(("T|", "F|")):
            continue
        try:
            rec = ki.parse_line(line.strip())
        except ValueError:
            continue                       # zle prepísaný riadok: zápas ostáva na prečítanie
        fixture, _ = ki.find_fixture(rec, fixtures, aliases)
        if fixture is None:
            continue
        key, league = key_of(fixture), fixture["league"]
        done.add(key)
        if rec["blocks"]:
            streak[league] = 0
        elif key not in stored:
            streak[league] = streak.get(league, 0) + 1
            if streak[league] >= EMPTY_LIMIT:
                closed.add(league)
    return done, closed


def plan(items: list[dict], stored: dict, now: datetime, days: int = 3, refresh: bool = False,
         done: set = frozenset(), closed: set = frozenset(), tipped: dict | None = None,
         seen: dict | None = None, waiting: dict | None = None) -> list[dict]:
    """items: {key, league, start (datetime), timed (bool), …} → zoradené zápasy na čítanie."""
    out = []
    for item in items:
        day = (item["start"].date() - now.date()).days
        if not 0 <= day <= days or (item["timed"] and item["start"] <= now) or item["key"] in done:
            continue
        entry = stored.get(item["key"])
        found = set((entry or {}).get("markets", {}))
        when, judged = (seen or {}).get(item["key"], (None, set()))
        if when is None or abs((when.date() - item["start"].date()).days) <= DATE_SHIFT:
            found |= judged
        found -= (waiting or {}).get(item["key"], set())
        missing = sorted(set(ki.CORE_MARKETS) - found)
        read = datetime.strptime(entry["fetched"], ki.STAMP) if entry else None
        recent = read is not None and now - read < RECHECK
        kickoff = next((k for k in sorted((tipped or {}).get(item["key"], ()))
                        if abs((k.date() - item["start"].date()).days) <= DATE_SHIFT), None)
        if kickoff is not None:                    # už má tip
            if kickoff <= now:
                continue
            if kickoff - now <= CLOSING_WINDOW:    # záverečný kurz (a tipy na trhy, ktoré pribudli)
                if recent and read >= kickoff - CLOSING_WINDOW:
                    continue
                out.append({**item, "start": kickoff, "timed": True, "status": CLOSING, "missing": [],
                            "order": (-1, 0, kickoff)})
                continue
            if not missing or recent:
                continue
            status = 1
        elif entry is None and not found:
            missing, status = [], 0
            if item["league"] in closed:
                continue
        else:
            status = 1 if missing and not recent else 2
            if status == 2:
                if not (refresh and day == 0):
                    continue
                missing = []
        out.append({**item, "status": STATUS[status], "missing": missing,
                    "order": (0 if day <= 1 else 1, status, item["start"])})
    return sorted(out, key=lambda i: i["order"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("book", choices=["T", "F"])
    ap.add_argument("--zoznam", type=Path)
    ap.add_argument("--precitane", type=Path)
    ap.add_argument("--obnov", action="store_true")
    ap.add_argument("--dni", type=int, default=3)
    ap.add_argument("--odkazy", type=Path)
    ap.add_argument("--project", type=Path, default=Path("."))
    args = ap.parse_args(argv)
    if args.book == "T" and not args.zoznam:
        ap.error("pre Tipsport treba --zoznam")
    project = args.project.resolve()
    now = datetime.now()

    aliases = dict(ki.ALIASES)
    extra = project / "data" / "aliasy_timov.json"
    if extra.exists():
        aliases.update(json.loads(extra.read_text(encoding="utf-8")))
    fixtures = ki.load_fixtures(project)
    path = project / "data" / ki.BOOKS[args.book][1]
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    stored = ki.merge_matches(old, {}, now)

    items = []
    if args.book == "T":
        for line in args.zoznam.read_text(encoding="utf-8").splitlines():
            found = re.match(r"^(\d+) (\d+) (\d{4}-\d\d-\d\dT\d\d:\d\d) (.+?) - (.+)$", line.strip())
            if not found or re.search(r"\d{4}/\d{4}", line):
                continue
            _, match_id, start, home, away = found.groups()
            start_at = datetime.strptime(start, "%Y-%m-%dT%H:%M")
            rec = {"home": home, "away": away, "start": start_at.strftime(ki.STAMP)}
            fixture, _hints = ki.find_fixture(rec, fixtures, aliases)
            if fixture is None:
                print(f"NESPÁROVANÉ {home} - {away} ({rec['start']})")
                continue
            items.append({"key": key_of(fixture), "league": fixture["league"], "start": start_at, "timed": True,
                          "id": match_id, "name": f"{home} - {away}"})
    else:
        for f in fixtures:
            items.append({"key": key_of(f), "league": f["league"], "timed": False,
                          "start": datetime.combine(f["date"], datetime.min.time()),
                          "name": f"{f['home']} - {f['away']}"})

    done, closed = set(), set()
    if args.precitane and args.precitane.exists():
        done, closed = closed_leagues(args.precitane.read_text(encoding="utf-8"), fixtures, aliases, stored)
    tipped = load_tipped(project, ki.BOOKS[args.book][0])
    seen = load_seen(project, ki.BOOKS[args.book][0])
    todo = plan(items, stored, now, args.dni, args.obnov, done, closed, tipped, seen,
                load_waiting(project, ki.BOOKS[args.book][0]))

    for item in todo:
        when = item["start"].strftime("%d.%m. %H:%M" if item["timed"] else "%d.%m.")
        note = f" (chýba: {', '.join(item['missing'])})" if item["missing"] else ""
        print(f"{when} {item['league']} {item.get('id', '')} {item['name']} — {item['status']}{note}")
    if closed:
        print(f"# ukončené ligy (dva zápasy po sebe bez trhov): {', '.join(sorted(closed))}")
    print(f"# na čítanie: {len(todo)} zápasov")
    if args.book == "F" and args.odkazy:
        paths = [p.strip() for p in args.odkazy.read_text(encoding="utf-8").splitlines() if p.strip()]
        linked = [(slug_for(t, paths, aliases), t) for t in todo]
        slugs = [s for s, _ in linked if s]
        for i in range(0, len(slugs), 6):
            print("DÁVKA " + json.dumps(slugs[i:i + 6], separators=(",", ":")))
        for _, t in (x for x in linked if not x[0]):
            print(f"# bez odkazu (načítaj stránku zápasu alebo doplň alias): {t['name']}")
    if args.book == "T":
        for i in range(0, len(todo), 6):
            batch = [[t["league"], t["id"], t["status"] == STATUS[0]] for t in todo[i:i + 6]]
            print("DÁVKA " + json.dumps(batch, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
