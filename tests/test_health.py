"""tools/health.py — kontrola stavu dát na syntetických tabuľkách."""
from datetime import datetime
from itertools import permutations

import pandas as pd

from common.seasons import CURRENT_SEASON
from tools.health import check_frame, report

NOW = datetime(2026, 12, 3)


def _season(teams=("A", "B", "C", "D"), start="2025-08-08", drop=0, yellow=None, referee="R"):
    """Každý s každým doma aj vonku, jeden zápas týždenne."""
    rows = []
    for i, (h, a) in enumerate(permutations(teams, 2)):
        date = (pd.Timestamp(start) + pd.Timedelta(days=7 * i)).strftime("%Y-%m-%d")
        rows.append({"date": date, "home_team": h, "away_team": a, "home_score": "1", "away_score": "0",
                     "status": "full_time", "referee": referee, "home_fouls": "12",
                     "home_shots_on_target": "4", "home_corners": "5",
                     "home_yellow": (yellow[i % len(yellow)] if yellow else "2")})
    return pd.DataFrame(rows[: len(rows) - drop] if drop else rows)


def test_complete_closed_season_is_healthy():
    h = check_frame(_season(), "Liga", "2526", NOW)
    assert (h.matches, h.played, h.scheduled) == (12, 12, 0)
    assert h.referee == 1.0 and h.warnings == []


def test_closed_season_missing_match():
    h = check_frame(_season(drop=1), "Liga", "2526", NOW)
    assert any("menej ako 6" in w for w in h.warnings)


def test_current_season_late_start_and_stale():
    h = check_frame(_season(start="2026-09-18").head(6), CURRENT_SEASON, CURRENT_SEASON, NOW)
    assert any("prvé kolá" in w for w in h.warnings)
    assert any("aktualizovať" in w for w in h.warnings)        # posledný zápas 24.10.


def test_match_from_other_season_reported():
    df = _season()
    df.loc[len(df)] = {"date": "2023-10-21", "home_team": "A", "away_team": "B", "status": "full_time",
                       "home_score": "5", "away_score": "9", "referee": "R"}
    h = check_frame(df, "Liga", "2526", NOW)
    assert any("1 odohraných zápasov mimo sezóny" in w for w in h.warnings)
    assert not any("prvé kolá" in w for w in h.warnings)


def test_missing_referees_reported():
    df = _season(); df.loc[:5, "referee"] = ""
    h = check_frame(df, "Liga", "2526", NOW)
    assert h.referee == 0.5
    assert any("rozhodca chýba v 6" in w for w in h.warnings)


def test_column_without_zeros_counts_blanks_as_zero():
    h = check_frame(_season(yellow=["", "2", "3"]), "Liga", "2526", NOW)
    assert "ŽK" in h.zero_filled and h.stats["ŽK"] == 1.0
    assert not any("ŽK" in w for w in h.warnings)
    assert "100%*" in report([h])


def test_column_with_zeros_reports_low_coverage():
    h = check_frame(_season(yellow=["", "0", "3"]), "Liga", "2526", NOW)
    assert h.stats["ŽK"] < 0.9 and any("ŽK" in w for w in h.warnings)


def test_duplicates_and_scheduled():
    df = _season()
    df = pd.concat([df, df.head(1)], ignore_index=True)
    df.loc[len(df)] = {"date": "2026-12-10", "home_team": "A", "away_team": "B", "status": "PreMatch",
                       "home_score": "", "away_score": ""}
    h = check_frame(df, "Liga", "2526", NOW)
    assert h.scheduled == 1
    assert any("duplicitných" in w for w in h.warnings)


def test_empty_frame():
    assert check_frame(pd.DataFrame(), "Liga", "2526", NOW).warnings == ["prázdne CSV"]


def test_name_warnings_catch_different_spelling():
    from tools.health import name_warnings
    df = pd.DataFrame([
        {"home_team": "LE Mans FC", "away_team": "Brest", "referee": "Jérôme BRISARD", "status": "full_time"},
        {"home_team": "Brest", "away_team": "PSG", "referee": "Jerome Brisard", "status": "full_time"},
        {"home_team": "Paris FC", "away_team": "Le Mans FC", "referee": "", "status": "pre_match"},
    ])
    w = " | ".join(name_warnings(df, upcoming_teams={"PSG"}))
    assert "tím v rôznom zápise: LE Mans FC / Le Mans FC" in w
    assert "rozhodca v rôznom zápise" in w
    assert "bez odohraného zápasu" in w and "Le Mans FC" in w and "Paris FC" in w


def test_name_warnings_clean_data():
    from tools.health import name_warnings
    df = pd.DataFrame([{"home_team": "OM", "away_team": "OL", "referee": "X", "status": "full_time"},
                       {"home_team": "OL", "away_team": "OM", "referee": "", "status": "pre_match"}])
    assert name_warnings(df) == []
