"""
Kontrola stavu dát: pre každú ligu a sezónu počty zápasov, dátum posledného odohraného,
pokrytie rozhodcov a štatistík a podozrivé miesta (chýbajúce zápasy, duplicity, staré dáta).

Použitie:
    python -m tools.health              # všetky ligy a sezóny
    python -m tools.health --current    # len aktuálna sezóna
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pandas as pd

from common.schema import FULL_TIME, PRE_MATCH, normalize_status, parse_match_date
from common.seasons import CURRENT_SEASON, start_year
from leagues import League, available
from ui.upcoming import load_upcoming

STAT_COLS = {"fauly": "home_fouls", "SoT": "home_shots_on_target", "rohy": "home_corners", "ŽK": "home_yellow"}
MIN_COVERAGE = 0.9        # pod týmto podielom odohraných zápasov sa pokrytie hlási
STALE_DAYS = 14           # aktuálna sezóna bez odohraného zápasu dlhšie → staré dáta?
MAX_PLAYED_SPREAD = 2     # aktuálna sezóna: rozdiel v počte odohraných zápasov medzi tímami → chýbajú zápasy?
LATEST_START = (8, 31)    # všetky sledované ligy začínajú v júli/auguste; neskorší prvý zápas → chýbajú prvé kolá


@dataclass
class Health:
    league: str
    season: str
    matches: int = 0
    played: int = 0
    scheduled: int = 0
    last_played: str = ""
    referee: float | None = None
    stats: dict[str, float] = field(default_factory=dict)
    zero_filled: set[str] = field(default_factory=set)   # stĺpce bez núl: prázdne = 0 (ako v modeli)
    warnings: list[str] = field(default_factory=list)


def _blank(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip().isin(["", "nan", "None"])


def _coverage(series: pd.Series) -> float:
    return float((~_blank(series)).mean()) if len(series) else 0.0


def _has_no_zero(series: pd.Series) -> bool:
    """Rovnaké pravidlo ako model.core: stĺpec bez jedinej nuly → zdroj nuly nezapisuje."""
    return not (pd.to_numeric(series, errors="coerce") == 0).any()


def _name_key(name: str) -> str:
    """'LE Mans FC' aj 'Le Mans FC' → 'lemansfc' (bez veľkosti písmen, diakritiky a interpunkcie)."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", ascii_name.lower())


def name_warnings(df: pd.DataFrame, upcoming_teams: set[str] = frozenset()) -> list[str]:
    """Ten istý tím / rozhodca v rôznom zápise a tím v rozpise bez jediného odohraného zápasu
    (model by ho bral ako nový tím bez histórie)."""
    out = []
    for what, cols in (("tím", ("home_team", "away_team")), ("rozhodca", ("referee",))):
        names = {str(v).strip() for c in cols if c in df for v in df[c]} - {"", "nan", "None"}
        if what == "tím":
            names |= set(upcoming_teams)
        groups: dict[str, set[str]] = {}
        for n in names:
            groups.setdefault(_name_key(n), set()).add(n)
        out += [f"{what} v rôznom zápise: " + " / ".join(sorted(g)) for g in groups.values() if len(g) > 1]

    played = df[[normalize_status(v) == FULL_TIME for v in df.get("status", [""] * len(df))]]
    if len(played):
        have = set(played["home_team"]) | set(played["away_team"])
        planned = df.loc[[normalize_status(v) == PRE_MATCH for v in df.get("status", [""] * len(df))]]
        future = (set(planned["home_team"]) | set(planned["away_team"]) | set(upcoming_teams)) - {""}
        missing = sorted(t for t in future - have if "/" not in t)
        if missing:
            out.append("tím v rozpise bez odohraného zápasu (iný zápis názvu?): " + ", ".join(missing))
    return out


def check_frame(df: pd.DataFrame, league: str, season: str, now: datetime | None = None,
                upcoming_teams: set[str] = frozenset()) -> Health:
    """Kontrola jedného matches.csv (oddelená od súborov kvôli testom)."""
    now = now or datetime.now()
    h = Health(league, season, matches=len(df))
    if df.empty:
        h.warnings.append("prázdne CSV")
        return h

    status = [normalize_status(v) for v in df.get("status", pd.Series([""] * len(df)))]
    df = df.assign(_status=status)
    played = df[df["_status"] == FULL_TIME]
    h.played, h.scheduled = len(played), int((df["_status"] == PRE_MATCH).sum())

    current = season == CURRENT_SEASON
    dates = [parse_match_date(str(d)) for d in played.get("date", [])]
    dates = [d for d in dates if d]
    # Sezóna trvá od 1. júla roku začiatku do 30. júna nasledujúceho roka
    season_from = datetime(start_year(season), 7, 1)
    season_to = datetime(start_year(season) + 1, 7, 1)
    foreign = [d for d in dates if not season_from <= d < season_to]
    if foreign:
        h.warnings.append(f"{len(foreign)} odohraných zápasov mimo sezóny "
                          f"(napr. {min(foreign):%d.%m.%Y}) — patria do iného priečinka?")
        dates = [d for d in dates if season_from <= d < season_to]
    if dates:
        first, last = min(dates), max(dates)
        h.last_played = f"{last:%Y-%m-%d}"
        if current and now - last > timedelta(days=STALE_DAYS):
            h.warnings.append(f"posledný odohraný zápas pred {(now - last).days} dňami — aktualizovať?")
        if current and (first.month, first.day) > LATEST_START and first.month < 12:
            h.warnings.append(f"prvý odohraný zápas až {first:%d.%m.} — chýbajú prvé kolá?")

    if len(played):
        no_score = pd.to_numeric(played.get("home_score"), errors="coerce").isna().sum()
        if no_score:
            h.warnings.append(f"{no_score} odohraných zápasov bez skóre")
        if "referee" in played:
            h.referee = _coverage(played["referee"])
            if h.referee < MIN_COVERAGE:
                h.warnings.append(f"rozhodca chýba v {round((1 - h.referee) * h.played)} odohraných zápasoch")
        for name, col in STAT_COLS.items():
            if col in played:
                blanks = _blank(played[col]).any()
                if blanks and _has_no_zero(played[col]):
                    h.zero_filled.add(name)
                    h.stats[name] = 1.0
                else:
                    h.stats[name] = _coverage(played[col])
        low = [f"{n} {c:.0%}" for n, c in h.stats.items() if c < MIN_COVERAGE]
        if low:
            h.warnings.append("málo štatistík: " + ", ".join(low))

        counts = pd.concat([played["home_team"], played["away_team"]]).value_counts()
        if len(counts) > 1:
            if current and counts.max() - counts.min() > MAX_PLAYED_SPREAD:
                h.warnings.append(f"tímy majú {counts.min()}–{counts.max()} odohraných zápasov "
                                  f"(najmenej {counts.idxmin()}) — chýbajú zápasy?")
            # uzavretá sezóna: každý s každým doma aj vonku (nadstavba môže pridať, nie ubrať)
            expected = 2 * (len(counts) - 1)
            if not current and counts.min() < expected:
                short = int((counts < expected).sum())
                h.warnings.append(f"{short} tímov má menej ako {expected} odohraných zápasov "
                                  f"(najmenej {counts.idxmin()}: {counts.min()}) — chýbajú zápasy?")

    dup = df.duplicated(subset=[c for c in ("date", "home_team", "away_team") if c in df], keep=False).sum()
    if dup:
        h.warnings.append(f"{dup} duplicitných riadkov (dátum + tímy)")
    h.warnings += name_warnings(df, upcoming_teams)
    return h


def check_league(lg: League, season: str) -> Health:
    csv_path = lg.data_dir(season) / "matches.csv"
    if not csv_path.exists():
        return Health(lg.name, season, warnings=["chýba matches.csv"])
    df = pd.read_csv(csv_path, dtype=str, keep_default_na=False)
    upcoming = set()
    if season == CURRENT_SEASON:   # Eredivisie a pod. majú budúce zápasy len v JSON, nie v CSV
        for m in load_upcoming(lg.data_dir(season), lg.layout, days_ahead=14):
            upcoming |= {m["home"], m["away"]}
    return check_frame(df, lg.name, season, upcoming_teams=upcoming)


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v:.0%}"


def report(rows: list[Health]) -> str:
    stat_names = list(STAT_COLS)
    head = f"{'Liga':<22}{'Sez.':<6}{'Zápasy':>7}{'Odohr.':>7}{'Plán':>6}  {'Posledný':<11}{'Rozh.':>6}" + \
           "".join(f"{n:>7}" for n in stat_names)
    lines = [head, "-" * len(head)]
    for h in rows:
        lines.append(f"{h.league:<22}{h.season:<6}{h.matches:>7}{h.played:>7}{h.scheduled:>6}  "
                     f"{h.last_played or '—':<11}{_pct(h.referee):>6}" +
                     "".join(f"{_pct(h.stats.get(n)) + ('*' if n in h.zero_filled else ''):>7}" for n in stat_names))
        lines.extend(f"{'':<28}⚠ {w}" for w in h.warnings)
    n_warn = sum(len(h.warnings) for h in rows)
    lines.append("")
    if any(h.zero_filled for h in rows):
        lines.append("* zdroj nezapisuje nuly — prázdne hodnoty sa berú ako 0 (rovnako ako v modeli)")
    lines.append(f"Upozornení: {n_warn}" if n_warn else "Bez upozornení.")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Kontrola stavu dát líg")
    parser.add_argument("--current", action="store_true", help=f"Len aktuálna sezóna ({CURRENT_SEASON})")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    rows = [check_league(lg, s) for lg, s in available() if not args.current or s == CURRENT_SEASON]
    print(report(rows))


if __name__ == "__main__":
    main()
