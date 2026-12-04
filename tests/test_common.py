"""
common.seasons, common.schema, register líg (leagues.py) a nadchádzajúce zápasy (ui.upcoming).
"""
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

import leagues
from common import schema, seasons
from ui.upcoming import load_upcoming


# ---------------------------------------------------------------------------
# Sezóny
# ---------------------------------------------------------------------------

def test_season_codes():
    assert seasons.start_year("2627") == 2026
    assert seasons.label("2627") == "2026/27"
    assert seasons.code_from_start_year(2026) == "2627"
    assert seasons.code_from_start_year(2099) == "9900"
    assert seasons.code_from_dir("data/premier_league_2627") == "2627"
    assert seasons.code_from_dir(Path("data/_legacy")) is None
    assert seasons.league_dir("ligue1", "2526") == seasons.DATA_ROOT / "ligue1_2526"


@pytest.mark.parametrize("value,expected", [
    (2026, 2026), ("2026", 2026), ("2026.0", 2026), (2026.0, 2026),
    ("2026/27", 2026), ("2026-2027", 2026), ("Saison 2026/2027", 2026),
    ("2627", 2026),            # kód sezóny
    ("2021", 2021),            # rok, nie kód (začína 20)
    (None, None), ("", None), ("nevieme", None),
])
def test_season_start_year(value, expected):
    assert seasons.season_start_year(value) == expected


# ---------------------------------------------------------------------------
# Schéma CSV
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value,has_score,expected", [
    ("full_time", None, "full_time"), ("FullTime", None, "full_time"), ("fullTime", None, "full_time"),
    ("FT", None, "full_time"), ("Played", None, "full_time"), ("finished", None, "full_time"),
    ("PreMatch", None, "pre_match"), ("scheduled", None, "pre_match"),
    ("Postponed", None, "postponed"), ("cancelled", None, "postponed"),
    ("", True, "full_time"), ("", False, "pre_match"), (None, True, "full_time"),
])
def test_normalize_status(value, has_score, expected):
    assert schema.normalize_status(value, has_score) == expected


@pytest.mark.parametrize("value,expected", [
    ("sobota 26.07.2025, 18:03", "2025-07-26 18:03"),
    ("19/07/2025 17:00", "2025-07-19 17:00"),
    ("2025-07-19T17:00:00Z", "2025-07-19 17:00"),
    ("2025-07-19", "2025-07-19"),
])
def test_normalize_date(value, expected):
    assert schema.normalize_date(value) == expected


@pytest.mark.parametrize("value,expected", [
    ("2026-12-05 15:30", datetime(2026, 12, 5, 15, 30)),
    ("2026-12-05", datetime(2026, 12, 5, 23, 59)),          # bez času → do konca dňa
    ("2026-12-05T18:00:00Z", datetime(2026, 12, 5, 18, 0)),
    ("sobota 05.12.2026, 15:30", datetime(2026, 12, 5, 15, 30)),
    ("05/12/2026 18:00", datetime(2026, 12, 5, 18, 0)),
    ("", None), (None, None), ("31.02.2026, 10:00", None), ("xx", None),
])
def test_parse_match_date(value, expected):
    assert schema.parse_match_date(value) == expected


def test_normalize_rows_cleans_names():
    # mäkké delenie z football-data.co.uk robilo z jedného rozhodcu dvoch
    row = schema.normalize_row({"referee": "Luí­s Carlos  Mateus Filipe ", "home_team": "﻿Porto",
                                "away_team": "Sp​ Braga", "home_score": "", "away_score": ""})
    assert row["referee"] == "Luís Carlos Mateus Filipe"
    assert (row["home_team"], row["away_team"]) == ("Porto", "Sp Braga")
    assert schema.clean_name(None) is None


def test_local_kickoff_converts_to_slovak_time():
    assert schema.local_kickoff("2026-12-05T19:45:00.000Z") == "2026-12-05 20:45"      # zima UTC+1
    assert schema.local_kickoff("2026-08-15T19:00:00Z") == "2026-08-15 21:00"          # leto UTC+2
    assert schema.local_kickoff("2026-12-06T14:30:00+01:00") == "2026-12-06 14:30"
    assert schema.local_kickoff("2026-12-06") == "2026-12-06"


def test_normalize_rows_fills_season_and_status():
    rows = schema.normalize_rows([
        {"date": "19/07/2025 17:00", "season": "", "status": "", "home_score": "1", "away_score": "0"},
        {"date": "2025-07-26", "season": "2025/26", "status": "PreMatch", "home_score": "", "away_score": ""},
    ], season_code="2526")
    assert [r["season"] for r in rows] == [2025, 2025]
    assert [r["status"] for r in rows] == ["full_time", "pre_match"]
    assert rows[0]["date"] == "2025-07-19 17:00"


def test_normalize_dataframe_keeps_stats():
    df = pd.DataFrame({"date": ["19/07/2025 17:00"], "season": ["2025"], "status": ["FullTime"],
                       "home_score": ["2"], "away_score": ["1"], "home_fouls": ["12"]})
    out = schema.normalize_dataframe(df, "2526")
    assert list(out["home_fouls"].astype(str)) == ["12"]
    assert list(out["status"]) == ["full_time"]


# ---------------------------------------------------------------------------
# Register líg
# ---------------------------------------------------------------------------

def test_registry_is_consistent():
    keys = [lg.key for lg in leagues.LEAGUES]
    assert len(keys) == len(set(keys))
    for lg in leagues.LEAGUES:
        assert lg.layout in ("index", "flat_json", "csv")
        assert callable(lg.updater)
        assert lg.update_cli.startswith("python -m ")


def test_from_dir():
    lg, code = leagues.from_dir("data/premier_league_2627")
    assert lg.key == "premier_league" and code == "2627"
    assert leagues.from_dir(Path("x") / "nikeliga_2526")[0].name == "Niké liga"
    assert leagues.from_dir("data/neznama_liga_2627") is None
    assert leagues.from_dir("data/_legacy") is None


def test_label():
    assert leagues.BY_KEY["la_liga"].label("2627") == "La Liga 26/27 🇪🇸"


def test_available_newest_first(tmp_path, monkeypatch):
    for name in ("ligue1_2526", "ligue1_2627", "nikeliga_2627", "neznama_2627", "_legacy"):
        (tmp_path / name).mkdir()
    (tmp_path / "ligue1_2728.txt").write_text("nie je priečinok")
    monkeypatch.setattr(leagues, "DATA_ROOT", tmp_path)
    got = [(lg.key, s) for lg, s in leagues.available()]
    assert got == [("nikeliga", "2627"), ("ligue1", "2627"), ("ligue1", "2526")]


def test_old_season_cannot_be_updated():
    calls = []
    lg = leagues.League("x", "X", "", "src", "csv", manual_only=True, referee_select=False,
                        update_cli="python -m x", updater=lambda s: calls.append(s))
    res = lg.update("2021")
    assert not res.ok and "uzavretá" in res.errors[0] and calls == []


def test_update_exception_becomes_error():
    def boom(season):
        raise ConnectionError("sieť nejde")
    lg = leagues.League("x", "X", "", "src", "csv", manual_only=True, referee_select=False,
                        update_cli="python -m x", updater=boom)
    res = lg.update(seasons.CURRENT_SEASON)
    assert res.errors == ["ConnectionError: sieť nejde"]


# ---------------------------------------------------------------------------
# Nadchádzajúce zápasy (ui.upcoming)
# ---------------------------------------------------------------------------

def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


@pytest.fixture
def when():
    now = datetime.now()
    return {"soon": now + timedelta(days=2), "later": now + timedelta(days=20), "past": now - timedelta(days=2)}


def test_upcoming_from_csv(tmp_path, when):
    rows = [
        {"match_id": "1", "date": _iso(when["soon"]), "home_team": "A", "away_team": "B", "referee": "R", "status": "pre_match"},
        {"match_id": "2", "date": _iso(when["later"]), "home_team": "C", "away_team": "D", "referee": "", "status": "pre_match"},
        {"match_id": "3", "date": _iso(when["past"]), "home_team": "E", "away_team": "F", "referee": "", "status": "full_time"},
        {"match_id": "4", "date": "", "home_team": "G", "away_team": "H", "referee": "", "status": "pre_match"},
    ]
    with open(tmp_path / "matches.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    got = load_upcoming(tmp_path, "csv", days_ahead=7)
    assert [(m["home"], m["referee"], m["match_id"]) for m in got] == [("A", "R", "1")]
    assert {m["home"] for m in load_upcoming(tmp_path, "csv", days_ahead=30)} == {"A", "C"}


def test_upcoming_from_index_skips_undated_and_placeholder(tmp_path, when):
    (tmp_path / "json").mkdir()
    metas = {
        1: {"home_team": "Sparta", "away_team": "Slavia", "date": when["soon"].strftime("%d/%m/%Y %H:%M"), "referee": ""},
        2: {"home_team": "Plzeň", "away_team": "Baník", "date": ""},                       # termín nezverejnený
        3: {"home_team": "vítěz 7/10", "away_team": "Slavia", "date": when["soon"].strftime("%d/%m/%Y %H:%M")},
        4: {"home_team": "Sparta", "away_team": "Baník", "date": when["past"].strftime("%d/%m/%Y %H:%M"),
            "home_score": 1, "away_score": 1},
    }
    for mid, meta in metas.items():
        (tmp_path / "json" / f"{mid}.json").write_text(json.dumps({"meta": meta}), encoding="utf-8")
    (tmp_path / "matches_index.json").write_text(json.dumps([{"id": i} for i in metas] + [{"id": 99}]), encoding="utf-8")
    got = load_upcoming(tmp_path, "index", days_ahead=7)
    assert [(m["home"], m["away"], m["match_id"]) for m in got] == [("Sparta", "Slavia", 1)]


def test_upcoming_from_flat_json_skips_played(tmp_path, when):
    soon = when["soon"].strftime("%Y-%m-%d")
    files = {
        "a1": {"home_team": "Ajax", "away_team": "PSV", "date": soon, "status": "PreMatch", "referee": "Kooij"},
        "a2": {"home_team": "AZ", "away_team": "Twente", "date": soon, "status": "full_time"},
        "a3": {"home_team": "NEC", "away_team": "Utrecht", "date": soon, "status": "PreMatch"},   # v CSV ako odohraný
    }
    for oid, d in files.items():
        (tmp_path / f"{oid}.json").write_text(json.dumps(d), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{nie json", encoding="utf-8")
    (tmp_path / "matches.csv").write_text("match_id,status\na3,full_time\n", encoding="utf-8")
    got = load_upcoming(tmp_path, "flat_json", days_ahead=7)
    assert [(m["home"], m["referee"], m["match_id"]) for m in got] == [("Ajax", "Kooij", "a1")]


def test_upcoming_missing_files(tmp_path):
    for layout in ("index", "csv", "flat_json"):
        assert load_upcoming(tmp_path, layout) == []
