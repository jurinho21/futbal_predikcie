from tools import mobil

PAYLOAD = {
    "generated": "07.12.2026 21:03",
    "days": 7,
    "marketLabels": {"fouls": "Fauly"},
    "book": {"fetched": "Tipsport 2026-12-07 18:55"},
    "tips": {
        "total": {"recommend": {"won": 2, "lost": 1, "profit": 1.5}},
        "rows": [{"status": "pending", "recommendation": "recommend", "match_date": "2026-12-12 15:30",
                  "home_team": "A <b>", "away_team": "B", "market": "fouls", "bet_type": "away",
                  "line": "11.5", "direction": "U", "bm_odds": "2.35", "edge": "0.1151",
                  "book": "Fortuna"}],
    },
    "leagues": [{"name": "Liga", "flag": "", "matches": [{
        "when": "so 12.12. 15:30", "referee": "", "home": "A <b>", "away": "B",
        "markets": {"fouls": {"lam": 23.7, "lamH": 11.2, "lamA": 12.5,
                              "total": [[22.5, 0.57, 0.43], [23.5, 0.5, 0.5]]}}}]}],
}


def test_render_shows_tips_and_fair_odds_escaped():
    page = mobil.render(PAYLOAD)
    assert "Fauly hostia pod 11.5 @ 2.35 Fortuna (fair 2.11, +12%)" in page
    assert "Fauly 23.7 (11.2+12.5) · 23.5: 2.00 / 2.00" in page
    assert "A &lt;b&gt;" in page and "A <b>" not in page
    assert "<script" not in page


def test_fingerprint_ignores_build_time():
    later = {**PAYLOAD, "generated": "08.12.2026 08:47"}
    assert mobil.fingerprint(mobil.render(PAYLOAD)) == mobil.fingerprint(mobil.render(later))
