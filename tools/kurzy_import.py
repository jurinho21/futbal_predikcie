"""Prevod riadkov z prehliadača (fortuna_zapas.js, tipsport_zapasy.js) do data/kurzy_*.json.

Použitie (v koreni projektu):  python tools/kurzy_import.py vstup.txt [--write] [--note "text"]
Bez --write nič nezapíše, len vypíše kontrolu.
Nové čítania sa dopĺňajú k doterajšiemu súboru; každý zápas má vlastný čas "fetched".
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

BOOKS = {"T": ("Tipsport", "kurzy_tipsport.json", "https://www.tipsport.sk"),
         "F": ("Fortuna", "kurzy_fortuna.json", "https://www.ifortuna.sk"),
         "N": ("Niké", "kurzy_nike.json", "https://www.nike.sk")}
MARKETS = {"f": "fouls", "s": "shots_on_target", "c": "corners", "y": "yellow_cards",
           "r": "shots", "o": "offsides"}
CORE_MARKETS = ("fouls", "shots_on_target", "corners", "yellow_cards")   # bez nich je zápas v pláne neúplný
KINDS = {"t": "total", "h": "home", "a": "away", "x": "x12"}
OU_MARGIN = (1.02, 1.13)      # súčet 1/kurz mimo rozsahu = pravdepodobne zle prečítané
X12_MARGIN = (1.02, 1.16)
DAYS_AHEAD = 14
KEEP = timedelta(days=4)      # staršie čítania sa zo súboru vyhadzujú (rovnako ako ODDS_MAX_AGE)
STAMP = "%Y-%m-%d %H:%M"
LOG_FILE = "kurzy_vypisanie.csv"   # každé čítanie: kedy a koľko hodín pred výkopom sa trhy objavili
LOG_FIELDS = ["book", "league", "match", "kickoff", "read", "hours_before", "markets"]

# názov v kancelárii → názov v dátach projektu (doplnky patria do data/aliasy_timov.json)
ALIASES = {
    "Manchester United": "Man United", "Manchester City": "Man City", "Nottingham": "Nott'm Forest",
    "Coventry City": "Coventry", "Bayern München": "Bayern Munich", "Bayern": "Bayern Munich",
    "1. FC Köln": "FC Koln", "Mönchengladbach": "M'gladbach", "M.Gladbach": "M'gladbach",
    "Frankfurt": "Ein Frankfurt", "Bremen": "Werder Bremen", "Schalke": "Schalke 04",
    "Hamburger SV": "Hamburg", "Un. Berlin": "Union Berlin", "VfB Stuttgart": "Stuttgart",
    "Alavés": "Alaves", "Espanyol": "Espanol", "Racing Santander": "Santander",
    "Deportivo A Coruna": "La Coruna", "Rayo Vallecano": "Vallecano", "Real Sociedad": "Sociedad",
    "FC Barcelona": "Barcelona", "Celta Vigo": "Celta", "Bilbao": "Ath Bilbao",
    "Atlético Madrid": "Ath Madrid", "Real Betis": "Betis", "FC Sevilla": "Sevilla", "Málaga": "Malaga",
    "AS Roma": "Roma", "Inter Milano": "Inter", "FC Genoa": "Genoa", "FC Torino": "Torino",
    "Lazio Roma": "Lazio", "Atalanta Bergamo": "Atalanta", "Juventus Torino": "Juventus", "AC Milan": "Milan",
    "Lens": "RC Lens", "Le Havre": "Havre AC", "Lille": "LOSC", "Auxerre": "AJ Auxerre", "Monaco": "AS Monaco",
    "Angers": "Angers SCO", "Le Mans": "LE Mans FC", "Toulouse": "Toulouse FC", "Paris SG": "PSG",
    "Ajax Amsterdam": "Ajax", "Utrecht": "FC Utrecht", "Alkmaar": "AZ", "PSV Eindhoven": "PSV",
    "Den Haag": "ADO Den Haag", "Excelsior": "Excelsior Rotterdam", "Twente": "FC Twente",
    "Heerenveen": "sc Heerenveen", "Cambuur": "SC Cambuur", "Sittard": "Fortuna Sittard",
    "Nijmegen": "N.E.C. Nijmegen", "Groningen": "FC Groningen", "Willem II Tilburg": "Willem II",
    "Bohemians 1905": "Bohemians Praha 1905", "Zlín": "FC Zlín", "Pardubice": "FK Pardubice",
    "Slavia Praha": "SK Slavia Praha", "Slovan Liberec": "FC Slovan Liberec",
    "Zbrojovka Brno": "FC Zbrojovka Brno", "Baník Ostrava": "FC Baník Ostrava",
    "Hradec Králové": "FC Hradec Králové", "Viktoria Plzeň": "FC Viktoria Plzeň", "Teplice": "FK Teplice",
    "Sigma Olomouc": "SK Sigma Olomouc", "Artis Brno": "SK Artis Brno", "Slovácko": "1.FC Slovácko",
    "Jablonec": "FK Jablonec", "Sparta Praha": "AC Sparta Praha", "Mladá Boleslav": "FK Mladá Boleslav",
    # Eliteserien
    "Sarpsborg 08": "Sarpsborg FK", "Brann Bergen": "SK Brann", "Brann": "SK Brann", "Start": "IK Start",
    "Viking Stavanger": "Viking FK", "Viking": "Viking FK", "HamKam": "Hamarkameratene", "Molde FK": "Molde",
    "B.Glimt": "Bodo/Glimt", "Kristiansund": "Kristiansund BK",
    # Süper Lig
    "Corum FK": "Corum", "Amed SK": "Amedspor", "Basaksehir": "Buyuksehyr", "Istanbul Basaksehir": "Buyuksehyr",
    "Gaziantep BB": "Gaziantep", "Gaziantep FK": "Gaziantep", "BB Erzurumspor": "Erzurumspor",
    "Caykur Rizespor": "Rizespor", "Göztepe": "Goztep", "Goztepe": "Goztep",
}


def norm(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", text.lower())


def checksum(text: str) -> str:
    """FNV-1a nad UTF-16 jednotkami — rovnako ako v skriptoch v prehliadači."""
    data = text.encode("utf-16-le")
    value = 2166136261
    for i in range(0, len(data), 2):
        value = ((value ^ (data[i] | data[i + 1] << 8)) * 16777619) & 0xFFFFFFFF
    return format(value, "x")


def parse_line(line: str) -> dict:
    body, _, given = line.rpartition("|")
    if checksum(body) != given.strip():
        raise ValueError("kontrolný súčet nesedí (riadok sa pri prepise zmenil)")
    book, match_id, home, away, start, read, blocks = body.split("|")
    return {"book": book, "id": match_id, "home": home, "away": away, "start": start, "read": read,
            "blocks": [b for b in blocks.split(";") if b]}


def parse_markets(blocks: list[str], label: str, problems: list[str]) -> dict:
    """Bloky "ft=21.5:3.00/1.32,…" → štruktúra projektu; podozrivé kurzy vyradí."""
    out: dict = {}
    for block in blocks:
        key, _, value = block.partition("=")
        market, kind = MARKETS[key[0]], KINDS[key[1]]
        where = f"{label} {market} {kind}"
        if kind == "x12":
            prices = [float(v) for v in value.split("/")]
            margin = sum(1 / p for p in prices)
            if len(prices) != 3 or not X12_MARGIN[0] < margin < X12_MARGIN[1]:
                problems.append(f"{where}: marža {margin:.3f} mimo rozsahu, vyradené")
                continue
            out.setdefault(market, {})[kind] = dict(zip(("1", "X", "2"), prices))
            continue
        lines = {}
        for item in value.split(","):
            line, _, pair = item.partition(":")
            over, under = (float(v) for v in pair.split("/"))
            margin = 1 / over + 1 / under
            if not OU_MARGIN[0] < margin < OU_MARGIN[1]:
                problems.append(f"{where} {line}: marža {margin:.3f} mimo rozsahu, vyradené")
                continue
            lines[line] = [over, under]
        overs = [lines[k][0] for k in sorted(lines, key=float)]
        if overs != sorted(overs):
            problems.append(f"{where}: kurzy na 'viac' nerastú s líniou, celá tabuľka vyradená")
            continue
        if lines:
            out.setdefault(market, {})[kind] = lines
    return out


def load_fixtures(project: Path) -> list[dict]:
    sys.path.insert(0, str(project))
    from common.schema import parse_match_date
    from common.seasons import CURRENT_SEASON
    from leagues import LEAGUES
    from ui.upcoming import load_upcoming

    out = []
    for lg in (LEAGUES.values() if isinstance(LEAGUES, dict) else LEAGUES):
        for m in load_upcoming(lg.data_dir(CURRENT_SEASON), lg.layout, days_ahead=DAYS_AHEAD):
            out.append({"league": lg.key, "home": m["home"], "away": m["away"],
                        "date": parse_match_date(m["date"]).date()})
    return out


def find_fixture(rec: dict, fixtures: list[dict], aliases: dict) -> tuple[dict | None, list[dict]]:
    """(zápas, návrhy). Automaticky sa páruje len presná zhoda oboch tímov (priamo alebo cez alias)."""
    day = datetime.strptime(rec["start"], STAMP).date()
    near = [f for f in fixtures if abs((f["date"] - day).days) <= 1]
    names = {side: {norm(rec[side]), norm(aliases.get(rec[side], rec[side]))} for side in ("home", "away")}
    exact = [f for f in near if all(norm(f[s]) in names[s] for s in ("home", "away"))]
    if len(exact) == 1:
        return exact[0], []
    return None, [f for f in near if any(norm(f[s]) in names[s] for s in ("home", "away"))]


def convert(text: str, fixtures: list[dict], aliases: dict, log: list | None = None) -> tuple[dict, list[str], bool]:
    """Vráti ({kód kancelárie: {"fetched", "matches", "reads"}}, hlásenia, je_vstup_v_poriadku)."""
    books: dict = {}
    notes: list[str] = []
    ok = True
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("STOP"):
            notes.append(line)
            ok = False
            continue
        if line.startswith("#"):
            notes.append(line)
            continue
        try:
            rec = parse_line(line)
        except ValueError as exc:
            notes.append(f"CHYBA riadok {number}: {exc}: {line[:60]}…")
            ok = False
            continue
        label = f"{BOOKS[rec['book']][0]} {rec['home']} - {rec['away']}"
        if not rec["start"]:
            notes.append(f"{label}: chýba čas výkopu, preskočené")
            continue
        if rec["start"] <= rec["read"]:
            notes.append(f"{label}: zápas sa už začal, preskočené (live kurzy sa neberú)")
            continue
        fixture, hints = find_fixture(rec, fixtures, aliases)
        if fixture is None:
            hint = "; ".join(f"{f['league']}: {f['home']} - {f['away']}" for f in hints) or "žiadny podobný"
            notes.append(f"NESPÁROVANÉ {label} ({rec['start']}); kandidáti v dátach: {hint}")
            continue
        blocks = rec["blocks"]
        if rec["book"] == "N" and any(b.startswith("y") for b in blocks):
            # Herný plán Niké, čl. 14: "počet kariet" váži aj červené (priama = 2, po druhej žltej = 3)
            notes.append(f"{label}: karty vynechané (Niké neráta len žlté karty)")
            blocks = [b for b in blocks if not b.startswith("y")]
        markets = parse_markets(blocks, label, notes)
        if log is not None:
            hours = (datetime.strptime(rec["start"], STAMP) - datetime.strptime(rec["read"], STAMP)).total_seconds() / 3600
            log.append({"book": BOOKS[rec["book"]][0], "league": fixture["league"],
                        "match": f"{fixture['home']} - {fixture['away']}", "kickoff": rec["start"],
                        "read": rec["read"], "hours_before": f"{hours:.1f}", "markets": ",".join(sorted(markets))})
        if not markets:
            notes.append(f"{label}: žiadne štatistické trhy (ešte nevypísané), preskočené")
            continue
        book = books.setdefault(rec["book"], {"matches": {}, "reads": []})
        entry = {}
        if rec["book"] == "T":
            entry = {"tipsport": f"{rec['home']} - {rec['away']}", "tipsportId": rec["id"]}
        book["matches"][f"{fixture['league']}:{fixture['home']}_{fixture['away']}"] = {
            **entry, "fetched": rec["read"], "markets": markets}
        book["reads"].append(rec["read"])
    for book in books.values():
        book["fetched"] = max(book["reads"])     # najnovšie čítanie; vek zápasu je v jeho "fetched"
    return books, notes, ok


def merge_matches(old: dict, new: dict, now: datetime) -> dict:
    """Doterajší súbor doplnený o nové čítania. Zápas bez vlastného času preberá čas súboru.

    Nové čítanie nahradí celý zápas (trhy z rôznych časov sa nemiešajú), staršie nenahradí novšie.
    """
    out = {}
    for key, entry in old.get("matches", {}).items():
        out[key] = {**entry, "fetched": entry.get("fetched") or old.get("fetched", "")}
    for key, entry in new.items():
        if key not in out or entry["fetched"] >= out[key]["fetched"]:
            out[key] = entry
    limit = (now - KEEP).strftime(STAMP)
    return {key: entry for key, entry in out.items() if entry["fetched"] >= limit}


def write_book(project: Path, code: str, data: dict, note: str | None = None,
               now: datetime | None = None) -> list[str]:
    name, filename, url = BOOKS[code]
    path = project / "data" / filename
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    messages = []
    if path.exists():
        backup = project / "_zalohy" / "kurzy_historia" / f"{path.stem}_{datetime.now():%Y-%m-%d_%H%M%S}.json"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup)
        messages.append(f"záloha: {backup.relative_to(project)}")
    matches = merge_matches(old, data["matches"], now or datetime.now())
    fetched = max((m["fetched"] for m in matches.values()), default=data["fetched"])
    new = {"book": name, "url": url, "fetched": fetched, "note": old.get("note", "") if note is None else note,
           "matches": matches}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    messages.append(f"zapísané: data/{filename} ({len(data['matches'])} prečítaných, spolu {len(matches)} zápasov, "
                    f"najnovšie čítanie {fetched})")
    return messages


def write_log(project: Path, rows: list[dict]) -> str:
    """Doplní data/kurzy_vypisanie.csv; rovnaké čítanie (kancelária, zápas, čas) sa nezapíše dvakrát."""
    import csv
    path = project / "data" / LOG_FILE
    have = set()
    if path.exists():
        with open(path, encoding="utf-8", newline="") as f:
            have = {(r["book"], r["match"], r["read"]) for r in csv.DictReader(f)}
    new = [r for r in rows if (r["book"], r["match"], r["read"]) not in have]
    if new:
        fresh = not path.exists()
        with open(path, "a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=LOG_FIELDS)
            if fresh:
                writer.writeheader()
            writer.writerows(new)
    return f"zápis vypísania: data/{LOG_FILE} (+{len(new)} čítaní)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", type=Path)
    ap.add_argument("--project", type=Path, default=Path("."))
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--note", help="nová poznámka v súbore; bez prepínača ostane doterajšia")
    args = ap.parse_args(argv)
    project = args.project.resolve()

    aliases = dict(ALIASES)
    extra = project / "data" / "aliasy_timov.json"
    if extra.exists():
        aliases.update(json.loads(extra.read_text(encoding="utf-8")))

    log: list = []
    books, notes, ok = convert(args.input.read_text(encoding="utf-8"), load_fixtures(project), aliases, log)
    for note in notes:
        print(note)
    for code, data in books.items():
        name, filename, _ = BOOKS[code]
        path = project / "data" / filename
        old = json.loads(path.read_text(encoding="utf-8")).get("matches", {}) if path.exists() else {}
        kept = len(set(old) - set(data["matches"]))
        count = sum(len(kinds) for m in data["matches"].values() for kinds in m["markets"].values())
        print(f"\n{name}: {len(data['matches'])} zápasov, {count} tabuliek kurzov, fetched {data['fetched']}")
        for key in data["matches"]:
            print(f"  {key}: {', '.join(data['matches'][key]['markets'])}")
        if kept:
            print(f"  z doterajšieho súboru ostáva {kept} zápasov (okrem starších ako {KEEP.days} dni)")
    if args.write and ok and log:       # aj prázdne čítania: ukazujú, že trhy ešte neboli vypísané
        print(write_log(project, log))
    if not books:
        print("Nič na zapísanie.")
        return 1
    if not ok:
        print("\nVstup má chyby alebo STOP — nezapisuje sa.")
        return 2
    if args.write:
        for code, data in books.items():
            print("\n".join(write_book(project, code, data, args.note)))
    else:
        print("\nSkúšobný beh — nič sa nezapísalo (použi --write).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
