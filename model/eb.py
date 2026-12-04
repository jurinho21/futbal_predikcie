"""
Zmršťovací (empirický Bayes) engine pre bočné trhy.

Prečo: tímové priemery z ~15 zápasov sú šumové. Model preto:
  * počíta multiplikatívne faktory tímu (čo tím produkuje) a súpera (čo proti nemu súperi produkujú),
  * každý faktor zmrští k priemeru ligy podľa spoľahlivosti  rel = n·ICC / (1 + (n-1)·ICC),
    kde ICC je podiel rozptylu vysvetlený identitou tímu (odhad z dát, s priorom z config.py),
  * rozhodcu zmrští rovnakým spôsobom (málo zápasov na rozhodcu => malý vplyv),
  * disperziu (NB parameter r) odhaduje z rezíduí modelu, nie z hrubého rozptylu zápasov.

Žiadne H2H: pri 2-4 vzájomných zápasoch ide o šum (v backtestoch nepomáhalo).

Verejné API: eb_predict(subset, home, away, referee, market, h_col, a_col, ...) -> dict
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

import config as cfg

logger = logging.getLogger(__name__)

_R_MIN, _R_MAX = 2.0, 400.0


def _num(s) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def _norm(name: Optional[str]) -> str:
    if not isinstance(name, str):   # NaN / None = neznámy rozhodca
        return ""
    return name.split(",")[0].strip().lower()


_DERBIES = {frozenset(pair) for pair in cfg.DERBIES}


def is_derby(home: str, away: str) -> bool:
    return frozenset((home, away)) in _DERBIES


# ---------------------------------------------------------------------------
# ICC (podiel rozptylu vysvetlený skupinou) — momentový ANOVA odhad
# ---------------------------------------------------------------------------

def icc_estimate(values: pd.Series, groups: pd.Series) -> Optional[float]:
    d = pd.DataFrame({"v": pd.to_numeric(values, errors="coerce").values,
                      "g": groups.values}).dropna()
    n, k = len(d), d["g"].nunique()
    if k < 2 or n - k < 5:
        return None
    gb = d.groupby("g")["v"]
    sizes, means, grand = gb.size(), gb.mean(), d["v"].mean()
    msb = float(((means - grand) ** 2 * sizes).sum() / (k - 1))
    msw = float(((d["v"] - gb.transform("mean")) ** 2).sum() / (n - k))
    n0 = (n - float((sizes ** 2).sum()) / n) / (k - 1)
    denom = msb + (n0 - 1) * msw
    if denom <= 0:
        return None
    return max(0.0, (msb - msw) / denom)


def _blend_icc(est: Optional[float], n: int, prior: float) -> float:
    if est is None:
        return prior
    w = n / (n + cfg.EB_ICC_PRIOR_STRENGTH)
    return float(min(0.4, max(0.0, w * est + (1 - w) * prior)))


def _reliability(n_eff: float, icc: float) -> float:
    if n_eff <= 0 or icc <= 0:
        return 0.0
    return n_eff * icc / (1.0 + (n_eff - 1.0) * icc)


# ---------------------------------------------------------------------------
# FIT
# ---------------------------------------------------------------------------

@dataclass
class EBFit:
    """Natrénovaný model pre jeden pár stĺpcov (home, away) na danej podmnožine zápasov."""
    league_h: float
    league_a: float
    fc: dict = field(default_factory=dict)     # tím -> faktor "produkuje"
    fr: dict = field(default_factory=dict)     # tím -> faktor "pripúšťa"
    ref_mult: dict = field(default_factory=dict)   # normalizovaný rozhodca -> (mult, n)
    icc: dict = field(default_factory=dict)
    r_total: Optional[float] = None
    r_home: Optional[float] = None
    r_away: Optional[float] = None
    n_matches: int = 0

    def lambdas(self, home: str, away: str, referee: Optional[str] = None):
        m, n = self.referee_mult(referee)
        lh = self.league_h * self.fc.get(home, 1.0) * self.fr.get(away, 1.0) * m
        la = self.league_a * self.fc.get(away, 1.0) * self.fr.get(home, 1.0) * m
        return lh, la, m, n

    def referee_mult(self, referee: Optional[str]):
        key = _norm(referee)
        if not key:
            return 1.0, 0
        if key in self.ref_mult:
            return self.ref_mult[key]
        # voľná zhoda (napr. meno s titulom) len ak je jednoznačná
        hits = [k for k in self.ref_mult if key in k or k in key]
        if len(hits) == 1:
            return self.ref_mult[hits[0]]
        return 1.0, 0


def fit_eb(subset: pd.DataFrame, h_col: str, a_col: str, market: str,
           decay: Optional[float] = None, current_season: Optional[int] = None) -> EBFit:
    sub = subset.reset_index(drop=True)
    hv, av = _num(sub[h_col]), _num(sub[a_col])
    ok = hv.notna() & av.notna()
    sub, hv, av = sub[ok].reset_index(drop=True), hv[ok].reset_index(drop=True), av[ok].reset_index(drop=True)
    n_match = len(sub)
    if decay is None:
        decay = cfg.EB_DECAY.get(market, cfg.EB_DECAY_DEFAULT)
    prior = cfg.EB_ICC_PRIORS.get(market, cfg.EB_ICC_PRIORS["_default"])

    # sezónna váha (staršie sezóny menej) — platí aj pre ligový priemer, lebo nová sezóna
    # môže mať iné úrovne (napr. viac striel), ktoré by dlhodobý priemer podhodnotil
    if "season" in sub.columns and sub["season"].nunique() > 1:
        cs = current_season if current_season is not None else _num(sub["season"]).max()
        sw = np.where(_num(sub["season"]) == cs, 1.0, cfg.EB_OLD_SEASON_W)
    else:
        sw = np.ones(n_match)
    if n_match:
        league_h = float(np.average(hv.values, weights=sw)) or 1.0
        league_a = float(np.average(av.values, weights=sw)) or 1.0
    else:
        league_h = league_a = 1.0

    # voči čomu sa porovnávajú jednotlivé zápasy (základ pomerov tímov a rozhodcov)
    base_h, base_a = np.full(n_match, league_h), np.full(n_match, league_a)
    level_k = cfg.EB_LEVEL_K.get(market)
    if level_k is not None and "season" in sub.columns and sub["season"].nunique() > 1:
        cs = current_season if current_season is not None else _num(sub["season"]).max()
        cur = (_num(sub["season"]) == cs).values
        old_h, old_a = float(hv[~cur].mean()), float(av[~cur].mean())
        n_cur = int(cur.sum())
        league_h = (n_cur * float(hv[cur].mean()) + level_k * old_h) / (n_cur + level_k) if n_cur else old_h
        league_a = (n_cur * float(av[cur].mean()) + level_k * old_a) / (n_cur + level_k) if n_cur else old_a
        base_h, base_a = np.where(cur, league_h, old_h), np.where(cur, league_a, old_a)

    idx = np.arange(n_match)
    H = pd.DataFrame({"team": sub["home_team"], "opp": sub["away_team"], "i": idx, "sw": sw,
                      "r_c": hv / base_h, "r_r": av / base_a})
    A = pd.DataFrame({"team": sub["away_team"], "opp": sub["home_team"], "i": idx, "sw": sw,
                      "r_c": av / base_a, "r_r": hv / base_h})
    L = pd.concat([H, A]).sort_values("i", kind="stable").reset_index(drop=True)
    rank_from_end = L.groupby("team").cumcount(ascending=False)
    L["w"] = np.exp(-decay * rank_from_end.values) * L["sw"].values
    L["w2"] = L["w"] ** 2

    # ICC odhady
    ref_ratio = (hv + av) / (base_h + base_a)
    icc_c = _blend_icc(icc_estimate(L["r_c"], L["team"]), len(L), prior["commit"])
    icc_r = _blend_icc(icc_estimate(L["r_r"], L["team"]), len(L), prior["receive"])
    ref_series = sub["referee"].map(_norm) if "referee" in sub.columns else pd.Series([""] * n_match)
    has_ref = ref_series != ""
    icc_ref = _blend_icc(icc_estimate(ref_ratio[has_ref], ref_series[has_ref]) if has_ref.any() else None,
                         int(has_ref.sum()), prior["referee"])

    fit = EBFit(league_h=league_h, league_a=league_a, n_matches=n_match,
                icc={"commit": icc_c, "receive": icc_r, "referee": icc_ref})

    g = L.groupby("team")
    sw_, sw2_ = g["w"].sum(), g["w2"].sum()
    n_eff = (sw_ ** 2 / sw2_).replace([np.inf, -np.inf], 0).fillna(0)
    m_c = (L["w"] * L["r_c"]).groupby(L["team"]).sum() / sw_
    m_r = (L["w"] * L["r_r"]).groupby(L["team"]).sum() / sw_
    for t in sw_.index:
        fit.fc[t] = 1.0 + _reliability(float(n_eff[t]), icc_c) * (float(m_c[t]) - 1.0)
        fit.fr[t] = 1.0 + _reliability(float(n_eff[t]), icc_r) * (float(m_r[t]) - 1.0)

    # rozhodca: (zmrštený multiplikátor, počet zápasov)
    if has_ref.any():
        rr = pd.DataFrame({"ref": ref_series[has_ref], "x": ref_ratio[has_ref]})
        for name, grp in rr.groupby("ref"):
            n = len(grp)
            rel = _reliability(n, icc_ref)
            fit.ref_mult[name] = (1.0 + rel * (float(grp["x"].mean()) - 1.0), n)

    _fit_dispersion(fit, sub, hv, av, ref_series)
    return fit


def _fitted_arrays(fit: EBFit, sub: pd.DataFrame, ref_series: pd.Series):
    mult = ref_series.map(lambda k: fit.ref_mult.get(k, (1.0, 0))[0] if k else 1.0).values
    lh = fit.league_h * sub["home_team"].map(lambda t: fit.fc.get(t, 1.0)).values * \
        sub["away_team"].map(lambda t: fit.fr.get(t, 1.0)).values * mult
    la = fit.league_a * sub["away_team"].map(lambda t: fit.fc.get(t, 1.0)).values * \
        sub["home_team"].map(lambda t: fit.fr.get(t, 1.0)).values * mult
    return lh, la


def _nb_r_from_residuals(y: np.ndarray, lam: np.ndarray, dof_loss: float) -> Optional[float]:
    """r z Var(y) = λ + λ²/r na rezíduách (s korekciou za stratu stupňov voľnosti)."""
    n = len(y)
    if n < 25:
        return None
    infl = n / max(n - dof_loss, 1.0)
    num = float(np.sum(lam ** 2))
    den = float(np.sum(((y - lam) ** 2) * infl - lam))
    if den <= 0:
        return None  # podrozptýlené voči Poissonu -> použije sa Poisson
    return float(min(_R_MAX, max(_R_MIN, num / den)))


def _fit_dispersion(fit: EBFit, sub, hv, av, ref_series):
    lh, la = _fitted_arrays(fit, sub, ref_series)
    k_eff = 2.0 * sum(_reliability(max(1.0, 2 * fit.n_matches / max(len(fit.fc), 1)), fit.icc["commit"]) for _ in fit.fc)
    fit.r_home = _nb_r_from_residuals(hv.values, lh, k_eff / 2)
    fit.r_away = _nb_r_from_residuals(av.values, la, k_eff / 2)
    fit.r_total = _nb_r_from_residuals((hv + av).values, lh + la, k_eff)
    fit._fitted = (lh, la)


# ---------------------------------------------------------------------------
# POMOCNÉ PRE ODVODENÉ TRHY
# ---------------------------------------------------------------------------

def _clean(subset: pd.DataFrame, cols) -> pd.DataFrame:
    """Riadky bez chýbajúcich hodnôt v daných stĺpcoch (reset indexu)."""
    sub = subset.reset_index(drop=True)
    ok = pd.Series(True, index=sub.index)
    for c in cols:
        ok &= _num(sub[c]).notna()
    return sub[ok].reset_index(drop=True)


def _ref_series(sub: pd.DataFrame) -> pd.Series:
    return sub["referee"].map(_norm) if "referee" in sub.columns else pd.Series([""] * len(sub))


def _dispersion(sub, h_col, a_col, fh, fa, dof):
    hv, av = _num(sub[h_col]).values, _num(sub[a_col]).values
    return (_nb_r_from_residuals(hv + av, fh + fa, 2 * dof),
            _nb_r_from_residuals(hv, fh, dof), _nb_r_from_residuals(av, fa, dof))


def _season_weights(sub: pd.DataFrame, current_season: Optional[int]) -> np.ndarray:
    if "season" in sub.columns and sub["season"].nunique() > 1:
        cs = current_season if current_season is not None else _num(sub["season"]).max()
        return np.where(_num(sub["season"]) == cs, 1.0, cfg.EB_OLD_SEASON_W)
    return np.ones(len(sub))


def _result(lh, la, r, rh, ra, m, n, icc, mode):
    return {"lambda_home": lh, "lambda_away": la, "r_total": r, "r_home": rh, "r_away": ra,
            "ref_mult": m, "ref_n": n, "icc": icc, "mode": mode}


# ---------------------------------------------------------------------------
# STRELY NA BRÁNU
#   direct    : EB priamo na SoT
#   via_shots : celkové strely × podiel na bránu
#   index     : zložený index útoku (SoT, strely a xG spolu) — menej šumu než samotné SoT
# ---------------------------------------------------------------------------

def _share_by_side(sub: pd.DataFrame, sot_h: str, sot_a: str, sh_h: str, sh_a: str):
    d = sub[[sot_h, sot_a, sh_h, sh_a]].apply(pd.to_numeric, errors="coerce").dropna()
    if d.empty or d[sh_h].sum() <= 0 or d[sh_a].sum() <= 0:
        return None
    return float(d[sot_h].sum() / d[sh_h].sum()), float(d[sot_a].sum() / d[sh_a].sum())


def _sot_via_shots(subset, home, away, referee, h_col, a_col, decay, current_season):
    shot_cols = ("home_shots", "away_shots")
    if not all(c in subset.columns for c in shot_cols) or _num(subset[shot_cols[0]]).notna().sum() < 30:
        return None
    sub = _clean(subset, [h_col, a_col, *shot_cols])
    share = _share_by_side(sub, h_col, a_col, *shot_cols)
    if share is None:
        return None
    fit = fit_eb(sub, shot_cols[0], shot_cols[1], "shots", decay, current_season)
    lh, la, m, n = fit.lambdas(home, away, referee)
    fh, fa = _fitted_arrays(fit, sub, _ref_series(sub))
    r, rh, ra = _dispersion(sub, h_col, a_col, fh * share[0], fa * share[1], len(fit.fc))
    return _result(lh * share[0], la * share[1], r, rh, ra, m, n, fit.icc, "via_shots")


def _index_predict(subset, home, away, referee, h_col, a_col, decay, current_season,
                   extra_pairs, include_target, prior_key, mode_name):
    """
    Zložený index: priemer pomerov (hodnota / priemer ligy) cez viac súvisiacich štatistík.
    Menej šumu než samotný cieľový stĺpec. Výsledok sa preškáluje späť na cieľovú štatistiku
    (predpoklad: relatívny efekt na cieľ je rovnaký ako na index).
    """
    series = ([(h_col, a_col)] if include_target else []) + list(extra_pairs)
    if not all(c in subset.columns for pair in series + [(h_col, a_col)] for c in pair):
        return None
    sub = _clean(subset, [c for pair in series + [(h_col, a_col)] for c in pair])
    if len(sub) < 30:
        return None
    sub["home_idx"] = sum(_num(sub[h]) / _num(sub[h]).mean() for h, _ in series) / len(series)
    sub["away_idx"] = sum(_num(sub[a]) / _num(sub[a]).mean() for _, a in series) / len(series)
    fit = fit_eb(sub, "home_idx", "away_idx", prior_key, decay, current_season)
    lh, la, m, n = fit.lambdas(home, away, referee)
    scale_h, scale_a = float(_num(sub[h_col]).mean()), float(_num(sub[a_col]).mean())
    fh, fa = _fitted_arrays(fit, sub, _ref_series(sub))
    r, rh, ra = _dispersion(sub, h_col, a_col, fh * scale_h, fa * scale_a, len(fit.fc))
    return _result(lh * scale_h, la * scale_a, r, rh, ra, m, n, fit.icc, mode_name)


_SHOTS, _XG, _POSS = ("home_shots", "away_shots"), ("home_xg", "away_xg"), ("home_possession", "away_possession")


def _sot_index(subset, home, away, referee, h_col, a_col, decay, current_season):
    return _index_predict(subset, home, away, referee, h_col, a_col, decay, current_season,
                          [_SHOTS, _XG], True, "sot_index", "index")


def _corners_shots_index(subset, home, away, referee, h_col, a_col, decay, current_season):
    return _index_predict(subset, home, away, referee, h_col, a_col, decay, current_season,
                          [_SHOTS], True, "corners_index", "shots_index")


def _corners_index(subset, home, away, referee, h_col, a_col, decay, current_season, with_target=True):
    return _index_predict(subset, home, away, referee, h_col, a_col, decay, current_season,
                          [_SHOTS, _XG, _POSS], with_target,
                          "corners_index" if with_target else "corners_pressure",
                          "index" if with_target else "pressure")


# ---------------------------------------------------------------------------
# ŽLTÉ KARTY
#   direct    : EB priamo na žlté karty
#   via_fouls : očakávané fauly × podiel žltých na faul (podiel strany, rozhodca zmrštený)
#   blend     : priemer oboch
# ---------------------------------------------------------------------------

def _yellow_via_fouls(subset, home, away, referee, h_col, a_col, decay, current_season,
                      f_cols=("home_fouls", "away_fouls")):
    if not all(c in subset.columns for c in f_cols):
        return None
    sub = _clean(subset, [h_col, a_col, *f_cols])
    if len(sub) < 30:
        return None
    sw = _season_weights(sub, current_season)
    fouls = fit_eb(sub, f_cols[0], f_cols[1], "fouls", None, current_season)
    lf_h, lf_a, m_f, n_f = fouls.lambdas(home, away, referee)
    yh, ya = _num(sub[h_col]).values, _num(sub[a_col]).values
    fh_, fa_ = _num(sub[f_cols[0]]).values, _num(sub[f_cols[1]]).values
    q_h = float((yh * sw).sum() / (fh_ * sw).sum())
    q_a = float((ya * sw).sum() / (fa_ * sw).sum())
    # rozhodca: odchýlka podielu žltých na faul od ligového, zmrštená podľa ICC
    ratio = (yh + ya) / np.maximum(fh_ + fa_, 1.0)
    league_ratio = float(np.average(ratio, weights=sw))
    refs = _ref_series(sub)
    has = refs != ""
    prior = cfg.EB_ICC_PRIORS["yellow_per_foul"]["referee"]
    icc_ref = _blend_icc(icc_estimate(pd.Series(ratio / league_ratio)[has.values], refs[has]) if has.any() else None,
                         int(has.sum()), prior)
    ref_mult = {}
    if has.any():
        for name, idx in refs[has].groupby(refs[has]).groups.items():
            rel = _reliability(len(idx), icc_ref)
            ref_mult[name] = 1.0 + rel * (float(np.mean(ratio[list(idx)] / league_ratio)) - 1.0)
    m_r = ref_mult.get(_norm(referee), 1.0)
    lh, la = lf_h * q_h * m_r, lf_a * q_a * m_r
    # in-sample fitted pre disperziu
    fit_f_h, fit_f_a = _fitted_arrays(fouls, sub, refs)
    per_match_m = refs.map(lambda k: ref_mult.get(k, 1.0) if k else 1.0).values
    r, rh, ra = _dispersion(sub, h_col, a_col, fit_f_h * q_h * per_match_m, fit_f_a * q_a * per_match_m,
                            len(fouls.fc) + len(ref_mult) / 4)
    return _result(lh, la, r, rh, ra, m_f * m_r, max(n_f, 0), {**fouls.icc, "yellow_per_foul_ref": icc_ref}, "via_fouls"), \
        (fit_f_h * q_h * per_match_m, fit_f_a * q_a * per_match_m, sub)


def _derby_extra(market: str) -> float:
    """O koľko je v derby viac faulov / žltých kariet (spolu); 0 pri ostatných trhoch."""
    return {"fouls": cfg.DERBY_FOULS, "yellow_cards": cfg.DERBY_YELLOW}.get(market, 0.0)


def _without_derby_effect(subset: pd.DataFrame, h_col: str, a_col: str, extra: float) -> pd.DataFrame:
    """Derby zápasy v dátach zníži o derby príplatok, aby ich nadpriemer neskresľoval faktory tímov a ligy."""
    mask = np.array([is_derby(h, a) for h, a in zip(subset["home_team"], subset["away_team"])], dtype=bool)
    if not mask.any():
        return subset
    out = subset.copy()
    h, a = _num(out[h_col]).astype(float), _num(out[a_col]).astype(float)
    factor = pd.Series(1.0, index=out.index)
    total = h + a
    rows = mask & (total > extra).values
    factor[rows] = (total[rows] - extra) / total[rows]
    out[h_col], out[a_col] = h * factor, a * factor
    return out


def eb_predict(subset: pd.DataFrame, home: str, away: str, referee: Optional[str],
               market: str, h_col: str, a_col: str,
               current_season: Optional[int] = None,
               decay: Optional[float] = None, sot_mode: Optional[str] = None,
               yellow_mode: Optional[str] = None, corners_mode: Optional[str] = None) -> dict:
    """
    Vráti {"lambda_home","lambda_away","r_total","r_home","r_away","ref_mult","ref_n","icc","mode"}.
    shots_on_target: režim cfg.SOT_MODE ('direct' | 'via_shots' | 'index').
    corners:         režim cfg.CORNERS_MODE ('direct' | 'shots_index' | 'index' | 'pressure').
    yellow_cards:    režim cfg.YELLOW_MODE ('direct' | 'via_fouls' | 'blend').
    Ak chýbajú stĺpce pre zvolený režim, použije sa 'direct'.
    """
    sot_mode = sot_mode or getattr(cfg, "SOT_MODE", "direct")
    yellow_mode = yellow_mode or getattr(cfg, "YELLOW_MODE", "direct")
    corners_mode = corners_mode or getattr(cfg, "CORNERS_MODE", "direct")

    if market == "corners" and corners_mode == "shots_index":
        out = _corners_shots_index(subset, home, away, referee, h_col, a_col, decay, current_season)
        if out is not None:
            return out

    if market == "corners" and corners_mode in ("index", "pressure"):
        out = _corners_index(subset, home, away, referee, h_col, a_col, decay, current_season,
                             with_target=(corners_mode == "index"))
        if out is not None:
            return out

    if market == "shots_on_target" and sot_mode in ("via_shots", "index"):
        fn = _sot_via_shots if sot_mode == "via_shots" else _sot_index
        out = fn(subset, home, away, referee, h_col, a_col, decay, current_season)
        if out is not None:
            return out

    if market == "yellow_cards" and yellow_mode in ("via_fouls", "blend"):
        res = _yellow_via_fouls(subset, home, away, referee, h_col, a_col, decay, current_season)
        if res is not None:
            via, (vh, va, vsub) = res
            if yellow_mode == "via_fouls":
                return via
            direct = eb_predict(subset, home, away, referee, market, h_col, a_col,
                                current_season, decay, sot_mode, "direct")
            lh = 0.5 * (via["lambda_home"] + direct["lambda_home"])
            la = 0.5 * (via["lambda_away"] + direct["lambda_away"])
            # disperzia zmesi: z rezíduí priemeru in-sample odhadov oboch modelov
            dfit = fit_eb(vsub, h_col, a_col, market, decay, current_season)
            dh, da = dfit._fitted
            bh, ba = 0.5 * (vh + dh), 0.5 * (va + da)
            r, rh, ra = _dispersion(vsub, h_col, a_col, bh, ba, len(dfit.fc))
            m = 0.5 * (via["ref_mult"] + direct["ref_mult"])
            return _result(lh, la, r, rh, ra, m, max(via["ref_n"], direct["ref_n"]), direct["icc"], "blend")

    extra = _derby_extra(market)
    if extra > 0:
        subset = _without_derby_effect(subset, h_col, a_col, extra)
    fit = fit_eb(subset, h_col, a_col, market, decay, current_season)
    lh, la, m, n = fit.lambdas(home, away, referee)
    if extra > 0 and is_derby(home, away):      # pomerne medzi domácich a hostí
        boost = 1.0 + extra / (lh + la)
        lh, la = lh * boost, la * boost
    return _result(lh, la, fit.r_total, fit.r_home, fit.r_away, m, n, fit.icc, "direct")
