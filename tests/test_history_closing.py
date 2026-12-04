"""
História predošlej sezóny v modeli, názvy tímov a záverečné kurzy.
"""
import pandas as pd
import pytest

from common.team_names import apply_aliases
from model.core import load_history, predict_match
from model.tips import closing_value, load_tips, parse_other_odds, save_tips, set_closing_odds
from model.policy import estimate_counter_odds
from tools.import_tips import is_closing


def _write(data_dir, season, home):
    data_dir.mkdir()
    pd.DataFrame([{"match_id": f"{season}-1", "season": season, "date": f"{season}-08-01", "home_team": home,
                   "away_team": "Club Brugge", "home_score": 1, "away_score": 0, "home_fouls": 10, "away_fouls": 12,
                   "status": "full_time"}]).to_csv(data_dir / "matches.csv", index=False)


def test_load_history_renames_teams(tmp_path):
    _write(tmp_path / "proleague_2526", 2025, "Royal Sporting Club Anderlecht")
    _write(tmp_path / "proleague_2627", 2026, "RSC Anderlecht")
    hist = load_history(tmp_path / "proleague_2627")
    assert list(hist["home_team"]) == ["RSC Anderlecht"]
    assert load_history(tmp_path / "proleague_2526") is None          # predošlá sezóna neexistuje


def test_aliases_only_for_their_league():
    df = pd.DataFrame({"home_team": ["Cercle Brugge KSV"], "away_team": ["X"]})
    assert apply_aliases(df, "proleague")["home_team"][0] == "Cercle Brugge"
    assert apply_aliases(df, "ligue1")["home_team"][0] == "Cercle Brugge KSV"


def test_history_changes_model_but_not_displayed_stats(sample_df):
    history = sample_df.copy()
    history["home_fouls"] = history["home_fouls"] + 6
    history["away_fouls"] = history["away_fouls"] + 6
    if "season" in sample_df:
        history["season"] = history["season"] - 1
    a = predict_match(sample_df, "Slovan", "Sparta")["fouls"]
    b = predict_match(sample_df, "Slovan", "Sparta", history=history)["fouls"]
    assert b["lambda_total"] > a["lambda_total"]
    for key in ("home_n", "away_n", "hit_rates_home_total", "h2h_matches"):
        assert a[key] == b[key]


def test_closing_value():
    # záverečné 1.90 / 1.90 → férová pravdepodobnosť 50 %, vzatý kurz 2.10 → +5 %
    assert closing_value(2.10, "total", "1.90", "U=1.90") == pytest.approx(0.05)
    assert closing_value(2.10, "total", "1.90", "") is None
    assert closing_value(2.10, "1x2", "1.90", "X=3.5") is None         # chýba tretí výsledok
    assert parse_other_odds("X=3.50;2=2,90") == [3.5, 2.9]


def test_closing_odds_are_stored_by_tip_id(tmp_path):
    save_tips(tmp_path, [{"match_id": "1", "home_team": "A", "away_team": "B", "market": "fouls",
                          "bet_type": "total", "line": 21.5, "direction": "O", "model_prob": 0.6,
                          "bm_odds": 2.0, "edge": 0.2, "other_odds": "U=1.8"}], stake=5)
    tid = load_tips(tmp_path)["tip_id"][0]
    rows = [{"tip_id": tid, "closing_odds": "1.85", "closing_other_odds": "U=1.95"}]
    assert set_closing_odds(tmp_path, rows) == 1
    assert set_closing_odds(tmp_path, rows) == 0                       # opakovaný import nič nemení
    t = load_tips(tmp_path)
    assert (t["other_odds"][0], t["closing_odds"][0], t["closing_other_odds"][0]) == ("U=1.8", "1.85", "U=1.95")
    assert is_closing(rows)


def test_estimated_odds_are_only_a_hint():
    assert estimate_counter_odds(1.85, 0.08) > 1
    assert estimate_counter_odds(0.0, 0.08) is None
