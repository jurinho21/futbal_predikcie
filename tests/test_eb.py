"""test_eb.py — testy zmršťovacieho engine-u a backtestu"""
import numpy as np
import pandas as pd
import pytest

import config as cfg
from model.eb import icc_estimate, fit_eb, eb_predict, _reliability
from model.core import predict_match
import model.backtest as bt


def _synthetic(n_teams=8, n_matches=200, team_sd=0.0, seed=1):
    rng = np.random.default_rng(seed)
    teams = [f"T{i}" for i in range(n_teams)]
    eff = {t: np.exp(rng.normal(0, team_sd)) for t in teams}
    rows = []
    for i in range(n_matches):
        h, a = rng.choice(teams, 2, replace=False)
        rows.append({"date": pd.Timestamp("2025-08-01") + pd.Timedelta(days=i), "home_team": h, "away_team": a,
                     "referee": f"R{i % 4}",
                     "home_fouls": rng.poisson(12 * eff[h]), "away_fouls": rng.poisson(13 * eff[a]),
                     "home_shots_on_target": rng.poisson(4), "away_shots_on_target": rng.poisson(4),
                     "home_shots": rng.poisson(12), "away_shots": rng.poisson(12),
                     "home_xg": rng.gamma(4, 0.35), "away_xg": rng.gamma(4, 0.3),
                     "home_corners": rng.poisson(5), "away_corners": rng.poisson(5),
                     "home_yellow": rng.poisson(2), "away_yellow": rng.poisson(2)})
    return pd.DataFrame(rows)


class TestIcc:
    def test_no_group_effect_is_near_zero(self):
        rng = np.random.default_rng(0)
        g = pd.Series(rng.integers(0, 10, 500)); v = pd.Series(rng.normal(0, 1, 500))
        assert icc_estimate(v, g) < 0.05

    def test_strong_group_effect_detected(self):
        rng = np.random.default_rng(0)
        g = pd.Series(rng.integers(0, 10, 500)); v = pd.Series(g.values * 1.0 + rng.normal(0, 1, 500))
        assert icc_estimate(v, g) > 0.5

    def test_too_few_groups_returns_none(self):
        assert icc_estimate(pd.Series([1.0, 2, 3]), pd.Series(["a", "a", "a"])) is None


class TestReliability:
    def test_bounds_and_monotonic(self):
        assert _reliability(0, 0.1) == 0.0
        assert _reliability(10, 0.0) == 0.0
        assert 0 < _reliability(5, 0.1) < _reliability(50, 0.1) < 1

class TestFit:
    def test_mean_lambda_matches_league_when_no_effects(self):
        df = _synthetic(team_sd=0.0)
        fit = fit_eb(df, "home_fouls", "away_fouls", "fouls")
        lh, la, m, _ = fit.lambdas("T0", "T1", None)
        assert lh == pytest.approx(df.home_fouls.mean(), rel=0.12)
        assert la == pytest.approx(df.away_fouls.mean(), rel=0.12)
        assert m == 1.0

    def test_factors_are_shrunk_not_raw(self):
        df = _synthetic(team_sd=0.25)
        fit = fit_eb(df, "home_fouls", "away_fouls", "fouls")
        # faktor je medzi 1 a surovým pomerom (zmrštenie k priemeru)
        raw = pd.concat([df[df.home_team == "T0"].home_fouls / df.home_fouls.mean(),
                         df[df.away_team == "T0"].away_fouls / df.away_fouls.mean()]).mean()
        f = fit.fc["T0"]
        assert min(1.0, raw) - 0.05 <= f <= max(1.0, raw) + 0.05
        assert abs(f - 1.0) <= abs(raw - 1.0) + 0.05

    def test_unknown_team_and_referee_are_neutral(self):
        df = _synthetic()
        fit = fit_eb(df, "home_fouls", "away_fouls", "fouls")
        lh, la, m, n = fit.lambdas("Neznamy1", "Neznamy2", "Neznamy rozhodca")
        assert m == 1.0 and n == 0
        assert lh == pytest.approx(fit.league_h) and la == pytest.approx(fit.league_a)

    def test_referee_effect_is_shrunk(self):
        df = _synthetic()
        df.loc[df.referee == "R0", ["home_fouls", "away_fouls"]] *= 2  # extrémny rozhodca
        fit = fit_eb(df, "home_fouls", "away_fouls", "fouls")
        mult, n = fit.ref_mult["r0"]
        assert 1.0 < mult < 1.9 and n > 20

    def test_dispersion_is_finite_or_none(self):
        df = _synthetic()
        fit = fit_eb(df, "home_fouls", "away_fouls", "fouls")
        for r in (fit.r_total, fit.r_home, fit.r_away):
            assert r is None or (np.isfinite(r) and r >= 2.0)


class TestEbPredict:
    def test_sot_via_shots_and_direct_both_work(self):
        df = _synthetic()
        for mode in ("via_shots", "direct"):
            e = eb_predict(df, "T0", "T1", "R1", "shots_on_target",
                           "home_shots_on_target", "away_shots_on_target", sot_mode=mode)
            assert e["lambda_home"] > 0 and e["lambda_away"] > 0
        assert eb_predict(df, "T0", "T1", "R1", "shots_on_target", "home_shots_on_target",
                          "away_shots_on_target", sot_mode="via_shots")["mode"] == "via_shots"

    def test_via_shots_falls_back_without_shots_columns(self):
        df = _synthetic().drop(columns=["home_shots", "away_shots"])
        e = eb_predict(df, "T0", "T1", None, "shots_on_target", "home_shots_on_target",
                       "away_shots_on_target", sot_mode="via_shots")
        assert e["mode"] == "direct"


class TestDerivedModes:
    def test_sot_index_mode_and_fallback(self):
        df = _synthetic()
        e = eb_predict(df, "T0", "T1", "R1", "shots_on_target", "home_shots_on_target",
                       "away_shots_on_target", sot_mode="index")
        assert e["mode"] == "index" and e["lambda_home"] > 0 and e["lambda_away"] > 0
        no_xg = df.drop(columns=["home_xg", "away_xg"])
        e2 = eb_predict(no_xg, "T0", "T1", "R1", "shots_on_target", "home_shots_on_target",
                        "away_shots_on_target", sot_mode="index")
        assert e2["mode"] == "direct"

    def test_corners_modes_and_fallback(self):
        df = _synthetic()
        df["home_possession"] = 50.0; df["away_possession"] = 50.0
        args = (df, "T0", "T1", "R1", "corners", "home_corners", "away_corners")
        assert eb_predict(*args, corners_mode="direct")["mode"] == "direct"
        assert eb_predict(*args, corners_mode="index")["mode"] == "index"
        assert eb_predict(*args, corners_mode="pressure")["mode"] == "pressure"
        no_poss = df.drop(columns=["home_possession", "away_possession"])
        args2 = (no_poss, "T0", "T1", "R1", "corners", "home_corners", "away_corners")
        assert eb_predict(*args2, corners_mode="index")["mode"] == "direct"

    def test_yellow_modes(self):
        df = _synthetic()
        args = (df, "T0", "T1", "R1", "yellow_cards", "home_yellow", "away_yellow")
        via = eb_predict(*args, yellow_mode="via_fouls")
        direct = eb_predict(*args, yellow_mode="direct")
        blend = eb_predict(*args, yellow_mode="blend")
        assert via["mode"] == "via_fouls" and direct["mode"] == "direct" and blend["mode"] == "blend"
        assert blend["lambda_home"] == pytest.approx(0.5 * (via["lambda_home"] + direct["lambda_home"]))
        assert min(via["lambda_home"], via["lambda_away"]) > 0

    def test_yellow_via_fouls_falls_back_without_fouls(self):
        df = _synthetic().drop(columns=["home_fouls", "away_fouls"])
        e = eb_predict(df, "T0", "T1", "R1", "yellow_cards", "home_yellow", "away_yellow",
                       yellow_mode="via_fouls")
        assert e["mode"] == "direct"


class TestPipeline:
    def test_predict_match_structure_and_probabilities(self, sample_df):
        res = predict_match(sample_df, "Slovan", "DAC", "Dzivjak")
        assert set(res) == set(cfg.MARKETS)
        for mk, d in res.items():
            for k, p in d["over_under"].items():
                assert 0.0 <= p <= 1.0
                if k.startswith("O"):
                    assert p + d["over_under"]["U" + k[1:]] == pytest.approx(1.0, abs=1e-3)
            assert d["lambda_total"] == pytest.approx(d["lambda_home"] + d["lambda_away"], abs=0.02)

    def test_motivation_still_scales_fouls_in_eb(self, sample_df):
        base = predict_match(sample_df, "Slovan", "DAC")["fouls"]["lambda_home"]
        mot = predict_match(sample_df, "Slovan", "DAC", mot_home=1.2)["fouls"]["lambda_home"]
        assert mot == pytest.approx(base * 1.2, rel=0.02)


class TestBacktest:
    def test_runs_and_baseline_has_zero_diff(self, sample_df):
        res = bt.run_backtest(sample_df, ["fouls"], ["total"], ["baseline", "eb"], start=30)
        assert set(res.variant) == {"baseline", "eb"}
        assert res.p.between(0, 1).all()
        s = bt.summarize(res, n_boot=50)
        assert s[s.variant == "baseline"].rozdiel_vs_zaklad.iloc[0] == 0.0

    def test_no_lookahead(self, sample_df):
        """Predikcia zápasu i sa nesmie zmeniť, ak zmeníme zápasy PO ňom."""
        i = 40
        changed = sample_df.copy()
        changed.loc[i + 1:, ["home_fouls", "away_fouls"]] = 99
        changed["total_fouls"] = changed.home_fouls + changed.away_fouls
        a = bt.run_backtest(sample_df, ["fouls"], ["total"], ["eb"], start=i)
        b = bt.run_backtest(changed, ["fouls"], ["total"], ["eb"], start=i)
        pa = a[a.i == i].sort_values("line").p.values
        pb = b[b.i == i].sort_values("line").p.values
        assert len(pa) > 0 and np.allclose(pa, pb)

    def test_platt_adds_variant(self, sample_df):
        res = bt.run_backtest(sample_df, ["fouls"], ["total"], ["eb"], start=20)
        out = bt.apply_platt(res, min_matches=10)
        assert "eb_platt" in set(out.variant)


class TestDerbyAndLevel:
    def _two_seasons(self):
        old, new = _synthetic(n_matches=200, seed=1), _synthetic(n_matches=60, seed=2)
        old["season"], new["season"] = 2025, 2026
        for c in ("home_fouls", "away_fouls"):
            new[c] = new[c] + 3
        return pd.concat([old, new], ignore_index=True), new

    def test_level_follows_current_season_for_fouls(self, monkeypatch):
        data, new = self._two_seasons()
        monkeypatch.setattr(cfg, "EB_LEVEL_K", {})
        before = fit_eb(data, "home_fouls", "away_fouls", "fouls", current_season=2026)
        monkeypatch.setattr(cfg, "EB_LEVEL_K", {"fouls": 60})
        after = fit_eb(data, "home_fouls", "away_fouls", "fouls", current_season=2026)
        assert after.league_h > before.league_h
        old = data[data.season == 2025]
        assert after.league_h == pytest.approx((60 * new.home_fouls.mean() + 60 * old.home_fouls.mean()) / 120)

    def test_derby_adds_fouls_only_to_fouls(self, monkeypatch):
        data = _synthetic()
        monkeypatch.setattr("model.eb._DERBIES", set())
        plain = eb_predict(data, "T0", "T1", None, "fouls", "home_fouls", "away_fouls")
        corners = eb_predict(data, "T0", "T1", None, "corners", "home_corners", "away_corners")
        monkeypatch.setattr("model.eb._DERBIES", {frozenset(("T0", "T1"))})
        derby = eb_predict(data, "T1", "T0", None, "fouls", "home_fouls", "away_fouls")
        derby01 = eb_predict(data, "T0", "T1", None, "fouls", "home_fouls", "away_fouls")
        total = lambda e: e["lambda_home"] + e["lambda_away"]
        assert total(derby01) - total(plain) == pytest.approx(cfg.DERBY_FOULS, abs=0.3)
        assert total(derby) > 0
        assert eb_predict(data, "T0", "T1", None, "corners", "home_corners", "away_corners")["lambda_home"] == \
            pytest.approx(corners["lambda_home"])


def test_derby_adds_yellow_cards(monkeypatch):
    data = _synthetic()
    args = (data, "T0", "T1", None, "yellow_cards", "home_yellow", "away_yellow")
    total = lambda e: e["lambda_home"] + e["lambda_away"]
    monkeypatch.setattr("model.eb._DERBIES", set())
    plain = total(eb_predict(*args))
    monkeypatch.setattr("model.eb._DERBIES", {frozenset(("T0", "T1"))})
    assert total(eb_predict(*args)) - plain == pytest.approx(cfg.DERBY_YELLOW, abs=0.2)


def test_corners_shots_index_uses_shots():
    data = _synthetic()
    args = (data, "T0", "T1", None, "corners", "home_corners", "away_corners")
    before = eb_predict(*args, corners_mode="shots_index")
    assert before["mode"] == "shots_index"
    data.loc[data.home_team == "T0", "home_shots"] *= 3
    after = eb_predict(*args, corners_mode="shots_index")
    assert after["lambda_home"] > before["lambda_home"]
    assert eb_predict(*args, corners_mode="direct")["mode"] == "direct"
    assert eb_predict(data.drop(columns=["home_shots", "away_shots"]), *args[1:],
                      corners_mode="shots_index")["mode"] == "direct"
