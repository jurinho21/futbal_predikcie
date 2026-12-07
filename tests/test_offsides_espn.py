"""scrapers/footballdata/offsides_espn.py — ofsajdy z ESPN, bez siete."""

import csv

from model.tips import _read_stat_values
from scrapers.footballdata.offsides_espn import offsides_from_summary
from scrapers.footballdata.scraper import preserve_offsides

ROW = {"home_fouls": "10", "away_fouls": "12", "home_shots": "15", "away_shots": "8"}
SIDES = {"1": "home", "2": "away"}


def _summary(home, away):
    def team(team_id, values):
        return {"team": {"id": team_id},
                "statistics": [{"name": n, "displayValue": v} for n, v in values.items()]}
    return {"boxscore": {"teams": [team("1", home), team("2", away)]}}


def test_offsides_taken_when_control_stats_agree():
    s = _summary({"offsides": "3", "foulsCommitted": "10", "totalShots": "15"},
                 {"offsides": "0", "foulsCommitted": "12", "totalShots": "9"})
    assert offsides_from_summary(s, SIDES, ROW) == ("3", "0")


def test_offsides_rejected_for_other_match_or_missing_value():
    other = _summary({"offsides": "3", "foulsCommitted": "20", "totalShots": "5"},
                     {"offsides": "1", "foulsCommitted": "7", "totalShots": "18"})
    missing = _summary({"foulsCommitted": "10", "totalShots": "15"},
                       {"offsides": "1", "foulsCommitted": "12", "totalShots": "8"})
    assert offsides_from_summary(other, SIDES, ROW) is None
    assert offsides_from_summary(missing, SIDES, ROW) is None


def test_offsides_survive_new_download(tmp_path):
    path = tmp_path / "matches.csv"
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["match_id", "home_offsides", "away_offsides"])
        w.writeheader()
        w.writerow({"match_id": "a", "home_offsides": "2", "away_offsides": "0"})
    rows = [{"match_id": "a", "status": "full_time"}, {"match_id": "b", "status": "full_time"}]
    assert preserve_offsides(rows, path) == 1
    assert (rows[0]["home_offsides"], rows[0]["away_offsides"]) == ("2", "0")
    assert "home_offsides" not in rows[1]


def test_empty_offsides_in_csv_do_not_settle_as_zero():
    assert _read_stat_values({"home_offsides": "", "away_offsides": ""}, "offsides") == (None, None)
