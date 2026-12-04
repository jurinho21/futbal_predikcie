"""test_policy.py — odporúčané vs. sledované stávky a ledger."""
import csv

import pandas as pd

from model.policy import classify_bet, RECOMMEND, WATCH
from model.tips import save_tips, load_tips, tips_summary, TIP_FIELDS


def test_validated_market_recommended():
    c = classify_bet("fouls", "home", "O", 0.60, 0.12)
    assert c.recommendation == RECOMMEND and c.flag == "" and c.stake_factor == 1.0


def test_unvalidated_market_only_watched():
    for mk, bt in [("corners", "total"), ("yellow_cards", "home"), ("shots_on_target", "total")]:
        assert classify_bet(mk, bt, "O", 0.60, 0.12).recommendation == WATCH


def test_low_edge_is_watch():
    assert classify_bet("fouls", "total", "U", 0.55, 0.03).recommendation == WATCH


def test_big_edge_on_validated_market_recommended_with_full_stake():
    c = classify_bet("fouls", "total", "O", 0.70, 0.42)
    assert c.recommendation == RECOMMEND and c.flag == "veľký edge" and c.stake_factor == 1.0


def test_big_edge_on_unvalidated_market_is_suspicious_watch():
    c = classify_bet("corners", "home", "O", 0.70, 0.42)
    assert c.recommendation == WATCH and c.flag == "podozrivý edge"


def test_1x2_draw_always_watch_and_min_prob():
    assert classify_bet("fouls", "1x2", "X", 0.30, 0.20).recommendation == WATCH
    assert classify_bet("fouls", "1x2", "1", 0.45, 0.20).recommendation == WATCH   # P < 50 %
    assert classify_bet("fouls", "1x2", "2", 0.55, 0.10).recommendation == RECOMMEND
    assert classify_bet("corners", "1x2", "1", 0.60, 0.10).recommendation == WATCH


def _tip(**kw):
    base = dict(match_id=1, home_team="A", away_team="B", match_date="2026-12-05", market="fouls",
                bet_type="total", line=21.5, direction="O", model_prob=0.6, bm_odds=1.9, edge=0.14)
    base.update(kw)
    return base


def test_save_tips_stores_recommendation_columns(tmp_path):
    save_tips(tmp_path, [_tip(recommendation="watch", flag="podozrivý edge")], stake=1.0)
    df = load_tips(tmp_path)
    assert df.loc[0, "recommendation"] == "watch" and df.loc[0, "flag"] == "podozrivý edge"


def test_old_ledger_gets_new_columns_without_shifting_rows(tmp_path):
    old = [f for f in TIP_FIELDS if f not in ("recommendation", "flag")]
    with open(tmp_path / "tips.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=old); w.writeheader()
        w.writerow({**{k: "" for k in old}, "tip_id": "old1", "market": "fouls", "status": "won",
                    "stake": "2", "profit": "1.5", "bm_odds": "1.75"})
    assert save_tips(tmp_path, [_tip()], stake=1.0) == 1
    df = load_tips(tmp_path)
    assert list(df.columns)[:len(TIP_FIELDS)] == TIP_FIELDS
    assert len(df) == 2 and df.loc[0, "tip_id"] == "old1" and df.loc[1, "status"] == "pending"
    assert df.loc[1, "recommendation"] == "recommend"


def test_summary_groups_old_rows_as_recommended():
    df = pd.DataFrame([
        {"status": "won", "profit": "1.0", "stake": "1", "recommendation": ""},
        {"status": "lost", "profit": "-1.0", "stake": "1", "recommendation": "watch"},
        {"status": "pending", "profit": "", "stake": "1", "recommendation": "watch"},
    ])
    assert tips_summary(df, "recommend")["won"] == 1
    w = tips_summary(df, "watch")
    assert w["lost"] == 1 and w["pending"] == 1 and w["profit"] == -1.0
    assert tips_summary(df)["won"] == 1
