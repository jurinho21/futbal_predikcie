"""
Doplnkové trhy (strely spolu, ofsajdy): len statická stránka, tipy vždy medzi sledovanými.

Počítajú sa tým istým modelom ako hlavné trhy (model.core), ale mimo neho: core.py a eb.py sa nemenia,
takže verzia modelu a vzorka doterajších tipov ostávajú. Liga, ktorej zdroj štatistiku nemá, trh nedostane.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd

import config
from model.core import _predict_market, detect_current_season

MIN_MATCHES = 30      # menej zápasov tejto sezóny so štatistikou = trh sa neponúka


def _prepare(df: Optional[pd.DataFrame], cols: dict) -> Optional[pd.DataFrame]:
    """Kópia s číselnými stĺpcami trhu a súčtom; None, ak zdroj štatistiku nemá."""
    h, a = cols["home_col"], cols["away_col"]
    if df is None or h not in df.columns or a not in df.columns:
        return None
    out = df.copy()
    for col in (h, a):
        out[col] = pd.to_numeric(out[col], errors="coerce")
    # Zdroj, ktorý nikdy nezapíše nulu, ju vynecháva: prázdne je 0, ak má zápas ostatné štatistiky (strely).
    known = out[[h, a]].stack().dropna()      # sezóna úplne bez údaja nie sú nuly
    if len(known) and not (known == 0).any() and "home_shots" in out.columns:
        played = pd.to_numeric(out["home_shots"], errors="coerce").notna()
        if "status" in out.columns:
            played &= out["status"] == "full_time"
        for col in (h, a):
            out.loc[played, col] = out.loc[played, col].fillna(0)
    out[cols["total_col"]] = out[h] + out[a]
    return out


def _to_current_level(old: pd.DataFrame, current: pd.DataFrame, cols: dict, k: float) -> pd.DataFrame:
    """Minulá sezóna prenásobená tak, aby jej priemer bol bližšie k priemeru tejto sezóny."""
    out, n = old.copy(), int(current[cols["total_col"]].notna().sum())
    for col in (cols["home_col"], cols["away_col"]):
        before, now = out[col].mean(), current[col].mean()
        if before > 0 and n:
            out[col] = out[col] * (n * now + k * before) / (n + k) / before
    out[cols["total_col"]] = out[cols["home_col"]] + out[cols["away_col"]]
    return out


def predict_extra(df: pd.DataFrame, home_team: str, away_team: str, referee: Optional[str] = None,
                  history: Optional[pd.DataFrame] = None) -> dict:
    """Ako model.core.predict_match, ale len pre config.EXTRA_MARKETS, ktoré liga má."""
    result = {}
    for market, cols in config.EXTRA_MARKETS.items():
        data = _prepare(df, cols)
        if data is None:
            continue
        subset = data[data["status"] == "full_time"] if "status" in data.columns else data
        if int(subset[cols["total_col"]].notna().sum()) < MIN_MATCHES:
            continue
        old = _prepare(history, cols)
        if old is not None and market in config.EXTRA_LEVEL_K:
            old = _to_current_level(old, subset, cols, config.EXTRA_LEVEL_K[market])
        home_rows = subset[subset["home_team"] == home_team]
        away_rows = subset[subset["away_team"] == away_team]
        h2h_rows = subset[((subset["home_team"] == home_team) & (subset["away_team"] == away_team))
                          | ((subset["home_team"] == away_team) & (subset["away_team"] == home_team))]
        result[market] = _predict_market(
            market, cols, subset, home_team, away_team, referee, 1.0, 1.0, home_rows, away_rows, h2h_rows,
            current_season=detect_current_season(subset),
            model_data=subset if old is None else pd.concat([old, subset], ignore_index=True))
    return result
