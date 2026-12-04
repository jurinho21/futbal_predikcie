"""scrapers/footballdata/fixtures.py — preklad názvov tímov a rozpis, bez siete."""
import csv
from datetime import datetime, timedelta

from scrapers.footballdata.fixtures import build_fixtures, learn_team_names
from ui.upcoming import load_upcoming


def _api(home, away, utc, status="FINISHED", score=(None, None), referee=None, matchday=1):
    return {"homeTeam": {"name": home}, "awayTeam": {"name": away}, "utcDate": utc, "status": status,
            "matchday": matchday, "score": {"fullTime": {"home": score[0], "away": score[1]}},
            "referees": [{"type": "REFEREE", "name": referee}] if referee else []}


def _row(home, away, date, hs, as_):
    return {"home_team": home, "away_team": away, "date": date, "home_score": str(hs), "away_score": str(as_)}


CSV_ROWS = [
    _row("Man United", "Chelsea", "2026-08-16", 2, 1),
    _row("Arsenal", "Coventry", "2026-08-16", 2, 1),          # rovnaký dátum aj skóre → nejednoznačné, ignoruje sa
    _row("Chelsea", "Arsenal", "2026-08-23", 0, 0),
    _row("Coventry", "Man United", "2026-08-30", 1, 3),
]
API_FINISHED = [
    _api("Manchester United FC", "Chelsea FC", "2026-08-16T11:30:00Z", score=(2, 1)),
    _api("Arsenal FC", "Coventry City FC", "2026-08-16T14:00:00Z", score=(2, 1)),
    _api("Chelsea FC", "Arsenal FC", "2026-08-22T23:30:00Z", score=(0, 0)),     # v UK už 23.8.
    _api("Coventry City FC", "Manchester United FC", "2026-08-30T15:00:00Z", score=(1, 3)),
]


def test_learn_team_names_from_unique_matches():
    m = learn_team_names(API_FINISHED, CSV_ROWS)
    assert m == {"Manchester United FC": "Man United", "Chelsea FC": "Chelsea",
                 "Arsenal FC": "Arsenal", "Coventry City FC": "Coventry"}


def test_build_fixtures():
    api = API_FINISHED + [
        _api("Chelsea FC", "Manchester United FC", "2026-12-05T12:30:00Z", status="TIMED", matchday=14),
        _api("Arsenal FC", "Nový FC", "2026-12-06T15:00:00Z", status="SCHEDULED"),          # neznámy tím
        _api("Coventry City FC", "Man United", "2026-08-30T15:00:00Z", status="IN_PLAY"),   # nie budúci
        _api("Coventry City FC", "Arsenal FC", "2026-12-07T20:00:00Z", status="TIMED", referee="M Oliver"),
    ]
    rows, unknown = build_fixtures("E0", api, CSV_ROWS, {("E0", "Chelsea", "Man United"): "A Taylor"})
    assert [(r["home_team"], r["away_team"], r["referee"], r["status"]) for r in rows] == [
        ("Chelsea", "Man United", "A Taylor", "pre_match"),       # rozhodca z football-data.co.uk
        ("Coventry", "Arsenal", "M Oliver", "pre_match"),         # rozhodca z API
    ]
    assert rows[0]["round"] == 14 and rows[0]["match_id"].startswith("E0_20261205_CHELSEA")
    assert unknown == ["Nový FC"]


def _write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def test_upcoming_merges_fixtures_and_skips_played(tmp_path):
    soon = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
    _write(tmp_path / "matches.csv", [
        {"match_id": "1", "date": "2026-08-16", "home_team": "A", "away_team": "B", "referee": "R", "status": "full_time"},
        {"match_id": "2", "date": soon, "home_team": "C", "away_team": "D", "referee": "", "status": "pre_match"},
    ])
    _write(tmp_path / "fixtures.csv", [
        {"match_id": "f1", "date": soon, "home_team": "A", "away_team": "B", "referee": "", "status": "pre_match"},  # už odohraný
        {"match_id": "f2", "date": soon, "home_team": "C", "away_team": "D", "referee": "", "status": "pre_match"},  # duplicita
        {"match_id": "f3", "date": soon, "home_team": "E", "away_team": "F", "referee": "X", "status": "pre_match"},
    ])
    got = load_upcoming(tmp_path, "csv", days_ahead=7)
    assert [(m["home"], m["match_id"]) for m in got] == [("C", "2"), ("E", "f3")]
