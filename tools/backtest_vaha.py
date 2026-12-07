"""Spätný test váhy minulej sezóny na všetkých zápasoch tejto sezóny. Model ani nastavenie nemení.

Každý zápas sa predikuje len z minulej sezóny a zo zápasov tejto sezóny odohraných v skorších dňoch.
Porovnáva pevnú váhu EB_OLD_SEASON_W s klesajúcou w = základ * K / (K + n), kde n je priemerný počet
zápasov oboch tímov v tejto sezóne. Meria log-loss a Brier na líniách okolo priemeru ligy (celkom,
domáci, hostia).

    python -m tools.backtest_vaha            # spočíta (8 procesov) a vypíše súhrn
    python -m tools.backtest_vaha --report   # len súhrn z uložených výsledkov
"""
from __future__ import annotations

import argparse
import warnings
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import config
import model.core as nm
from common.seasons import CURRENT_SEASON, DATA_ROOT, league_dir
from leagues import LEAGUES
from model.backtest import SCOPES, lines_around, p_over, predict_baseline
from model.eb import eb_predict

OUT = DATA_ROOT / "backtest_vaha.csv"
CURRENT = "w0.60"

# názov variantu -> (základná váha, K); K = None znamená pevnú váhu
VARIANTS = {f"w{w:.2f}": (w, None) for w in (0.10, 0.30, 0.45, 0.60, 0.80, 1.00)}
VARIANTS.update({f"kles{b:.1f}_K{k}": (b, k) for b in (0.6, 1.0) for k in (5, 10, 20, 40)})


def weight_for(base: float, k: float | None, n: float) -> float:
    return base if k is None else base * k / (k + n)


def run_league(key: str) -> pd.DataFrame:
    warnings.filterwarnings("ignore")
    data_dir = league_dir(key, CURRENT_SEASON)
    cur = nm.load_data(data_dir)
    cur = cur[cur["status"] == "full_time"].reset_index(drop=True)
    hist = nm.load_history(data_dir)
    if hist is None or "season" not in cur or "season" not in hist:
        print(f"{key}: bez histórie alebo bez stĺpca season — preskočené", flush=True)
        return pd.DataFrame()
    season = nm.detect_current_season(cur)
    original = config.EB_OLD_SEASON_W
    rows = []
    for i, r in cur.iterrows():
        before = cur[cur["date"].dt.normalize() < r["date"].normalize()]
        sub = pd.concat([hist, before], ignore_index=True)
        played = [int(((before.home_team == t) | (before.away_team == t)).sum()) for t in (r.home_team, r.away_team)]
        n = float(np.mean(played))
        for market, cols in config.MARKETS.items():
            h, a = cols["home_col"], cols["away_col"]
            if h not in cur or pd.isna(r[h]) or pd.isna(r[a]):
                continue
            actual = {"home": float(r[h]), "away": float(r[a]), "total": float(r[h]) + float(r[a])}
            base, _ = predict_baseline(sub, market, None, season_aware=True)
            lines = {sc: lines_around(base[sc][0]) for sc in SCOPES}
            for name, (b, k) in VARIANTS.items():
                config.EB_OLD_SEASON_W = weight_for(b, k, n)
                try:
                    e = eb_predict(sub, r.home_team, r.away_team, r.get("referee"), market, h, a, season)
                finally:
                    config.EB_OLD_SEASON_W = original
                lam = {"home": (e["lambda_home"], e["r_home"]), "away": (e["lambda_away"], e["r_away"]),
                       "total": (e["lambda_home"] + e["lambda_away"], e["r_total"])}
                ll, br = [], []
                for sc in SCOPES:
                    for line in lines[sc]:
                        p = min(max(p_over(*lam[sc], line), 1e-4), 1 - 1e-4)
                        y = float(actual[sc] > line)
                        ll.append(-(y * np.log(p) + (1 - y) * np.log(1 - p)))
                        br.append((p - y) ** 2)
                rows.append((key, i, str(r["date"].date()), n, market, name, float(np.mean(ll)), float(np.mean(br))))
    print(f"{key}: {len(cur)} zápasov", flush=True)
    return pd.DataFrame(rows, columns=["league", "match", "date", "n", "market", "variant", "logloss", "brier"])


def compare(res: pd.DataFrame, rng: np.random.Generator, boot: int = 2000) -> pd.DataFrame:
    """Priemer log-loss a Brier na variant a 95 % interval rozdielu log-loss oproti váhe 0,6 (bootstrap po zápasoch)."""
    wide = res.groupby(["league", "match", "variant"])[["logloss", "brier"]].mean()
    ll, br = wide["logloss"].unstack("variant"), wide["brier"].unstack("variant")
    diff = ll.sub(ll[CURRENT], axis=0).values
    idx = rng.integers(0, len(ll), size=(boot, len(ll)))
    means = np.stack([diff[i].mean(axis=0) for i in idx])
    lo, hi = np.percentile(means, [2.5, 97.5], axis=0)
    return pd.DataFrame({"zapasov": len(ll), "logloss": ll.mean(), "brier": br.mean(), "rozdiel": diff.mean(axis=0),
                         "lo95": lo, "hi95": hi}, index=ll.columns).sort_values("logloss")


def report(res: pd.DataFrame) -> None:
    rng = np.random.default_rng(1)
    pd.set_option("display.width", 200)
    show = lambda title, part: print(f"\n=== {title} ===\n{compare(part, rng).round(5).to_string()}")
    show("všetky trhy", res)
    for market, part in res.groupby("market"):
        show(market, part)
    phase = pd.cut(res["n"], [-1, 4.5, 8.5, 99], labels=["0-4 zápasy", "5-8 zápasov", "9+ zápasov"])
    for name, part in res.groupby(phase, observed=True):
        show(f"fáza: {name}", part)
        for market, sub in part.groupby("market"):
            show(f"fáza: {name} / {market}", sub)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", action="store_true")
    if not ap.parse_args().report:
        with ProcessPoolExecutor(max_workers=8) as pool:
            parts = list(pool.map(run_league, [lg.key for lg in LEAGUES]))
        pd.concat(parts, ignore_index=True).to_csv(OUT, index=False)
    report(pd.read_csv(OUT))


if __name__ == "__main__":
    main()
