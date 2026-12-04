"""
Tipy zo statickej stránky: export (tipy_*.csv) → tools.import_tips → tips.csv → vyhodnotenie → história na stránke.
"""
import csv

import pandas as pd
import pytest

from common import seasons
from leagues import BY_KEY, League
from tools.import_tips import import_rows, read_export
from web import build

HEADER = ["league_key", "season", "match_id", "home_team", "away_team", "match_date", "market", "bet_type",
          "line", "direction", "model_prob", "bm_odds", "edge", "stake", "recommendation", "flag", "recorded_at"]


def _export_row(**kw):
    row = {"league_key": "premier_league", "season": "2627", "match_id": "E0_20261205_CHELSEA_LIVERPOO",
           "home_team": "Chelsea", "away_team": "Liverpool", "match_date": "2026-12-05 13:30",
           "market": "fouls", "bet_type": "total", "line": "21.5", "direction": "O", "model_prob": "0.62",
           "bm_odds": "1.9", "edge": "0.178", "stake": "10", "recommendation": "recommend", "flag": "",
           "recorded_at": "2026-12-03 21:00"}
    row.update(kw)
    return row


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    """Dočasný data/ s priečinkom premier_league_2627 a matches.csv."""
    d = tmp_path / "premier_league_2627"
    d.mkdir()
    monkeypatch.setattr(seasons, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(League, "data_dir", lambda self, season: tmp_path / f"{self.key}_{season}")
    return tmp_path


def _write_results(data_dir, home_fouls, away_fouls, home_sot=None):
    with open(data_dir / "matches.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["match_id", "date", "home_team", "away_team", "home_score", "away_score",
                                          "home_fouls", "away_fouls", "status"])
        w.writeheader()
        w.writerow({"match_id": "E0_20261205_CHELSEA_LIVERPOO", "date": "2026-12-05", "home_team": "Chelsea",
                    "away_team": "Liverpool", "home_score": "1", "away_score": "1",
                    "home_fouls": home_fouls, "away_fouls": away_fouls, "status": "full_time"})


def test_import_writes_tips_with_stake_and_time(data_root):
    rows = [_export_row(),
            _export_row(bet_type="1x2", line="0", direction="1", stake="5", flag="veľký edge"),
            _export_row(market="corners", recommendation="watch")]
    saved = import_rows(rows)
    assert saved == {BY_KEY["premier_league"].label("2627"): 3}
    tips = pd.read_csv(data_root / "premier_league_2627" / "tips.csv", dtype=str, keep_default_na=False)
    assert len(tips) == 3
    assert set(tips["status"]) == {"pending"}
    assert set(tips["recorded_at"]) == {"2026-12-03 21:00"}           # čas výberu na stránke, nie importu
    assert sorted(tips["stake"]) == ["10.0", "10.0", "5.0"]
    assert list(tips.loc[tips["market"] == "corners", "recommendation"]) == ["watch"]
    assert list(tips.loc[tips["bet_type"] == "1x2", "flag"]) == ["veľký edge"]


def test_reimport_adds_nothing(data_root):
    rows = [_export_row()]
    import_rows(rows)
    assert sum(import_rows(rows).values()) == 0
    assert len(pd.read_csv(data_root / "premier_league_2627" / "tips.csv")) == 1


def test_dry_run_writes_nothing(data_root):
    assert sum(import_rows([_export_row()], dry_run=True).values()) == 1
    assert not (data_root / "premier_league_2627" / "tips.csv").exists()


def test_unknown_league_rejected(data_root):
    with pytest.raises(ValueError, match="Neznáma liga"):
        import_rows([_export_row(league_key="liga_mars")])


def test_read_export_checks_columns(tmp_path):
    p = tmp_path / "tipy_x.csv"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="chýbajú stĺpce"):
        read_export(p)
    p.write_text("﻿" + ",".join(HEADER) + "\n" + ",".join(_export_row().values()) + "\n", encoding="utf-8")
    assert read_export(p)[0]["league_key"] == "premier_league"     # BOM z prehliadača nevadí


def test_settle_and_history_on_page(data_root):
    import_rows([_export_row(),                                                  # O21.5, fauly 12+11=23 → výhra
                 _export_row(market="fouls", line="24.5", direction="O")])       # O24.5 → prehra
    assert build.settle_all() == (0, 0)                                          # výsledok ešte nie je
    _write_results(data_root / "premier_league_2627", 12, 11)
    assert build.settle_all() == (2, 0)

    t = build.tips_payload()
    assert t["total"]["recommend"]["won"] == 1 and t["total"]["recommend"]["lost"] == 1
    assert t["total"]["recommend"]["profit"] == pytest.approx(10 * 0.9 - 10)
    assert {r["status"] for r in t["rows"]} == {"won", "lost"}
    # kľúče uložených tipov = kľúč, ktorý počíta stránka (tipKey v template.html)
    assert build.tip_key("premier_league", "E0_20261205_CHELSEA_LIVERPOO", "fouls", "total", "21.5", "O") in t["saved"]


@pytest.mark.parametrize("line,expected", [("21.5", "21.5"), ("0", "0.0"), ("0.0", "0.0"), (0, "0.0"), ("", "0.0"), (None, "0.0")])
def test_tip_key_line_format(line, expected):
    assert build.tip_key("x", "1", "fouls", "total", line, "O") == f"x|1|fouls|total|{expected}|O"


def test_empty_history(data_root):
    t = build.tips_payload()
    assert t["rows"] == [] and t["saved"] == []


def test_import_keeps_bookmaker(data_root):
    import_rows([_export_row(book="Niké")])
    tips = pd.read_csv(data_root / "premier_league_2627" / "tips.csv", dtype=str, keep_default_na=False)
    assert list(tips.book) == ["Niké"]


def test_payload_marks_last_batch_as_new(data_root):
    import_rows([_export_row(recorded_at="2026-12-03 21:00")])
    import_rows([_export_row(market="corners", line="9.5", recorded_at="2026-12-04 20:48")])
    tips = build.tips_payload()
    assert tips["newest"] == "2026-12-04 20:48"
    assert len(tips["new"]) == 1 and "|corners|" in tips["new"][0]
