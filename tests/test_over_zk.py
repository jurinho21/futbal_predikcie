"""Overenie tipov na žlté karty zo zápasov s červenou kartou."""
import csv

from model.tips import load_tips, save_tips, settle_tips
from tools import over_zk

HEADER = "home_team,away_team,date,home_score,away_score,home_yellow,away_yellow,home_red,away_red,status\n"


def _setup(directory, red: int, market: str = "yellow_cards"):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "matches.csv").write_text(HEADER + f"A,B,2026-05-10,1,0,3,2,{red},0,full_time\n", encoding="utf-8")
    save_tips(directory, [{"match_id": "x1", "home_team": "A", "away_team": "B", "match_date": "2026-05-10 18:00",
                           "market": market, "bet_type": "total", "line": 4.5, "direction": "O",
                           "model_prob": 0.6, "bm_odds": 2.0, "edge": 0.2}])
    settle_tips(directory)
    return load_tips(directory).iloc[0]


def test_red_card_match_is_flagged(tmp_path):
    tip = _setup(tmp_path / "liga_2627", red=1)
    assert (tip["status"], tip["card_check"]) == ("won", "overit")


def test_clean_match_and_other_markets_are_not_flagged(tmp_path):
    assert str(_setup(tmp_path / "liga_2627", red=0)["card_check"]) in ("", "nan")
    other = tmp_path / "ina_2627"
    (other).mkdir()
    (other / "matches.csv").write_text(
        "home_team,away_team,date,home_score,away_score,home_corners,away_corners,home_red,away_red,status\n"
        "A,B,2026-05-10,1,0,3,2,1,0,full_time\n", encoding="utf-8")
    save_tips(other, [{"match_id": "x2", "home_team": "A", "away_team": "B", "match_date": "2026-05-10 18:00",
                       "market": "corners", "bet_type": "total", "line": 4.5, "direction": "O",
                       "model_prob": 0.6, "bm_odds": 2.0, "edge": 0.2}])
    settle_tips(other)
    assert str(load_tips(other).iloc[0]["card_check"]) in ("", "nan")


def test_league_without_red_data_is_always_flagged(tmp_path):
    assert _setup(tmp_path / "eredivisie_2627", red=0)["card_check"] == "overit"


def test_confirmed_result_survives_next_settlement(tmp_path):
    directory = tmp_path / "liga_2627"
    tip = _setup(directory, red=1)
    over_zk.confirm(tip["tip_id"], 2, 2, "test", root=tmp_path)
    settle_tips(directory)
    done = load_tips(directory).iloc[0]
    assert (done["status"], done["card_check"], float(done["profit"])) == ("lost", "overene", -1.0)
    assert over_zk.pending(tmp_path) == []
    with open(tmp_path / "overenie_zk.csv", encoding="utf-8") as f:
        row = next(csv.DictReader(f))
    assert (row["stats_status"], row["book_status"]) == ("won", "lost")
