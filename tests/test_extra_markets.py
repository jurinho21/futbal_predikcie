"""Doplnkové trhy: strely spolu a ofsajdy."""
import pandas as pd

import config
from model.extra import MIN_MATCHES, predict_extra
from model.policy import WATCH, classify_bet
from model.tips import _read_stat_values


def _frame(n: int = MIN_MATCHES + 10, offsides: bool = True) -> pd.DataFrame:
    teams = ["A", "B", "C", "D"]
    rows = []
    for i in range(n):
        row = {"date": f"2026-09-{i % 28 + 1:02d}", "season": 2026, "status": "full_time", "referee": "R",
               "home_team": teams[i % 4], "away_team": teams[(i + 1) % 4],
               "home_shots": 10 + i % 7, "away_shots": 8 + i % 5}
        if offsides:      # zdroj nuly nezapisuje
            row.update(home_offsides=(i % 4) or None, away_offsides=(i % 3) or None)
        rows.append(row)
    return pd.DataFrame(rows)


def test_predicts_both_markets_and_skips_league_without_offsides():
    out = predict_extra(_frame(), "A", "B")
    assert set(out) == {"shots", "offsides"}
    assert 0.99 < sum(out["shots"]["shots_1x2"][k] for k in ("1", "X", "2")) < 1.01
    assert out["offsides"]["over_under"]["O2.5"] > 0
    assert set(predict_extra(_frame(offsides=False), "A", "B")) == {"shots"}
    assert predict_extra(_frame(n=MIN_MATCHES - 1), "A", "B") == {}


def test_extra_markets_are_only_watched():
    for market in config.EXTRA_MARKETS:
        for bet_type in ("total", "home", "away", "1x2"):
            assert classify_bet(market, bet_type, "1" if bet_type == "1x2" else "O", 0.7, 0.2).recommendation == WATCH


def test_settlement_reads_new_stats():
    nested = {"home": {"shots": {"total": 14}, "offsides": {"total": 2}}, "away": {"shots": {"total": 9}}}
    assert _read_stat_values(nested, "shots") == (14, 9)
    assert _read_stat_values(nested, "offsides") == (2, 0)
    assert _read_stat_values({"home": {}, "away": {}}, "offsides") == (None, None)
    meta = {"meta": {}, "stats": {"total": {"offsides": {"home": 0, "away": 3}}}}
    assert _read_stat_values(meta, "offsides") == (0, 3)
    assert _read_stat_values({"home_shots": "11", "away_shots": "7"}, "shots") == (11, 7)


def test_history_level_moves_towards_current_season():
    from model.extra import _prepare, _to_current_level
    cols = config.EXTRA_MARKETS["shots"]
    current = _prepare(_frame(20), cols)
    old = current.copy()
    old[["home_shots", "away_shots"]] = old[["home_shots", "away_shots"]] / 2
    moved = _to_current_level(old, current, cols, k=20)
    assert abs(moved["home_shots"].mean() - (current["home_shots"].mean() + old["home_shots"].mean()) / 2) < 1e-9


def test_season_without_offsides_is_not_zero():
    from model.extra import _prepare
    df = _frame()
    df["home_offsides"] = df["away_offsides"] = ""
    assert _prepare(df, config.EXTRA_MARKETS["offsides"])["total_offsides"].isna().all()


def test_blank_missing_offsides_keeps_real_zeros():
    from scrapers.footballdata.offsides_espn import blank_missing_offsides

    def month(m, pairs):
        return [{"date": f"2026-{m:02d}-01", "home_offsides": h, "away_offsides": a} for h, a in pairs]

    broken = month(3, [("0", "0")] * 8)
    normal = month(9, [("0", "0")] + [("2", "1")] * 9)
    assert blank_missing_offsides(broken + normal) == 8
    assert broken[0]["home_offsides"] == "" and normal[0]["home_offsides"] == "0"
