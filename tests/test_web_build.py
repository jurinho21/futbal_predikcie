"""
Generátor statickej stránky (web/build.py) — bez siete, na syntetických dátach.
"""
import json
import re
from datetime import datetime

import pandas as pd
import pytest

import config
from model.core import predict_match
from web import build


@pytest.fixture
def pred(sample_df):
    return predict_match(sample_df, "Slovan", "Sparta", "Dzivjak")


def test_compact_market_structure(pred):
    for market in config.MARKET_LABELS:
        m = build.compact_market(market, pred[market])
        assert m["lam"] > 0
        assert 0 < len(m["total"]) <= build.N_LINES
        lines = [row[0] for row in m["total"]]
        assert lines == sorted(lines)
        assert all(line in config.MARKET_LINES[market] for line in lines)
        for _, p_over, p_under in m["total"] + m.get("home", []) + m.get("away", []):
            assert 0 <= p_over <= 1 and 0 <= p_under <= 1
            assert p_over + p_under == pytest.approx(1, abs=0.01)
        if "x12" in m:
            assert sum(m["x12"].values()) == pytest.approx(1, abs=0.01)


def test_compact_market_lines_around_expectation(pred):
    m = build.compact_market("fouls", pred["fouls"])
    lines = [row[0] for row in m["total"]]
    assert lines[0] <= m["lam"] <= lines[-1]


def test_compact_market_uses_model_probabilities(pred):
    raw = pred["fouls"]
    m = build.compact_market("fouls", raw)
    line, p_over, _ = m["total"][0]
    source = raw["over_under"]                     # bez miešania s hit rates
    assert p_over == pytest.approx(source[f"O{line}"], abs=1e-4)


def test_nearest_lines():
    assert build._nearest_lines([0.5, 1.5, 2.5, 3.5, 4.5], 2.9, n=3) == [1.5, 2.5, 3.5]


@pytest.mark.parametrize("date_str,text", [
    ("2026-12-05 15:30", "so 05.12. 15:30"),
    ("2026-12-07", "po 07.12."),                 # bez času sa čas nezobrazí
    ("", "?"),
])
def test_when(date_str, text):
    assert build._when(date_str)[0] == text


def test_policy_for_js_mirrors_config():
    p = build.policy_for_js()
    assert p["betPolicy"] == {f"{m}|{t}": v for (m, t), v in config.BET_POLICY.items()}
    assert p["edgeRecommendMin"] == config.EDGE_RECOMMEND_MIN
    assert p["edgeSanityMax"] == config.EDGE_SANITY_MAX
    assert p["x12MinProb"] == config.X1X2_MIN_PROB
    assert p["x12WatchOutcomes"] == list(config.X1X2_WATCH_OUTCOMES)


def test_render_embeds_data_safely():
    payload = {"leagues": [{"name": "</script><script>alert(1)</script>"}], "policy": {}}
    html = build.render(payload)
    m = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    assert m, "dáta musia byť v jednom <script> bloku"
    assert json.loads(m.group(1)) == payload
    assert "/*__DATA__*/" not in html


def test_build_league_with_sample_data(tmp_path, sample_df, monkeypatch):
    """Celá cesta: priečinok ligy → nadchádzajúce zápasy → predikcie → dáta pre stránku."""
    from datetime import datetime, timedelta
    from leagues import BY_KEY

    lg = BY_KEY["premier_league"]
    data_dir = tmp_path / "premier_league_2627"
    data_dir.mkdir()
    (data_dir / "matches.csv").write_text("x\n", encoding="utf-8")
    soon = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    monkeypatch.setattr(type(lg), "data_dir", lambda self, season: data_dir)
    monkeypatch.setattr(build, "load_data", lambda d: sample_df)
    monkeypatch.setattr(build, "load_upcoming", lambda d, layout, days_ahead: [
        {"home": "Slovan", "away": "Sparta", "date": soon, "referee": "Dzivjak", "match_id": "1"},
        {"home": "Slovan", "away": "Neexistujúci FC", "date": soon, "referee": "", "match_id": "2"},
    ])
    info = build.build_league(lg, "2627", days=7)
    ok_ids = [m["id"] for m in info["matches"]]
    assert "premier_league:Slovan_Sparta" in ok_ids
    assert set(info["matches"][0]["markets"]) == set(config.MARKET_LABELS)
    # tím bez histórie: buď sa predikcia spraví (model ho stiahne k priemeru), alebo je chyba ukázaná
    assert len(ok_ids) + len(info["errors"]) == 2


def test_build_league_without_fixtures_explains_why(tmp_path, sample_df, monkeypatch):
    from leagues import BY_KEY
    lg = BY_KEY["bundesliga"]
    data_dir = tmp_path / "bundesliga_2627"
    data_dir.mkdir()
    (data_dir / "matches.csv").write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(type(lg), "data_dir", lambda self, season: data_dir)
    monkeypatch.setattr(build, "load_data", lambda d: sample_df)
    monkeypatch.setattr(build, "load_upcoming", lambda d, layout, days_ahead: [])
    info = build.build_league(lg, "2627", days=7)
    assert info["matches"] == [] and "rozpis" in info["note"]


def test_referee_warning_only_for_unmatched_name():
    df = pd.DataFrame({"referee": ["Mateo Busquets Ferrer", "Manuel Orellana Cid", None]})
    history = pd.DataFrame({"referee": ["S Hooper"]})
    for name in ("", "Mateo Busquets Ferrer", "busquets ferrer", "S Hooper"):
        assert build.referee_warning(name, [df, history]) == ""
    assert "Mateo Busquets Ferrer" in build.referee_warning("Busquets M.", [df, None])
    assert "nový rozhodca" in build.referee_warning("Garcia V.", [df, history])


def test_book_loading_ignores_missing_and_old(tmp_path):
    path = tmp_path / "kurzy.json"
    assert build.load_book(path) == {}
    path.write_text('{"fetched": "2026-01-01 10:00", "matches": {}}', encoding="utf-8")
    assert build.load_book(path, now=datetime(2026, 1, 2)) != {}
    assert build.load_book(path, now=datetime(2026, 1, 9)) == {}
    path.write_text("nie je json", encoding="utf-8")
    assert build.load_book(path) == {}


def test_book_prices_use_page_keys():
    match = {"id": "lg:A_B", "markets": {"fouls": {"total": [[22.5, 0.5, 0.5]], "x12": {"1": 0.6, "X": 0.1, "2": 0.3}}}}
    entry = {"markets": {"fouls": {"total": {"22.5": [1.9, 1.8], "30.5": [3.0, 1.3]}, "x12": {"1": 1.5}},
                         "corners": {"total": {"9.5": [1.8, 1.9]}}}}
    assert build.book_prices(match, entry) == {
        "lg:A_B|fouls|total|O22.5": 1.9, "lg:A_B|fouls|total|U22.5": 1.8, "lg:A_B|fouls|1x2|1": 1.5}
    assert build.match_probs("lg:A_B", match["markets"])["lg:A_B|fouls|total|U22.5"] == 0.5


def test_nearest_lines_keeps_book_lines():
    lines = [x + 0.5 for x in range(10, 40)]
    assert 35.5 in build._nearest_lines(lines, 20.0, n=3, extra=[35.5, 99.5])


def test_fill_referee_only_when_missing_and_same_day(tmp_path):
    path = tmp_path / "rozhodcovia.json"
    path.write_text('{"matches": {"x:A_B": {"date": "2026-12-05", "referee": "S Hooper"}}}', encoding="utf-8")
    refs = build.load_referees(path)
    match = {"date": "2026-12-05 13:30", "referee": ""}
    assert build.fill_referee(match, "x:A_B", refs) == "S Hooper"
    assert build.fill_referee({**match, "referee": "M Oliver"}, "x:A_B", refs) == "M Oliver"
    assert build.fill_referee({**match, "date": "2027-03-05 13:30"}, "x:A_B", refs) == ""
    assert build.fill_referee(match, "x:C_D", refs) == ""
    assert build.load_referees(tmp_path / "nie_je.json") == {}


def test_prob_curve_hides_small_bins_and_shadow():
    import pandas as pd
    from web.build import _prob_curve
    df = pd.DataFrame({"status": ["won", "lost", "won"], "model_prob": ["0.55", "0.55", "0.45"]})
    c = _prob_curve(df)
    assert c["n"] == 3 and c["shadow"] is None
    assert all(b["hit"] is None for b in c["bins"])      # pod minimom tipov v pásme sa úspešnosť neukazuje
    assert _prob_curve(pd.DataFrame())["n"] == 0


def test_freeze_exceptions_file_is_structured():
    from web.build import _freeze_exceptions
    ex = _freeze_exceptions()
    assert ex and all({"datum", "zmena", "rozhodol", "rules_logic_zvyseny"} <= set(e) for e in ex)


def test_bands_by_book_splits_settled_tips():
    import pandas as pd
    from web.build import _bands_by_book
    row = {"recommendation": "recommend", "status": "won", "edge": "0.12", "stake": "1", "profit": "1.0"}
    df = pd.DataFrame([{**row, "book": "Fortuna", "status": "lost", "profit": "-1"},
                       {**row, "book": "Tipsport"},
                       {**row, "book": "Tipsport", "recommendation": "watch", "edge": "0.40"},
                       {**row, "book": "Niké", "status": "pending", "profit": ""}])
    out = _bands_by_book(df)
    assert [b["book"] for b in out] == ["Tipsport", "Fortuna"]
    assert [x["won"] for x in out[0]["recommend"]["bands"]] == [1, 0, 0]
    assert [x["won"] for x in out[0]["watch"]["bands"]] == [0, 0, 1]
    assert out[1]["recommend"]["bands"][0]["lost"] == 1
    assert out[1]["watch"]["bands"] == []
