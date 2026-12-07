"""Podklady pre prehľad „Spätný test líg“: test všetkých šiestich trhov a vyhodnotené tipy.

Dáta len číta, nič v projekte nemení. Výstup: 7 súborov CSV v _build/prehlad_testu/.

    python -m tools.prehlad_testu           # asi 10 minút (8 procesov)

Test: každý zápas sa predikuje len zo zápasov zo skorších dní a porovná sa s priemerom ligy
(log-loss). Neporovnáva sa s kurzami kancelárií. Aktuálna sezóna má k dispozícii aj predošlú,
predošlá začína od 61. zápasu bez histórie.
"""
from __future__ import annotations

import logging
import warnings
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import config
import model.core as nm
from common.seasons import CURRENT_SEASON, PROJECT_ROOT, code_from_start_year, label, league_dir, start_year
from leagues import LEAGUES
from model.backtest import SCOPES, _loss, lines_around, p_over, raw_r
from model.extra import MIN_MATCHES, _prepare, _to_current_level

OUT = PROJECT_ROOT / "_build" / "prehlad_testu"
PREVIOUS_SEASON = code_from_start_year(start_year(CURRENT_SEASON) - 1)
SKIP_PREVIOUS = 60
MARKET_NAMES = {**config.MARKET_LABELS, **config.EXTRA_MARKET_LABELS, "corners": "Rohy"}
SCOPE_NAMES = {"total": "Spolu", "home": "Domáci", "away": "Hostia", "1x2": "1X2"}
GROUP_NAMES = {"recommend": "Odporúčané", "watch": "Value"}


def run(job: tuple[str, str]) -> list[tuple]:
    """Riadky (liga, sezóna, zápas, trh, typ, chyba modelu, chyba priemeru ligy)."""
    key, season = job
    warnings.filterwarnings("ignore")
    logging.disable(logging.CRITICAL)
    data_dir = league_dir(key, season)
    if not (data_dir / "matches.csv").exists():
        return []
    cur = nm.load_data(data_dir)
    cur = cur[cur["status"] == "full_time"].reset_index(drop=True)
    hist = nm.load_history(data_dir) if season == CURRENT_SEASON else None
    start = MIN_MATCHES if season == CURRENT_SEASON else SKIP_PREVIOUS
    markets = {**config.MARKETS, **config.EXTRA_MARKETS}
    extra = {m: (_prepare(cur, c), _prepare(hist, c)) for m, c in config.EXTRA_MARKETS.items()}
    rows = []
    for i in range(start, len(cur)):
        r = cur.iloc[i]
        before = cur["date"].dt.normalize() < r["date"].normalize()
        for market, cols in markets.items():
            h, a, t = cols["home_col"], cols["away_col"], cols["total_col"]
            data, old = extra[market] if market in extra else (cur, hist)
            if data is None or h not in data.columns:
                continue
            hv, av = (pd.to_numeric(data.iloc[i][c], errors="coerce") for c in (h, a))
            sub = data[before]
            if pd.isna(hv) or pd.isna(av) or sub[t].notna().sum() < MIN_MATCHES:
                continue
            if old is not None and market in config.EXTRA_LEVEL_K:
                old = _to_current_level(old, sub, cols, config.EXTRA_LEVEL_K[market])
            home, away = r.home_team, r.away_team
            h2h = sub[((sub.home_team == home) & (sub.away_team == away))
                      | ((sub.home_team == away) & (sub.away_team == home))]
            referee = r.get("referee") if isinstance(r.get("referee"), str) else None
            res = nm._predict_market(
                market, cols, sub, home, away, referee, 1.0, 1.0,
                sub[sub.home_team == home], sub[sub.away_team == away], h2h,
                current_season=nm.detect_current_season(sub),
                model_data=sub if old is None else pd.concat([old, sub], ignore_index=True))
            actual = {"home": hv, "away": av, "total": hv + av}
            for scope in SCOPES:
                values = pd.to_numeric(sub[{"home": h, "away": a, "total": t}[scope]], errors="coerce").dropna()
                mean, r_nb = values.mean(), raw_r(values)
                ou = res["over_under_blended" if scope == "total" else f"over_under_{scope}_blended"]
                model, base = [], []
                for line in lines_around(mean):
                    p = ou.get(f"O{line}")
                    if p is None:
                        continue
                    y = float(actual[scope] > line)
                    model.append(_loss(p, y))
                    base.append(_loss(p_over(mean, r_nb, line), y))
                if model:
                    rows.append((key, season, i, market, scope, np.mean(model), np.mean(base)))
            x12 = res.get(config.X1X2_KEYS[market])
            if x12:
                hh, aa = (pd.to_numeric(sub[c], errors="coerce") for c in (h, a))
                ok = hh.notna() & aa.notna()
                count = {"1": (hh[ok] > aa[ok]).sum() + 1, "X": (hh[ok] == aa[ok]).sum() + 1,
                         "2": (hh[ok] < aa[ok]).sum() + 1}
                y = "1" if hv > av else ("X" if hv == av else "2")
                rows.append((key, season, i, market, "1x2", -np.log(max(x12[y], 1e-4)),
                             -np.log(count[y] / sum(count.values()))))
    return rows


def summarize(d: pd.DataFrame, keys: list[str], rng) -> pd.DataFrame:
    """Zlepšenie v % oproti priemeru ligy a 90 % interval (bootstrap po zápasoch)."""
    by_match = d.groupby(keys + [c for c in ("sezona", "i") if c not in keys])[["diff", "zaklad"]].mean()
    out = []
    for key, x in by_match.groupby(level=keys):
        v, base = x["diff"].to_numpy(), x["zaklad"].mean()
        lo, hi = np.percentile(rng.choice(v, (4000, len(v))).mean(1), [5, 95])
        out.append({**dict(zip(keys, key)),
                    "zlepsenie": round(v.mean() / base * 100, 2),
                    "od": round(lo / base * 100, 2), "do": round(hi / base * 100, 2), "zapasov": len(v),
                    "vysledok": "lepší" if lo > 0 else ("horší" if hi < 0 else "neisté")})
    return pd.DataFrame(out)


def labelled(df: pd.DataFrame) -> pd.DataFrame:
    names = {"liga": {lg.key: lg.name for lg in LEAGUES}, "trh": MARKET_NAMES, "typ": SCOPE_NAMES,
             "sezona": {s: label(s) for s in (PREVIOUS_SEASON, CURRENT_SEASON)}}
    return df.assign(**{c: df[c].map(m) for c, m in names.items() if c in df.columns})


def settled_tips() -> pd.DataFrame:
    frames = []
    for lg in LEAGUES:
        path = lg.data_dir(CURRENT_SEASON) / "tips.csv"
        if path.exists():
            frames.append(pd.read_csv(path).assign(liga=lg.key))
    tips = pd.concat(frames, ignore_index=True)
    tips = tips[tips.status.isin(["won", "lost"])]
    return tips.assign(rec=tips.recommendation.fillna("recommend").map(GROUP_NAMES),
                       won=(tips.status == "won").astype(int), trh=tips.market)


def tip_table(tips: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    g = tips.groupby(keys).agg(tipov=("won", "size"), uspesnost=("won", "mean"), model=("model_prob", "mean"),
                               kurz=("bm_odds", "mean"), zisk=("profit", "sum"), vklad=("stake", "sum")).reset_index()
    g["vynos"] = (g.zisk / g.vklad * 100).round(1)
    g[["uspesnost", "model"]] = (g[["uspesnost", "model"]] * 100).round(1)
    g[["kurz", "zisk"]] = g[["kurz", "zisk"]].round(2)
    return labelled(g.drop(columns="vklad"))


def tip_period(tips: pd.DataFrame, today: pd.Timestamp) -> pd.DataFrame:
    dates = pd.to_datetime(tips.match_date.str[:10])
    day = "{0.day}. {0.month}. {0.year}".format
    without = [lg.name for lg in LEAGUES if lg.key not in set(tips.liga)]
    return pd.DataFrame([{"od": day(dates.min()), "do": day(dates.max()), "tipov": len(tips),
                          "zapasov": tips.match_id.nunique(), "bez_tipov": ", ".join(without),
                          "obnovene": day(today)}])


def main() -> None:
    jobs = [(lg.key, s) for lg in LEAGUES for s in (PREVIOUS_SEASON, CURRENT_SEASON)]
    with ProcessPoolExecutor(8) as pool:
        rows = [row for part in pool.map(run, jobs) for row in part]
    d = pd.DataFrame(rows, columns=["liga", "sezona", "i", "trh", "typ", "ll", "zaklad"])
    d["diff"] = d.zaklad - d.ll
    rng = np.random.default_rng(0)
    tips = settled_tips()
    tables = {
        "backtest_liga_trh": labelled(summarize(d, ["liga", "trh"], rng)),
        "backtest_sezony": labelled(summarize(d, ["liga", "trh", "sezona"], rng)),
        "backtest_typ": labelled(summarize(d, ["liga", "trh", "typ"], rng)),
        "tipy_spolu": tip_table(tips, ["rec"]),
        "tipy_trh": tip_table(tips, ["rec", "trh"]),
        "tipy_liga": tip_table(tips, ["rec", "liga"]),
        "tipy_obdobie": tip_period(tips, pd.Timestamp.today()),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_csv(OUT / f"{name}.csv", index=False)
        print(f"{OUT / f'{name}.csv'}: {len(table)} riadkov")
    verdicts = tables["backtest_liga_trh"].vysledok.value_counts().to_dict()
    print(f"\nTest (liga × trh): {verdicts}")
    print(tables["tipy_spolu"].to_string(index=False))
    print(tables["tipy_obdobie"].to_string(index=False))


if __name__ == "__main__":
    main()
