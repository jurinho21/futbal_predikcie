"""Malá mobilná stránka: čakajúce tipy a fair kurzy z public/index.html.

    python -m tools.mobil             # BEZ ZMENY, alebo ZMENA <cesta k súboru na nahratie>
    python -m tools.mobil --nahrate   # po úspešnom nahratí si zapamätá, čo je na mobile

Nahratie do claude.ai robí naplánovaná úloha v aplikácii Claude; tento skript nič neposiela.
Stránka musí ostať malá (desiatky kB bez skriptov), aby sa dala pred nahratím celá prečítať.
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from html import escape

from common.seasons import PROJECT_ROOT

PAGE = PROJECT_ROOT / "public" / "index.html"
OUT_DIR = PROJECT_ROOT / "_build" / "mobil"
OUT = OUT_DIR / "index.html"
PREPARED = OUT_DIR / "pripraveny_hash.txt"
UPLOADED = OUT_DIR / "posledny_hash.txt"

TITLE = "Futbal — fair kurzy"
DIRECTIONS = {"O": "nad", "U": "pod"}
# fair kurzy len pre hlavné trhy, nech je stránka krátka; tipy sa zobrazia zo všetkých
MAIN_MARKETS = {"fouls": "Fauly", "shots_on_target": "SoT", "corners": "Rohy", "yellow_cards": "Karty"}
SIDES = {"total": "spolu", "home": "domáci", "away": "hostia", "1x2": "1X2"}

HEAD = f"""<!DOCTYPE html>
<html lang="sk">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLE}</title>
<meta name="claude:search" content="Mobilný prehľad futbalového modelu: čakajúce tipy na štatistické trhy a fair kurzy na najbližšie zápasy po ligách.">
<style>
:root{{--bg:#fff;--fg:#15171a;--mut:#667;--line:#dde;--good:#0a7a3d}}
@media(prefers-color-scheme:dark){{:root{{--bg:#121315;--fg:#e8e8ea;--mut:#99a;--line:#2c2e33;--good:#4ccf86}}}}
body{{margin:0;padding:12px;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif}}
h1{{font-size:19px;margin:0 0 2px}}h2{{font-size:16px;margin:20px 0 6px}}
.m{{color:var(--mut);font-size:13px}}
.c{{border-top:1px solid var(--line);padding:8px 0}}
.r{{color:var(--good);font-weight:600}}
summary{{padding:9px 0;border-top:1px solid var(--line);font-weight:600}}
</style>
</head>
<body>
"""


def load_payload(html: str) -> dict:
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    if not found:
        raise ValueError("v stránke chýbajú dáta")
    return json.loads(found.group(1))


def bet_label(row: dict, markets: dict) -> str:
    market = markets.get(row["market"], row["market"])
    if row["bet_type"] == "1x2":
        return f"{market} 1X2: {row['direction']}"
    return (f"{market} {SIDES.get(row['bet_type'], row['bet_type'])} "
            f"{DIRECTIONS.get(row['direction'], row['direction'])} {row['line']}")


def tip_line(row: dict, markets: dict) -> str:
    odds, edge = float(row["bm_odds"]), float(row["edge"])
    text = (f"{bet_label(row, markets)} @ {odds:.2f} {row.get('book', '')} "
            f"(fair {odds / (1 + edge):.2f}, +{edge:.0%})")
    return escape(text)


def tips_section(payload: dict) -> list[str]:
    markets = payload["marketLabels"]
    pending = [r for r in payload["tips"]["rows"] if r["status"] == "pending"]
    out = []
    for kind, title in (("recommend", "Odporúčané tipy"), ("watch", "Value tipy")):
        rows = sorted((r for r in pending if r["recommendation"] == kind),
                      key=lambda r: (r["match_date"], r["home_team"], -float(r["edge"])))
        out.append(f"<h2>{title} ({len(rows)})</h2>")
        if not rows:
            out.append('<div class="m">Žiadne čakajúce.</div>')
        matches: dict[tuple, list[str]] = {}
        for r in rows:
            matches.setdefault((r["match_date"], r["home_team"], r["away_team"]), []).append(
                tip_line(r, markets))
        for (when, home, away), lines in matches.items():
            css = ' class="r"' if kind == "recommend" else ""
            body = "".join(f"<div{css}>{line}</div>" for line in lines)
            stamp = f"{when[8:10]}.{when[5:7]}. {when[11:16]}"
            out.append(f'<div class="c"><div class="m">{escape(stamp)}</div>'
                       f"<b>{escape(home)} – {escape(away)}</b>{body}</div>")
    return out


def results_line(payload: dict) -> str:
    parts = []
    for kind, name in (("recommend", "odporúčané"), ("watch", "value")):
        s = payload["tips"]["total"].get(kind) or {}
        if s.get("won", 0) + s.get("lost", 0):
            parts.append(f"{name} {s['won']}/{s['won'] + s['lost']}, zisk {s['profit']:+.2f}")
    return f'<div class="m">Vyhodnotené: {escape("; ".join(parts))}</div>' if parts else ""


def market_line(key: str, market: dict) -> str:
    text = f"{MAIN_MARKETS[key]} {market['lam']:.1f}"
    if market.get("lamH") is not None and market.get("lamA") is not None:
        text += f" ({market['lamH']:.1f}+{market['lamA']:.1f})"
    if market.get("total"):
        # línia najbližšie k vyrovnanej šanci
        line, over, under = min(market["total"], key=lambda row: abs(row[1] - 0.5))
        if over and under:
            text += f" · {line}: {1 / over:.2f} / {1 / under:.2f}"
    return escape(text)


def matches_section(payload: dict) -> list[str]:
    out = [f"<h2>Fair kurzy, zápasy do {payload['days']} dní</h2>",
           '<div class="m">Očakávaný počet (domáci+hostia) · línia: fair kurz nad / pod</div>']
    for league in payload["leagues"]:
        if not league["matches"]:
            continue
        out.append(f"<details><summary>{escape(league['flag'])} {escape(league['name'])} "
                   f"({len(league['matches'])})</summary>")
        for match in league["matches"]:
            referee = f" · {match['referee']}" if match["referee"] else ""
            lines = "<br>".join(market_line(k, v) for k, v in match["markets"].items() if k in MAIN_MARKETS)
            out.append(f'<div class="c"><div class="m">{escape(match["when"] + referee)}</div>'
                       f"<b>{escape(match['home'])} – {escape(match['away'])}</b>"
                       f'<div class="m">{lines}</div></div>')
        out.append("</details>")
    return out


def render(payload: dict) -> str:
    body = [f"<h1>{TITLE}</h1>",
            f'<div class="m">Zostavené {escape(payload["generated"])}</div>',
            f'<div class="m">Kurzy: {escape(payload["book"]["fetched"])}</div>',
            results_line(payload),
            *tips_section(payload),
            *matches_section(payload)]
    return HEAD + "\n".join(body) + "\n</body>\n</html>\n"


def fingerprint(page: str) -> str:
    """Odtlačok bez času zostavenia: samotné nové zostavenie nie je dôvod nahrávať."""
    return hashlib.sha256(re.sub(r"Zostavené [^<]*", "", page).encode("utf-8")).hexdigest()


def read(path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def prepare() -> int:
    try:
        page = render(load_payload(PAGE.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"CHYBA {type(exc).__name__}: {exc}")
        return 1
    current = fingerprint(page)
    if current == read(UPLOADED):
        print("BEZ ZMENY")
        return 0
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    PREPARED.write_text(current, encoding="utf-8")
    print(f"ZMENA {OUT}")
    print(f"{len(page.encode('utf-8')) // 1024} kB, {page.count(chr(10))} riadkov, {datetime.now():%H:%M}")
    return 0


def mark_uploaded() -> int:
    if not read(PREPARED):
        print("CHYBA nič nie je pripravené")
        return 1
    UPLOADED.write_text(read(PREPARED), encoding="utf-8")
    print("OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Mobilná stránka s tipmi")
    parser.add_argument("--nahrate", action="store_true")
    sys.stdout.reconfigure(errors="replace")
    return mark_uploaded() if parser.parse_args().nahrate else prepare()


if __name__ == "__main__":
    sys.exit(main())
