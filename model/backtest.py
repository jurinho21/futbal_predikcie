"""
Walk-forward backtest bočných trhov + audit tipov.

Každý zápas sa predikuje len z dát PRED ním. Pre každý zápas sa vyhodnotí viac línií okolo
priemeru ligy (±2), model sa porovná s jednoduchým základom (priemer ligy) cez log-loss a Brier.
Rozdiely sa dopĺňajú 90 % intervalom (bootstrap po zápasoch) — ak interval zahŕňa 0, model
sa od základu štatisticky nelíši.

Použitie:
    python -m model.backtest backtest data/nikeliga_2627
    python -m model.backtest backtest data/nikeliga_2627 --markets fouls,shots_on_target --scope total --start 50
    python -m model.backtest backtest data/nikeliga_2627 --variants baseline,eb,eb_blend,eb_platt,eb_d2,eb_d7
    python -m model.backtest audit-tips data/nikeliga_2627

Poznámka: backtest nepoužíva kurzy bookmakera (nie sú historicky dostupné). Ukazuje len, či sú
pravdepodobnosti modelu lepšie ako priemer ligy. Na zisk treba porovnanie s reálnymi kurzami.
"""

from __future__ import annotations

import argparse
import logging
import sys
import warnings
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit, logit
from scipy.stats import nbinom, poisson

import config as cfg
import model.core as nm
from model.eb import eb_predict

logger = logging.getLogger(__name__)
warnings.filterwarnings("ignore")

SCOPES = ("total", "home", "away")
DEFAULT_VARIANTS = ("baseline", "eb", "eb_blend", "eb_platt")
EPS = 1e-4


# ---------------------------------------------------------------------------
# POMOCNÉ
# ---------------------------------------------------------------------------

def p_over(lam: float, r: Optional[float], line: float) -> float:
    k = int(line + 0.5)
    if r is None or not np.isfinite(r):
        return float(1.0 - poisson.cdf(k - 1, lam))
    return float(1.0 - nbinom.cdf(k - 1, r, r / (r + lam)))


def raw_r(series: pd.Series, min_n: int = 20) -> Optional[float]:
    v = pd.to_numeric(series, errors="coerce").dropna()
    if len(v) < min_n or v.var() <= v.mean():
        return None
    return float(v.mean() ** 2 / (v.var() - v.mean()))


def lines_around(mean: float, k: int = 2) -> list[float]:
    c = int(round(mean))
    return [l + 0.5 for l in range(max(0, c - k), c + k + 1)]


def _pick(scope: str, h, a, t):
    return {"home": h, "away": a, "total": t}[scope]


# ---------------------------------------------------------------------------
# PREDIKTORY VARIANTOV  -> {scope: (lambda, r, {"O<line>": p}|None)}
# ---------------------------------------------------------------------------

def _from_lambda(lh, la, rh, ra, rt):
    return {"home": (lh, rh), "away": (la, ra), "total": (lh + la, rt)}


def predict_baseline_ew(sub, market, halflife: float = 40.0):
    """Základ s plynulým sledovaním úrovne ligy: exponenciálne vážený priemer (polčas v zápasoch)."""
    c = cfg.MARKETS[market]
    w = 0.5 ** ((len(sub) - 1 - np.arange(len(sub))) / halflife)
    out = {}
    for sc, col in (("home", c["home_col"]), ("away", c["away_col"]), ("total", c["total_col"])):
        v = pd.to_numeric(sub[col], errors="coerce").values
        ok = ~np.isnan(v)
        out[sc] = (float(np.average(v[ok], weights=w[ok])), raw_r(sub[col]))
    return out


def predict_baseline(sub, market, r, season_aware=False):
    """Základ = priemer ligy. season_aware: priemer len z aktuálnej sezóny (ak má >= 10 zápasov)."""
    if season_aware and "season" in sub.columns and sub["season"].nunique() > 1:
        cur = sub[sub["season"] == sub["season"].max()]
        if len(cur) >= 10:
            sub = cur
    h_col, a_col, t_col = (cfg.MARKETS[market][k] for k in ("home_col", "away_col", "total_col"))
    lh, la = pd.to_numeric(sub[h_col], errors="coerce").mean(), pd.to_numeric(sub[a_col], errors="coerce").mean()
    return _from_lambda(lh, la, raw_r(sub[h_col]), raw_r(sub[a_col]), raw_r(sub[t_col])), None


def predict_eb(sub, row, market, decay=None, sot_mode=None, yellow_mode=None, corners_mode=None):
    c = cfg.MARKETS[market]
    cs = nm.detect_current_season(sub)
    e = eb_predict(sub, row.home_team, row.away_team, row.get("referee"), market,
                   c["home_col"], c["away_col"], cs, decay=decay, sot_mode=sot_mode, yellow_mode=yellow_mode,
                   corners_mode=corners_mode)
    return _from_lambda(e["lambda_home"], e["lambda_away"], e["r_home"], e["r_away"], e["r_total"]), None


def _ou_key(scope):
    return {"total": "over_under", "home": "over_under_home", "away": "over_under_away"}[scope]


def _blend_key(scope):
    return {"total": "over_under_blended", "home": "over_under_home_blended",
            "away": "over_under_away_blended"}[scope]


# ---------------------------------------------------------------------------
# WALK-FORWARD
# ---------------------------------------------------------------------------

def run_backtest(df: pd.DataFrame, markets, scopes, variants, start: int = 50, decays=None) -> pd.DataFrame:
    """Vráti long DataFrame: i, market, scope, variant, line, p, y."""
    rows = []
    n = len(df)
    _EB_CACHE.clear()  # cache je platná len v rámci jedného behu nad jedným datasetom
    for i in range(start, n):
        r = df.iloc[i]
        sub = df.iloc[:i]
        pm = {}
        if "eb_blend" in variants:  # celý pipeline (vrátane credibility blendu s hit rates)
            pm["eb"] = nm.predict_match(df, r.home_team, r.away_team, r.get("referee"), before_idx=i)
        for mk in markets:
            c = cfg.MARKETS[mk]
            actual = {"home": r[c["home_col"]], "away": r[c["away_col"]], "total": r[c["total_col"]]}
            if any(pd.isna(v) for v in actual.values()):
                continue
            base, _ = predict_baseline(sub, mk, None)
            base_cs, _ = predict_baseline(sub, mk, None, season_aware=True)
            for sc in scopes:
                lam_b, rb = base_cs[sc]   # línie sú okolo aktuálnej úrovne ligy, ako by ich dal bookmaker
                for line in lines_around(lam_b):
                    y = float(actual[sc] > line)
                    for v in variants:
                        p = _variant_p(v, sc, mk, line, base, sub, r, pm, decays)
                        if p is None:
                            continue
                        rows.append((i, mk, sc, v, line, p, y))
    return pd.DataFrame(rows, columns=["i", "market", "scope", "variant", "line", "p", "y"])


_EB_CACHE: dict = {}


def _variant_p(v, sc, mk, line, base, sub, r, pm, decays):
    if v == "baseline_ew":
        lam, rr = predict_baseline_ew(sub, mk)[sc]
        return p_over(lam, rr, line)
    if v == "baseline_cs":
        lam, rr = predict_baseline(sub, mk, None, season_aware=True)[0][sc]
        return p_over(lam, rr, line)
    if v == "baseline":
        lam, rr = base[sc]
        return p_over(lam, rr, line)
    if v == "eb_blend":
        return pm["eb"][mk][_blend_key(sc)].get(f"O{line}")
    if v.startswith("eb:"):
        # generický variant: eb:sot=index,yellow=blend,d=0.02,ps=30
        opts = dict(kv.split("=") for kv in v[3:].split(",") if kv)
        key = (len(sub), r.home_team, r.away_team, mk, v)
        if key not in _EB_CACHE:
            old_ps = cfg.EB_ICC_PRIOR_STRENGTH
            if "ps" in opts:
                cfg.EB_ICC_PRIOR_STRENGTH = float(opts["ps"])
            try:
                _EB_CACHE[key], _ = predict_eb(sub, r, mk, decay=float(opts["d"]) if "d" in opts else None,
                                               sot_mode=opts.get("sot"), yellow_mode=opts.get("yellow"),
                                               corners_mode=opts.get("corners"))
            finally:
                cfg.EB_ICC_PRIOR_STRENGTH = old_ps
        lam, rr = _EB_CACHE[key][sc]
        return p_over(lam, rr, line)
    if v == "eb" or v.startswith("eb_d") or v.startswith("eb_sot"):
        key = (len(sub), r.home_team, r.away_team, mk, v)
        if key not in _EB_CACHE:
            decay = None
            sot_mode = None
            if v.startswith("eb_d"):
                decay = float(v[4:]) / 100.0
            if v == "eb_sot_shots":
                sot_mode = "via_shots"
            if v == "eb_sot_direct":
                sot_mode = "direct"
            _EB_CACHE[key], _ = predict_eb(sub, r, mk, decay=decay, sot_mode=sot_mode)
        lam, rr = _EB_CACHE[key][sc]
        return p_over(lam, rr, line)
    if v == "eb_platt":
        return None  # dopočíta sa po walk-forward (apply_platt)
    raise ValueError(f"Neznámy variant: {v}")


def apply_platt(res: pd.DataFrame, source="eb", name="eb_platt", min_matches: int = 40,
                ridge: float = 20.0) -> pd.DataFrame:
    """Online rekalibrácia p' = σ(a + b·logit p), fit len na zápasoch pred i (ridge k a=0, b=1)."""
    out = []
    for (mk, sc), g in res[res.variant == source].groupby(["market", "scope"]):
        matches = sorted(g.i.unique())
        for i in matches:
            past = g[g.i < i]
            cur = g[g.i == i]
            if past.i.nunique() < min_matches:
                a, b = 0.0, 1.0
            else:
                x = logit(np.clip(past.p.values, EPS, 1 - EPS)); y = past.y.values
                w = 1.0 / past.groupby("i").p.transform("size").values  # každý zápas rovnako

                def nll(t):
                    q = np.clip(expit(t[0] + t[1] * x), EPS, 1 - EPS)
                    return -(w * (y * np.log(q) + (1 - y) * np.log(1 - q))).sum() + ridge * (t[0] ** 2 + (t[1] - 1) ** 2)
                a, b = minimize(nll, [0.0, 1.0], method="BFGS").x
            q = expit(a + b * logit(np.clip(cur.p.values, EPS, 1 - EPS)))
            out.append(cur.assign(variant=name, p=q))
    return pd.concat([res] + out, ignore_index=True) if out else res


# ---------------------------------------------------------------------------
# METRIKY
# ---------------------------------------------------------------------------

def _loss(p, y):
    p = np.clip(p, EPS, 1 - EPS)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def summarize(res: pd.DataFrame, baseline="baseline", n_boot: int = 2000, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    res = res.assign(ll=_loss(res.p.values, res.y.values), br=(res.p - res.y) ** 2)
    for (mk, sc), g in res.groupby(["market", "scope"]):
        per = g.groupby(["variant", "i"]).agg(ll=("ll", "mean"), br=("br", "mean")).reset_index()
        piv = per.pivot(index="i", columns="variant", values="ll").dropna()
        if baseline not in piv.columns:
            continue
        for v in piv.columns:
            d = (piv[v] - piv[baseline]).values
            boots = [rng.choice(d, len(d)).mean() for _ in range(n_boot)] if v != baseline else [0, 0]
            lo, hi = np.percentile(boots, [5, 95])
            rows.append({"market": mk, "scope": sc, "variant": v, "n_zapasov": len(d),
                         "logloss": piv[v].mean(),
                         "brier": per[per.variant == v].set_index("i").loc[piv.index, "br"].mean(),
                         "rozdiel_vs_zaklad": d.mean() if v != baseline else 0.0,
                         "ci90_lo": lo, "ci90_hi": hi,
                         "vyznamne_lepsi": bool(hi < 0) if v != baseline else False})
    return pd.DataFrame(rows)


def calibration_table(res: pd.DataFrame, variant: str, market: str, scope: str = "total") -> pd.DataFrame:
    g = res[(res.variant == variant) & (res.market == market) & (res.scope == scope)].copy()
    g["bin"] = pd.cut(g.p, [0, .2, .35, .45, .55, .65, .8, 1.0])
    return g.groupby("bin", observed=True).agg(n=("y", "size"), predikovane=("p", "mean"),
                                               skutocne=("y", "mean")).round(3)


# ---------------------------------------------------------------------------
# 1X2 ŠPECIÁLY (kto bude mať viac faulov / SoT / rohov / kariet)
# ---------------------------------------------------------------------------

X12_VARIANTS = ("freq", "freq_cs", "winrate", "nb")


def _outcome(h, a) -> int:
    return 0 if h > a else (1 if h == a else 2)   # 0 = "1", 1 = "X", 2 = "2"


def _freq_probs(sub, h_col, a_col, season_aware=False) -> np.ndarray:
    if season_aware and "season" in sub.columns and sub["season"].nunique() > 1:
        cur = sub[sub["season"] == sub["season"].max()]
        if len(cur) >= 30:
            sub = cur
    h = pd.to_numeric(sub[h_col], errors="coerce"); a = pd.to_numeric(sub[a_col], errors="coerce")
    ok = h.notna() & a.notna()
    h, a = h[ok].values, a[ok].values
    cnt = np.array([(h > a).sum(), (h == a).sum(), (h < a).sum()], float) + 1.0
    return cnt / cnt.sum()


def run_backtest_1x2(df: pd.DataFrame, markets, variants=X12_VARIANTS, start: int = 50,
                     draw_scales=(1.0,)) -> pd.DataFrame:
    """Long DataFrame: i, market, variant, p1, pX, p2, y (0/1/2)."""
    rows = []
    for i in range(start, len(df)):
        r = df.iloc[i]
        sub = df.iloc[:i]
        cs = nm.detect_current_season(sub)
        for mk in markets:
            c = cfg.MARKETS[mk]
            h, a = r[c["home_col"]], r[c["away_col"]]
            if pd.isna(h) or pd.isna(a):
                continue
            y = _outcome(h, a)
            probs = {}
            if "freq" in variants:
                probs["freq"] = _freq_probs(sub, c["home_col"], c["away_col"])
            if "freq_cs" in variants:
                probs["freq_cs"] = _freq_probs(sub, c["home_col"], c["away_col"], True)
            if "winrate" in variants:
                w = nm._winrate_probs(mk, c["home_col"], c["away_col"], sub, r.home_team, r.away_team, cs)
                probs["winrate"] = np.array([w["1"], w["X"], w["2"]])
            if "nb" in variants:
                e = eb_predict(sub, r.home_team, r.away_team, r.get("referee"), mk,
                               c["home_col"], c["away_col"], cs)
                for ds in draw_scales:
                    w = nm._lambda_probs(e["lambda_home"], e["lambda_away"], e["r_home"], e["r_away"], ds)
                    probs["nb" if ds == 1.0 else f"nb_x{ds:g}"] = np.array([w["1"], w["X"], w["2"]])
            for v, p in probs.items():
                rows.append((i, mk, v, p[0], p[1], p[2], y))
    return pd.DataFrame(rows, columns=["i", "market", "variant", "p1", "pX", "p2", "y"])


def summarize_1x2(res: pd.DataFrame, baseline="freq", n_boot: int = 2000, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    P = res[["p1", "pX", "p2"]].clip(EPS, 1).values
    res = res.assign(ll=-np.log(P[np.arange(len(res)), res.y.values.astype(int)]),
                     br=((P - np.eye(3)[res.y.values.astype(int)]) ** 2).sum(axis=1))
    out = []
    for mk, g in res.groupby("market"):
        piv = g.pivot(index="i", columns="variant", values="ll").dropna()
        brp = g.pivot(index="i", columns="variant", values="br").loc[piv.index]
        for v in piv.columns:
            d = (piv[v] - piv[baseline]).values
            boots = [rng.choice(d, len(d)).mean() for _ in range(n_boot)] if v != baseline else [0, 0]
            lo, hi = np.percentile(boots, [5, 95])
            out.append({"market": mk, "variant": v, "n": len(d), "logloss": piv[v].mean(),
                        "brier": brp[v].mean(), "rozdiel_vs_freq": d.mean() if v != baseline else 0.0,
                        "ci90_lo": lo, "ci90_hi": hi, "vyznamne_lepsi": bool(hi < 0) if v != baseline else False})
    return pd.DataFrame(out)


def calibration_1x2(res: pd.DataFrame, variant: str, market: str) -> pd.DataFrame:
    """Priemer predikovaných vs skutočných podielov 1 / X / 2."""
    g = res[(res.variant == variant) & (res.market == market)]
    return pd.DataFrame({"predikovane": [g.p1.mean(), g.pX.mean(), g.p2.mean()],
                         "skutocne": [(g.y == 0).mean(), (g.y == 1).mean(), (g.y == 2).mean()]},
                        index=["1", "X", "2"]).round(3)


# ---------------------------------------------------------------------------
# AUDIT TIPOV
# ---------------------------------------------------------------------------

def audit_tips(data_dir: Path) -> None:
    path = Path(data_dir) / "tips.csv"
    if not path.exists():
        print("tips.csv nenájdený"); return
    t = pd.read_csv(path)
    print(f"\nTipy: {len(t)} (vyhodnotené: {int(t.status.isin(['won','lost']).sum())})")
    sus = t[t.edge > cfg.EDGE_SANITY_MAX]
    print(f"Podozrivý edge (> {cfg.EDGE_SANITY_MAX:.0%}): {len(sus)} z {len(t)}")
    if len(sus):
        cols = ["match_date", "home_team", "away_team", "market", "bet_type", "line", "direction",
                "model_prob", "model_odds", "bm_odds", "edge"]
        print(sus[cols].to_string(index=False))
    done = t[t.status.isin(["won", "lost"])]
    if len(done):
        exp = (done.model_prob * done.bm_odds - 1).mean()
        real = (done.status.eq("won") * (done.bm_odds - 1) - done.status.eq("lost")).mean()
        print(f"\nPriemerný očakávaný zisk na 1 jednotku podľa modelu: {exp:+.1%}")
        print(f"Skutočný zisk na 1 jednotku (n={len(done)}): {real:+.1%}  (príliš málo tipov na záver)")
        print(f"Priemerná pravdepodobnosť modelu: {done.model_prob.mean():.1%}, "
              f"skutočná úspešnosť: {done.status.eq('won').mean():.1%}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _load_for_backtest(data_dir: Path, start: int, with_history: bool = True) -> tuple[pd.DataFrame, int]:
    """Odohrané zápasy sezóny, pred nimi predošlá sezóna (ako v apke). --start sa počíta v rámci vybranej sezóny."""
    df = nm.load_data(data_dir)
    if "status" in df.columns:
        df = df[df.status == "full_time"].reset_index(drop=True)
    hist = nm.load_history(data_dir) if with_history else None
    if hist is None:
        return df, start
    return pd.concat([hist, df], ignore_index=True), len(hist) + start


def _print_report(res: pd.DataFrame, markets, scopes, baseline="baseline") -> str:
    s = summarize(res, baseline=baseline)
    lines = []
    for (mk, sc), g in s.groupby(["market", "scope"]):
        lines.append(f"\n=== {mk} / {sc} ===  (log-loss, nižšie = lepšie; rozdiel < 0 = lepšie než priemer ligy)")
        g = g.sort_values("logloss")
        lines.append(g[["variant", "n_zapasov", "logloss", "brier", "rozdiel_vs_zaklad",
                        "ci90_lo", "ci90_hi", "vyznamne_lepsi"]].round(4).to_string(index=False))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Niké liga walk-forward backtest")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("backtest")
    b.add_argument("data_dir")
    b.add_argument("--markets", default="fouls,shots_on_target")
    b.add_argument("--scope", default="total", help="total | home | away | all")
    b.add_argument("--start", type=int, default=50, help="od ktorého zápasu sa predikuje")
    b.add_argument("--no-history", action="store_true", help="bez predošlej sezóny")
    b.add_argument("--variants", default=",".join(DEFAULT_VARIANTS))
    b.add_argument("--calib", action="store_true", help="vypíš kalibračné tabuľky")
    b.add_argument("--out", default="", help="uloží report do súboru")
    x = sub.add_parser("backtest-1x2")
    x.add_argument("data_dir")
    x.add_argument("--markets", default="fouls,shots_on_target,corners,yellow_cards")
    x.add_argument("--start", type=int, default=50)
    x.add_argument("--draw-scales", default="1.0")
    x.add_argument("--no-history", action="store_true", help="bez predošlej sezóny")
    a = sub.add_parser("audit-tips")
    a.add_argument("data_dir")
    args = ap.parse_args(argv)

    if args.cmd == "audit-tips":
        audit_tips(Path(args.data_dir)); return
    if args.cmd == "backtest-1x2":
        df, start = _load_for_backtest(Path(args.data_dir), args.start, not args.no_history)
        markets = [m for m in args.markets.split(",") if m]
        ds = tuple(float(x) for x in args.draw_scales.split(","))
        res = run_backtest_1x2(df, markets, start=start, draw_scales=ds)
        print(summarize_1x2(res).sort_values(["market", "logloss"]).round(4).to_string(index=False))
        for mk in markets:
            print(f"\nKalibrácia nb / {mk}:"); print(calibration_1x2(res, "nb", mk).to_string())
        return
    if args.cmd != "backtest":
        ap.print_help(); return

    df, start = _load_for_backtest(Path(args.data_dir), args.start, not args.no_history)
    markets = [m for m in args.markets.split(",") if m]
    scopes = list(SCOPES) if args.scope == "all" else [args.scope]
    variants = [v for v in args.variants.split(",") if v]
    run_variants = [v for v in variants if v != "eb_platt"]
    if "eb_platt" in variants and "eb" not in run_variants:
        run_variants.append("eb")
    res = run_backtest(df, markets, scopes, run_variants, start=start)
    if "eb_platt" in variants:
        res = apply_platt(res)
    keep = [v for v in variants]
    if "baseline" not in keep:
        keep.append("baseline")
    res = res[res.variant.isin(keep)]
    base_name = "baseline_cs" if "baseline_cs" in variants else "baseline"
    report = (f"Zápasov v dátach: {len(df)}, predikuje sa od {start}. "
              f"Základ = {'priemer aktuálnej sezóny' if base_name == 'baseline_cs' else 'priemer ligy (všetky zápasy)'}.\n")
    report += _print_report(res, markets, scopes, base_name)
    if args.calib:
        for mk in markets:
            for v in [x for x in variants if x != "baseline"]:
                report += f"\n\nKalibrácia {mk} / {v} / total:\n{calibration_table(res, v, mk).to_string()}"
    print(report)
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
