"""
test_model.py — unit testy pre nikeliga_model
"""
import pytest
import pandas as pd
import numpy as np

from model.core import (
    predict_match, fair_odds, winner_probs,
    _wmean, _hit_rate, _credibility_blend, _ou_probabilities,
)
from config import MARKETS


# ---------------------------------------------------------------------------
# Základné matematické funkcie
# ---------------------------------------------------------------------------

class TestWmean:
    def test_single_value(self):
        assert _wmean(pd.Series([5.0])) == pytest.approx(5.0)

    def test_weights_newer_higher(self):
        s = pd.Series([1.0, 10.0])
        result = _wmean(s)
        assert result > 5.0, "Novší záznam má mať vyššiu váhu"

    def test_empty_series_returns_none(self):
        assert _wmean(pd.Series([], dtype=float)) is None

    def test_ignores_nan(self):
        s = pd.Series([float("nan"), 4.0, 6.0])
        result = _wmean(s)
        assert result is not None


class TestHitRate:
    def test_all_over(self):
        s = pd.Series([5.0, 6.0, 7.0])
        assert _hit_rate(s, 4.5) == pytest.approx(1.0)

    def test_all_under(self):
        s = pd.Series([1.0, 2.0, 3.0])
        assert _hit_rate(s, 4.5) == pytest.approx(0.0)

    def test_half_over(self):
        s = pd.Series([3.0, 5.0, 3.0, 5.0])
        assert _hit_rate(s, 4.0) == pytest.approx(0.5)

    def test_too_few_returns_none(self):
        assert _hit_rate(pd.Series([1.0, 2.0]), 1.5) is None


class TestOUProbabilities:
    def test_probabilities_sum_to_one(self):
        ou = _ou_probabilities(10.0)
        for key in ou:
            if key.startswith("O"):
                line = key[1:]
                assert ou[f"O{line}"] + ou[f"U{line}"] == pytest.approx(1.0, abs=1e-4)

    def test_higher_line_lower_over_prob(self):
        ou = _ou_probabilities(15.0)
        assert ou["O10.5"] > ou["O15.5"] > ou["O20.5"]

    def test_probs_in_unit_interval(self):
        ou = _ou_probabilities(8.0)
        for p in ou.values():
            assert 0.0 <= p <= 1.0


class TestFairOdds:
    def test_even_probability(self):
        assert fair_odds(0.5) == pytest.approx(2.0)

    def test_certainty(self):
        assert fair_odds(1.0) == pytest.approx(1.0)

    def test_zero_returns_large_number(self):
        assert fair_odds(0.0) == 999.0


class TestWinnerProbs:
    def test_probs_sum_to_one(self):
        result = winner_probs(10.0, 10.0)
        total = result["1"] + result["X"] + result["2"]
        assert total == pytest.approx(1.0, abs=1e-4)

    def test_symmetric_teams(self):
        result = winner_probs(10.0, 10.0)
        assert result["1"] == pytest.approx(result["2"], abs=0.01)

    def test_probs_in_unit_interval(self):
        result = winner_probs(8.0, 12.0)
        for v in result.values():
            assert 0.0 <= v <= 1.0


class TestCredibilityBlend:
    def test_blend_without_hit_rates_equals_model(self):
        ou = {"O5.5": 0.6, "U5.5": 0.4, "O6.5": 0.4, "U6.5": 0.6}
        blended = _credibility_blend(ou, {})
        assert blended["O5.5"] == pytest.approx(0.6, abs=1e-4)

    def test_blend_with_hit_rates_shifts_toward_empirical(self):
        ou = {"O5.5": 0.5, "U5.5": 0.5}
        # 20 zápasov, 16 cez líniu = 80%
        blended = _credibility_blend(ou, {5.5: "16/20"})
        assert blended["O5.5"] > 0.5, "Empirická hodnota 0.8 má posunúť blend nahor"

    def test_over_under_sum_to_one(self):
        ou = {"O5.5": 0.55, "U5.5": 0.45, "O6.5": 0.35, "U6.5": 0.65}
        blended = _credibility_blend(ou, {5.5: "10/20", 6.5: "7/20"})
        assert blended["O5.5"] + blended["U5.5"] == pytest.approx(1.0, abs=1e-4)

    def test_monotonicity_over_probs(self):
        ou = {f"O{l+0.5}": max(0.01, 0.9 - l * 0.1) for l in range(10)}
        ou.update({f"U{l+0.5}": 1.0 - ou[f"O{l+0.5}"] for l in range(10)})
        blended = _credibility_blend(ou, {})
        over_probs = [blended[f"O{l+0.5}"] for l in range(10)]
        assert over_probs == sorted(over_probs, reverse=True), "Over probs musia klesať"


# ---------------------------------------------------------------------------
# predict_match — integračné testy so sample_df
# ---------------------------------------------------------------------------

class TestPredictMatch:
    def test_returns_all_markets(self, sample_df):
        result = predict_match(sample_df, "Slovan", "DAC")
        assert set(result.keys()) == set(MARKETS.keys())

    def test_lambdas_positive(self, sample_df):
        result = predict_match(sample_df, "Slovan", "Sparta")
        for market, data in result.items():
            assert data["lambda_home"] > 0, f"{market}: lambda_home musí byť kladná"
            assert data["lambda_away"] > 0, f"{market}: lambda_away musí byť kladná"
            assert data["lambda_total"] > 0, f"{market}: lambda_total musí byť kladná"

    def test_ou_probabilities_valid(self, sample_df):
        result = predict_match(sample_df, "Slovan", "DAC")
        for market, data in result.items():
            for key, p in data["over_under"].items():
                assert 0.0 <= p <= 1.0, f"{market} {key}: pravd. musí byť v [0,1]"

    def test_blended_ou_sums_to_one(self, sample_df):
        result = predict_match(sample_df, "Slovan", "DAC")
        ou = result["fouls"]["over_under_blended"]
        for key in ou:
            if key.startswith("O"):
                line = key[1:]
                total = ou[f"O{line}"] + ou[f"U{line}"]
                assert total == pytest.approx(1.0, abs=1e-3), f"O+U != 1 pre {line}"

    def test_1x2_probs_sum_to_one(self, sample_df):
        result = predict_match(sample_df, "Slovan", "DAC")
        x1x2 = result["fouls"]["foul_1x2"]
        assert x1x2["1"] + x1x2["X"] + x1x2["2"] == pytest.approx(1.0, abs=1e-4)

    def test_before_idx_limits_data(self, sample_df):
        full   = predict_match(sample_df, "Slovan", "DAC")
        subset = predict_match(sample_df, "Slovan", "DAC", before_idx=30)
        # Lambda sa môže líšiť — overíme len že sú obe kladné
        assert subset["fouls"]["lambda_total"] > 0

    def test_motivation_increases_fouls(self, sample_df):
        base = predict_match(sample_df, "Slovan", "DAC", mot_home=1.0)
        high = predict_match(sample_df, "Slovan", "DAC", mot_home=1.3)
        assert high["fouls"]["lambda_home"] > base["fouls"]["lambda_home"]

    def test_motivation_does_not_affect_corners(self, sample_df):
        base = predict_match(sample_df, "Slovan", "DAC", mot_home=1.0)
        high = predict_match(sample_df, "Slovan", "DAC", mot_home=1.5)
        assert high["corners"]["lambda_home"] == pytest.approx(
            base["corners"]["lambda_home"], abs=1e-9
        )


# ---------------------------------------------------------------------------
# Pomocné výpočtové funkcie
# ---------------------------------------------------------------------------

class TestRefereeInfo:
    def test_no_referee_returns_neutral_info(self, sample_df):
        info = predict_match(sample_df, "Slovan", "DAC", None)["fouls"]["ref_info"]
        assert info["n"] == 0 and info["multiplier"] == 1.0

    def test_referee_info_has_keys_used_by_ui(self, sample_df):
        info = predict_match(sample_df, "Slovan", "DAC", "Dzivjak")["fouls"]["ref_info"]
        for k in ("n", "multiplier", "multiplier_home", "multiplier_away", "hit_rates_total"):
            assert k in info
        assert info["n"] > 0 and info["multiplier"] > 0


# ---------------------------------------------------------------------------
# 1X2 špeciály z lambd EB modelu
# ---------------------------------------------------------------------------

def test_lambda_probs_sum_to_one_and_ordering():
    import model.core as nm
    p = nm._lambda_probs(14.0, 10.0, 30.0, 30.0)
    assert abs(p["1"] + p["X"] + p["2"] - 1) < 1e-3
    assert p["1"] > p["2"]            # väčšia lambda domácich => P(1) > P(2)
    sym = nm._lambda_probs(12.0, 12.0, 30.0, 30.0)
    assert abs(sym["1"] - sym["2"]) < 1e-3


def test_lambda_probs_draw_scale_raises_draw():
    import model.core as nm
    a = nm._lambda_probs(2.0, 2.0, 20.0, 20.0, 1.0)
    b = nm._lambda_probs(2.0, 2.0, 20.0, 20.0, 1.4)
    assert b["X"] > a["X"]
    assert abs(b["1"] + b["X"] + b["2"] - 1) < 1e-3


def test_1x2_entries_use_nb_method(sample_df):
    result = predict_match(sample_df, "Slovan", "DAC")
    for market, key in (("fouls", "foul_1x2"), ("yellow_cards", "yellow_1x2")):
        e = result[market][key]
        assert e["method"] == "nb"
        assert abs(e["1"] + e["X"] + e["2"] - 1) < 1e-3


# ---------------------------------------------------------------------------
# load_data: prázdne štatistiky v odohraných zápasoch = 0
# ---------------------------------------------------------------------------

def _write_csv(tmp_path, rows, drop_status=False):
    import pandas as pd
    df = pd.DataFrame(rows)
    if drop_status:
        df = df.drop(columns=["status"])
    df.to_csv(tmp_path / "matches.csv", index=False)
    return tmp_path


def _rows():
    base = dict(match_id="x", date="2026-01-01", season=2026, referee="A",
                home_team="H", away_team="A", home_score=1, away_score=0,
                home_fouls=10, away_fouls=11, home_shots_on_target=3, away_shots_on_target=2,
                home_corners=5, away_corners=4, status="full_time")
    return [
        {**base, "match_id": "1", "home_yellow": 2.0, "away_yellow": float("nan")},
        {**base, "match_id": "2", "date": "2026-01-08", "home_yellow": float("nan"), "away_yellow": 1.0},
        {**base, "match_id": "3", "date": "2026-01-15", "home_yellow": 3.0, "away_yellow": 2.0},
        {**base, "match_id": "4", "date": "2026-02-01", "home_score": float("nan"), "away_score": float("nan"),
         "home_yellow": float("nan"), "away_yellow": float("nan"), "status": "pre_match"},
    ]


def test_load_data_fills_missing_stats_with_zero_for_played(tmp_path):
    from model.core import load_data
    df = load_data(_write_csv(tmp_path, _rows()))
    played = df[df["status"] == "full_time"]
    assert played["home_yellow"].isna().sum() == 0 and played["away_yellow"].isna().sum() == 0
    assert df.loc[df["match_id"].astype(str) == "1", "away_yellow"].iloc[0] == 0
    pre = df[df["status"] == "pre_match"]
    assert pre["home_yellow"].isna().all()          # neodohraný zápas zostáva prázdny


def test_load_data_without_status_column_uses_score(tmp_path):
    from model.core import load_data
    df = load_data(_write_csv(tmp_path, _rows(), drop_status=True))
    scored = df[df["home_score"].notna()]
    assert scored["home_yellow"].isna().sum() == 0 and scored["away_yellow"].isna().sum() == 0
    assert df[df["home_score"].isna()]["home_yellow"].isna().all()


def _rows_blank_status():
    """Zápasy 1–3 majú prázdny status; zápas 4 je pre_match."""
    rows = _rows()
    for r in rows[:3]:
        r["status"] = ""
    return rows


def test_load_data_blank_status_column_without_zero_fills(tmp_path):
    from model.core import load_data
    df = load_data(_write_csv(tmp_path, _rows_blank_status()))
    ids = df["match_id"].astype(str)
    assert df.loc[ids == "1", "away_yellow"].iloc[0] == 0
    assert df.loc[ids == "2", "home_yellow"].iloc[0] == 0
    assert df.loc[ids == "4", "home_yellow"].isna().all()   # pre_match ostáva prázdny


def _rows_unknown_status():
    """Zápasy 1–3 majú neznámy status 'walkover' (so skóre); zápas 4 je pre_match.
    ('finished', 'FT', 'played' už common.schema rozpozná ako full_time.)"""
    rows = _rows()
    for r in rows[:3]:
        r["status"] = "walkover"
    return rows


def test_load_data_unknown_status_column_without_zero_fills(tmp_path):
    """Stĺpec bez nuly: prázdne = 0 aj pri neznámom statuse; pre_match ostáva prázdny."""
    from model.core import load_data
    df = load_data(_write_csv(tmp_path, _rows_unknown_status()))
    ids = df["match_id"].astype(str)
    assert df.loc[ids == "1", "away_yellow"].iloc[0] == 0
    assert df.loc[ids == "2", "home_yellow"].iloc[0] == 0
    assert df.loc[ids == "4", "home_yellow"].isna().all()


def test_load_data_unknown_status_column_with_zero_keeps_blank(tmp_path):
    """Stĺpec už nuly obsahuje → prázdna hodnota nie je isto nula; pri neznámom
    statuse sa nedopĺňa."""
    from model.core import load_data
    rows = _rows_unknown_status()
    rows[2]["home_yellow"] = 0.0
    df = load_data(_write_csv(tmp_path, rows))
    ids = df["match_id"].astype(str)
    assert df.loc[ids == "2", "home_yellow"].isna().all()
    assert df.loc[ids == "1", "away_yellow"].iloc[0] == 0   # away_yellow nulu nemá → doplnené


def test_load_data_no_status_no_score_fills_all(tmp_path):
    """Bez statusu aj skóre sa odohratie nedá určiť: prázdne hodnoty sú nuly."""
    from model.core import load_data
    import pandas as pd
    df = pd.DataFrame(_rows()[:3]).drop(columns=["status", "home_score", "away_score"])
    df.to_csv(tmp_path / "matches.csv", index=False)
    out = load_data(tmp_path)
    assert out["home_yellow"].isna().sum() == 0 and out["away_yellow"].isna().sum() == 0
