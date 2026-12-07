"""Edge len z dát tejto sezóny (bez minulej) pre uložené tipy — spätný dopočet a rozbor váhy minulej sezóny.

Pre každý tip sa model prepočíta len z dát odohraných PRED zápisom tipu (recorded_at):
  - s históriou  -> kontrola, že sa zhoduje s uloženou model_prob (overí, že sa nepoužili budúce dáta),
  - bez histórie -> pravdepodobnosť "len táto sezóna"; edge_sezona = p * bm_odds - 1.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

import config

from model.core import load_data, load_history, predict_match
from web.build import compact_market

logger = logging.getLogger(__name__)


def prob_of(pred: dict, market: str, bet_type: str, line, direction: str):
    """Pravdepodobnosť stávky z výstupu predict_match, alebo None, keď ju model nemá."""
    line = float(line or 0)
    book = None if bet_type == "1x2" else {bet_type: {line: 1}}
    cm = compact_market(market, pred[market], book)
    if bet_type == "1x2":
        return (cm.get("x12") or {}).get(direction)
    for ln, p_over, p_under in cm.get(bet_type, []):
        if abs(float(ln) - line) < 1e-9:
            return p_over if direction == "O" else p_under
    return None


class LeagueContext:
    """Dáta jednej ligy pripravené na prepočet tipov v čase zápisu."""

    def __init__(self, data_dir: Path):
        self.df = load_data(data_dir)
        self.history = load_history(data_dir)
        self.dates = self.df["date"]
        self._cache: dict = {}

    def referee(self, home: str, away: str, match_date: str) -> str | None:
        day = pd.Timestamp(str(match_date)[:10])
        rows = self.df[(self.df.home_team == home) & (self.df.away_team == away)]
        if rows.empty or "referee" not in rows:
            return None
        rows = rows.assign(gap=(rows["date"] - day).abs()).sort_values("gap")
        ref = rows.iloc[0]["referee"]
        return ref if isinstance(ref, str) and ref.strip() else None

    def before_idx(self, recorded_at: str, same_day_played: bool = False) -> int:
        stamp = pd.Timestamp(str(recorded_at)[:10] if not same_day_played else str(recorded_at))
        return int((self.dates < stamp).sum())

    def pred(self, tip: pd.Series, use_history: bool, same_day_played: bool = False, with_referee: bool = True,
             weight: float | None = None):
        ref = self.referee(tip["home_team"], tip["away_team"], tip["match_date"]) if with_referee else None
        idx = self.before_idx(tip["recorded_at"], same_day_played)
        key = (tip["home_team"], tip["away_team"], ref, idx, use_history, weight)
        if key not in self._cache:
            old = config.EB_OLD_SEASON_W
            if weight is not None:
                config.EB_OLD_SEASON_W = weight
            try:
                self._cache[key] = predict_match(self.df, tip["home_team"], tip["away_team"], ref, before_idx=idx,
                                                 history=self.history if use_history else None)
            finally:
                config.EB_OLD_SEASON_W = old
        return self._cache[key]


EXACT_TOL = 0.0006          # model_prob je v CSV zaokrúhlená na 4 miesta; takýto rozdiel berieme za zhodu
WEIGHTS = (0.15, 0.3, 0.45, 0.6, 0.8, 1.0)   # váhy zápasov minulej sezóny pre rozbor (v modeli teraz 0,6)


def season_prob(ctx: LeagueContext, tip: pd.Series) -> tuple[float | None, str]:
    """(pravdepodobnosť len z dát tejto sezóny v čase zápisu, zdroj).

    "spatne" = prepočet s históriou sa zhoduje s uloženou model_prob, takže vstupy boli rovnaké;
    "odhad"  = prepočet sa líši (dáta ligy sa medzitým upravili, napr. oneskorené štatistiky alebo rozhodca),
               preto sa k uloženej pravdepodobnosti pripočíta len rozdiel, ktorý spôsobuje chýbajúca história."""
    market, bt, line, d = tip["market"], tip["bet_type"], tip["line"], tip["direction"]
    full = prob_of(ctx.pred(tip, True), market, bt, line, d)
    alt = prob_of(ctx.pred(tip, False), market, bt, line, d)
    if full is None or alt is None:
        return None, ""
    stored = float(tip["model_prob"])
    if abs(full - stored) <= EXACT_TOL:
        return alt, "spatne"
    return min(max(stored + alt - full, 0.0), 1.0), "odhad"


def backfill(data_root: Path, dry_run: bool = False) -> dict:
    """Doplní edge_sezona a edge_sezona_zdroj do tips.csv všetkých líg tam, kde chýbajú."""
    from model.tips import TIPS_CSV_NAME, _ensure_schema
    counts = {"spatne": 0, "odhad": 0, "nedostupne": 0}
    for path in sorted(Path(data_root).glob(f"*/{TIPS_CSV_NAME}")):
        if path.parent.name.startswith("_") or not path.parent.name.endswith("_2627"):
            continue
        _ensure_schema(path)
        tips = pd.read_csv(path, dtype=str, keep_default_na=False)
        todo = tips.index[tips["edge_sezona"] == ""]
        if not len(todo):
            continue
        ctx = LeagueContext(path.parent)
        for i in todo:
            tip = tips.loc[i]
            p, source = season_prob(ctx, tip)
            if p is None:
                counts["nedostupne"] += 1
                continue
            tips.at[i, "edge_sezona"] = f"{p * float(tip['bm_odds']) - 1:.4f}"
            tips.at[i, "edge_sezona_zdroj"] = source
            counts[source] += 1
        if not dry_run:
            tips.to_csv(path, index=False)
    return counts


if __name__ == "__main__":
    import argparse
    from common.seasons import DATA_ROOT
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    print(backfill(DATA_ROOT, ap.parse_args().dry_run))
