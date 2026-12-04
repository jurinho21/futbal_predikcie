"""
Rozpis budúcich zápasov pre ligy z football-data.co.uk (tie obsahujú len odohrané zápasy).

Zdroje:
  - football-data.org API: termíny všetkých zápasov sezóny (čas výkopu, kolo)
  - football-data.co.uk fixtures.csv: nominácie rozhodcov na najbližšie dni (rovnaké názvy tímov ako výsledky)

Názvy tímov z API ("Manchester United FC") sa prekladajú na názvy z CSV ("Man United") podľa
odohraných zápasov sezóny: zápas, ktorý sa jednoznačne zhoduje dátumom a skóre, ukáže názvy
oboch tímov v oboch zdrojoch. Nič sa neháda podľa podobnosti mien.

Výstup: data/{liga}_{sezóna}/fixtures.csv (matches.csv sa nemení — model ho číta ako históriu).

Použitie:
    python -m scrapers.footballdata.fixtures                 # všetkých 5 líg
    python -m scrapers.footballdata.fixtures --league E0
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from common.http import SESSION, headers
from common.logs import setup_logging
from common.schema import PRE_MATCH
from common.seasons import CURRENT_SEASON, league_dir
from scrapers.footballdata.referees_fdorg import fetch_matches
from scrapers.footballdata.scraper import LEAGUES, _make_match_id

logger = logging.getLogger(__name__)

FDORG_CODES = {"E0": "PL", "D1": "BL1", "SP1": "PD", "I1": "SA", "P1": "PPL"}
FIXTURES_CSV_URL = "https://www.football-data.co.uk/fixtures.csv"
FIXTURE_FIELDS = ["match_id", "date", "round", "home_team", "away_team", "referee", "status"]
_UPCOMING = ("SCHEDULED", "TIMED", "POSTPONED")


def fixtures_path(code: str, season: str = CURRENT_SEASON) -> Path:
    return league_dir(LEAGUES[code]["dir"], season) / "fixtures.csv"


# ---------------------------------------------------------------------------
# Preklad názvov tímov
# ---------------------------------------------------------------------------

def _api_score(m: dict) -> tuple[str, str]:
    ft = (m.get("score") or {}).get("fullTime") or {}
    return str(ft.get("home")), str(ft.get("away"))


def learn_team_names(api_matches: list[dict], csv_rows: list[dict]) -> dict[str, str]:
    """{názov v API: názov v CSV} podľa odohraných zápasov, ktoré sa zhodujú dátumom a skóre.
    Dátum sa skúša v UTC aj o deň neskôr/skôr (neskoré výkopy, časové pásma)."""
    played: dict[tuple, list[dict]] = defaultdict(list)
    for r in csv_rows:
        if r.get("home_score", "") != "":
            played[(r["date"][:10], str(r["home_score"]), str(r["away_score"]))].append(r)

    votes: dict[str, Counter] = defaultdict(Counter)
    for m in api_matches:
        if m.get("status") != "FINISHED":
            continue
        utc = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00"))
        hs, as_ = _api_score(m)
        for shift in (0, 1, -1):
            cands = played.get(((utc + timedelta(days=shift)).strftime("%Y-%m-%d"), hs, as_), [])
            if len(cands) == 1:
                votes[m["homeTeam"]["name"]][cands[0]["home_team"]] += 1
                votes[m["awayTeam"]["name"]][cands[0]["away_team"]] += 1
                break
    mapping = {}
    for api_name, c in votes.items():
        (best, n), *rest = c.most_common()
        if rest and rest[0][1] * 2 > n:       # nejednoznačné (napr. 3:2 hlasy) → radšej nič
            logger.warning("Nejednoznačný tím %s: %s", api_name, dict(c))
            continue
        mapping[api_name] = best
    return mapping


# ---------------------------------------------------------------------------
# Rozhodcovia z football-data.co.uk/fixtures.csv
# ---------------------------------------------------------------------------

def fetch_couk_referees() -> dict[tuple[str, str, str], str]:
    """{(Div, domáci, hostia): rozhodca} pre zápasy najbližších dní (prázdne pri chybe)."""
    try:
        resp = SESSION.get(FIXTURES_CSV_URL, headers=headers(), timeout=20)
        resp.raise_for_status()
        resp.encoding = "utf-8-sig"
    except Exception as exc:
        logger.warning("fixtures.csv nedostupné: %s", exc)
        return {}
    return {(r["Div"], r["HomeTeam"].strip(), r["AwayTeam"].strip()): r["Referee"].strip()
            for r in csv.DictReader(io.StringIO(resp.text)) if (r.get("Referee") or "").strip()}


# ---------------------------------------------------------------------------
# Rozpis
# ---------------------------------------------------------------------------

def build_fixtures(code: str, api_matches: list[dict], csv_rows: list[dict],
                   couk_referees: dict | None = None) -> tuple[list[dict], list[str]]:
    """Riadky fixtures.csv pre budúce zápasy + zoznam tímov, ktoré sa nepodarilo preložiť."""
    names = learn_team_names(api_matches, csv_rows)
    played_pairs = {(r["home_team"], r["away_team"]) for r in csv_rows if r.get("home_score", "") != ""}
    couk_referees = couk_referees or {}
    rows, unknown = [], set()
    for m in api_matches:
        if m.get("status") not in _UPCOMING:
            continue
        home, away = names.get(m["homeTeam"]["name"]), names.get(m["awayTeam"]["name"])
        if not home or not away:
            unknown.update(n for n, t in ((m["homeTeam"]["name"], home), (m["awayTeam"]["name"], away)) if not t)
            continue
        if (home, away) in played_pairs:       # API ešte nemá výsledok, CSV už áno
            continue
        local = datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00")).astimezone()
        api_ref = next((r.get("name") for r in m.get("referees") or [] if r.get("type") == "REFEREE"), "")
        rows.append({
            "match_id": _make_match_id(code, local.strftime("%Y-%m-%d"), home, away),
            "date": local.strftime("%Y-%m-%d %H:%M"),
            "round": m.get("matchday") or "",
            "home_team": home, "away_team": away,
            "referee": couk_referees.get((code, home, away)) or api_ref or "",
            "status": PRE_MATCH,
        })
    rows.sort(key=lambda r: r["date"])
    return rows, sorted(unknown)


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def update_fixtures(code: str, season: str = CURRENT_SEASON, couk_referees: dict | None = None) -> dict:
    """Stiahne a uloží rozpis ligy. Vracia {"fixtures", "with_referee", "unknown_teams"}."""
    csv_rows = _read_csv(league_dir(LEAGUES[code]["dir"], season) / "matches.csv")
    if not csv_rows:
        raise RuntimeError(f"{LEAGUES[code]['name']}: chýba matches.csv — najprv stiahni výsledky")
    api_matches = fetch_matches(FDORG_CODES[code], season)
    if couk_referees is None:
        couk_referees = fetch_couk_referees()
    rows, unknown = build_fixtures(code, api_matches, csv_rows, couk_referees)

    out = fixtures_path(code, season)
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIXTURE_FIELDS)
        w.writeheader()
        w.writerows(rows)
    if unknown:
        logger.warning("%s: nepreložené tímy (zápasy vynechané): %s", LEAGUES[code]["name"], ", ".join(unknown))
    stats = {"fixtures": len(rows), "with_referee": sum(1 for r in rows if r["referee"]), "unknown_teams": unknown}
    logger.info("%s: %d budúcich zápasov (%d s rozhodcom) → %s",
                LEAGUES[code]["name"], stats["fixtures"], stats["with_referee"], out)
    return stats


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Rozpis budúcich zápasov (football-data.org)")
    parser.add_argument("--league", choices=list(FDORG_CODES), help="Len jedna liga (default: všetky)")
    parser.add_argument("--season", default=CURRENT_SEASON)
    args = parser.parse_args()
    couk = fetch_couk_referees()
    for code in [args.league] if args.league else FDORG_CODES:
        try:
            update_fixtures(code, args.season, couk)
        except Exception as exc:
            logger.error("%s: %s", LEAGUES[code]["name"], exc)


if __name__ == "__main__":
    main()
