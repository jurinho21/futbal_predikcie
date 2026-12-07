"""Automatický zápis tipov a ich vyhodnotenie."""
import json

from datetime import date, datetime

import config
from model.tips import load_tips, settle_tips, void_stale
from web import autotips

NOW = datetime(2026, 1, 9, 12, 0)


def _payload(odds, date="2026-01-10 15:00", fetched="2026-01-09 10:00"):
    match = {"id": "premier_league:A_B", "matchId": 0, "home": "A", "away": "B", "date": date, "referee": "R. Test",
             "markets": {"fouls": {"total": [[22.5, 0.6, 0.4]], "home": [[10.5, 0.5, 0.5]]},
                         "corners": {"total": [[9.5, 0.6, 0.4]]}}}
    alt = {f"premier_league:A_B|{mk}|{bt}|{d}{line}": p for mk, data in match["markets"].items()
           for bt, rows in data.items() for line, po, pu in rows for d, p in (("O", po), ("U", pu))}
    book = {"fetched": fetched, "alt": alt,
            "odds": {f"premier_league:A_B|{k}": v for k, v in odds.items()}}
    return {"season": "2526", "book": book, "leagues": [{"key": "premier_league", "matches": [match]}]}


def test_select_splits_best_and_value():
    tips = autotips.select(_payload({
        "fouls|total|O22.5": 2.5,      # edge 50 % na overenom trhu → najlepší, bez stropu
        "fouls|home|O10.5": 2.2,       # 10 % → najlepší ale fouls total aj home sú jeden trh, berie sa vyšší edge
        "corners|total|O9.5": 2.0,     # 20 % na sledovanom trhu → value
    }), NOW)
    groups = {(t["market"], t["recommendation"]) for t in tips}
    assert groups == {("fouls", "recommend"), ("corners", "watch")}
    best = next(t for t in tips if t["recommendation"] == "recommend")
    assert best["edge"] == 0.5 and best["flag"] == "veľký edge"


def test_value_odds_cap_and_started_match():
    assert autotips.select(_payload({"corners|total|O9.5": config.VALUE_MAX_ODDS + 1}), NOW) == []
    assert autotips.select(_payload({"fouls|total|O22.5": 2.0}, date="2026-01-09 11:00"), NOW) == []
    assert autotips.select(_payload({"fouls|total|O22.5": 2.0}, date="2026-01-09"), NOW) == []
    assert autotips.select(_payload({"fouls|total|O22.5": 2.0}, date="2026-01-09"), NOW.replace(hour=9))


def test_record_once_per_snapshot_and_settle(tmp_path, monkeypatch):
    data = tmp_path / "premier_league_2526"
    data.mkdir()

    class League:
        def data_dir(self, season):
            return data

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})
    state = tmp_path / "state.json"
    payload = _payload({"fouls|total|O22.5": 2.0, "corners|total|O9.5": 2.0})
    assert autotips.record(payload, NOW, state) == {"recommend": 1, "watch": 1}
    assert autotips.record(payload, NOW, state) == {"recommend": 0, "watch": 0}
    later = _payload({"fouls|total|O22.5": 2.1}, fetched="2026-01-09 18:00")
    assert autotips.record(later, NOW, state) == {"recommend": 0, "watch": 0}   # trh už zapísaný
    assert list(load_tips(data).stake.astype(float)) == [1.0, 1.0]

    # skorší zápas tej istej dvojice sa nesmie použiť
    head = "date,home_team,away_team,home_score,away_score,home_fouls,away_fouls,home_corners,away_corners,status\n"
    old = "2025-09-01,A,B,1,0,5,5,2,2,full_time\n"
    (data / "matches.csv").write_text(head + old, encoding="utf-8")
    assert settle_tips(data)[0] == 0
    (data / "matches.csv").write_text(head + old + "2026-01-10,A,B,1,0,14,12,3,3,full_time\n", encoding="utf-8")
    assert settle_tips(data)[0] == 2
    tips = load_tips(data).set_index("market")
    assert tips.loc["fouls", "status"] == "won" and float(tips.loc["fouls", "profit"]) == 1.0
    assert tips.loc["corners", "status"] == "lost" and float(tips.loc["corners", "profit"]) == -1.0


def test_value_tip_promoted_when_it_becomes_best(tmp_path):
    tip = autotips.select(_payload({"fouls|total|O22.5": 2.0}), NOW)[0]
    assert autotips._store(tmp_path, {**tip, "recommendation": "watch"}) == 1
    assert autotips._store(tmp_path, tip) == 1
    assert list(load_tips(tmp_path).recommendation) == ["recommend"]


def test_unplayed_match_json_is_not_an_error(tmp_path):
    (tmp_path / "abc.json").write_text('{"status": "pre_match", "home_score": 0, "away_score": 0, "home": {}, "away": {}}',
                                       encoding="utf-8")
    tip = autotips.select(_payload({"fouls|total|O22.5": 2.0}), NOW)[0]
    autotips._store(tmp_path, {**tip, "match_id": "abc"})
    assert settle_tips(tmp_path) == (0, 0)


def test_thresholds_and_no_count_limit():
    assert config.EDGE_RECOMMEND_MIN == config.VALUE_MIN_EDGE == 0.10
    assert autotips.select(_payload({"fouls|total|O22.5": 1.80, "corners|total|O9.5": 1.80}), NOW) == []   # 8 %


def test_one_tip_per_match_market(tmp_path):
    first = autotips.select(_payload({"fouls|total|O22.5": 2.0}), NOW)[0]
    other = autotips.select(_payload({"fouls|home|O10.5": 2.4}), NOW)[0]
    assert autotips._store(tmp_path, {**first, "recommendation": "watch"}) == 1
    assert autotips._store(tmp_path, {**other, "recommendation": "recommend"}) == 1   # nahradí čakajúci value
    assert autotips._store(tmp_path, first) == 0
    tips = load_tips(tmp_path)
    assert list(tips.bet_type) == ["home"] and list(tips.recommendation) == ["recommend"]


def test_history_by_match_day():
    import pandas as pd
    from web.build import _by_day
    df = pd.DataFrame([
        dict(match_date="2026-12-05 13:30", status="won", profit="1.5", stake="1", recommendation="recommend"),
        dict(match_date="05/12/2026 18:00", status="lost", profit="-1", stake="1", recommendation="recommend"),
        dict(match_date="2026-12-06", status="pending", profit="", stake="1", recommendation="watch")])
    days = _by_day(df)
    assert [d["label"] for d in days] == ["ne 06.12.2026", "so 05.12.2026"]
    assert days[1]["recommend"] == {"pending": 0, "won": 1, "lost": 1, "profit": 0.5, "roi": 0.25}
    assert days[0]["watch"]["pending"] == 1


def _write_matches(folder, *rows):
    head = "date,home_team,away_team,home_score,away_score,home_fouls,away_fouls,status\n"
    (folder / "matches.csv").write_text(head + "".join(r + "\n" for r in rows), encoding="utf-8")


def test_postponed_match_is_voided_and_late_result_settles(tmp_path):
    tip = autotips.select(_payload({"fouls|total|O22.5": 2.0}), NOW)[0]
    autotips._store(tmp_path, tip)
    other = "2026-01-17,C,D,1,0,10,10,full_time"
    _write_matches(tmp_path, "2026-01-10,C,D,1,0,10,10,full_time")
    assert void_stale(tmp_path, date(2026, 1, 20)) == 0      # dáta nie sú novšie → ďalej čaká
    _write_matches(tmp_path, other)
    assert void_stale(tmp_path, date(2026, 1, 13)) == 0      # ešte skoro
    assert void_stale(tmp_path, date(2026, 1, 20)) == 1
    assert list(load_tips(tmp_path).status) == ["void"]
    _write_matches(tmp_path, other, "2026-02-20,A,B,1,0,14,12,full_time")   # náhradný termín sa neráta
    assert settle_tips(tmp_path) == (0, 0)
    _write_matches(tmp_path, other, "2026-01-10,A,B,1,0,14,12,full_time")   # výsledok z termínu prišiel neskôr
    assert settle_tips(tmp_path) == (1, 0)


def test_late_json_result_is_not_settled(tmp_path):
    (tmp_path / "abc.json").write_text('{"date": "2026-03-01", "status": "full_time", "home_score": 1, "away_score": 0,'
                                       ' "home_fouls": 14, "away_fouls": 12}', encoding="utf-8")
    tip = autotips.select(_payload({"fouls|total|O22.5": 2.0}), NOW)[0]
    autotips._store(tmp_path, {**tip, "match_id": "abc"})
    assert settle_tips(tmp_path) == (0, 0)


def test_calibration_splits_and_tip_metadata():
    import pandas as pd
    from web.build import _calibration, _split
    tip = autotips.select(_payload({"fouls|total|O22.5": 2.0, "fouls|total|U22.5": 2.0}), NOW)[0]
    assert tip["book"] == "" and len(tip["model_version"]) == 7
    base = dict(market="fouls", bet_type="total", direction="O", bm_odds="2.0", other_odds="U=2.0",
                stake="1", recommendation="recommend", model_prob="0.6", book="Tipsport", model_version="x")
    df = pd.DataFrame([{**base, "status": "won", "profit": "1"}, {**base, "status": "lost", "profit": "-1"},
                       {**base, "status": "void", "profit": "0.0"}])
    cal = _calibration(df)
    assert (cal["n"], cal["wins"]) == (2, 1)
    assert round(cal["model"], 2) == 1.2 and round(cal["book"], 2) == 1.0
    row = _split(df, ["market", "bet_type", "direction"])[0]
    assert row["key"] == ["fouls", "total", "O"] and row["recommend"]["void"] == 1
    assert round(row["recommend"]["expected"], 2) == 1.2


def test_best_needs_edge_from_this_season_too():
    payload = _payload({"fouls|total|O22.5": 2.0})
    key = "premier_league:A_B|fouls|total|O22.5"
    payload["book"]["alt"] = {key: 0.52}                      # len táto sezóna: 4 % → nie je medzi najlepšími
    assert [t["recommendation"] for t in autotips.select(payload, NOW)] == ["watch"]
    payload["book"]["alt"] = {key: 0.53}                      # 6 %
    assert [t["recommendation"] for t in autotips.select(payload, NOW)] == ["recommend"]


def test_higher_price_wins_and_keeps_its_book():
    from web.build import best_prices
    over, under = "premier_league:A_B|fouls|total|O22.5", "premier_league:A_B|fouls|total|U22.5"
    per_book = {"Tipsport": {over: 1.9, under: 1.8}, "Fortuna": {over: 2.1, under: 1.6}}
    best, source = best_prices(per_book)
    assert (best[over], source[over], best[under], source[under]) == (2.1, "Fortuna", 1.8, "Tipsport")
    payload = _payload({})
    payload["book"].update(odds=best, src=source, alt={over: 0.6},
                           books=[{"name": n, "odds": o} for n, o in per_book.items()])
    tip = autotips.select(payload, NOW)[0]
    assert (tip["bm_odds"], tip["book"], tip["other_odds"]) == (2.1, "Fortuna", "U=1.6")


def test_odds_cap_moves_bet_to_value_and_next_one_fills_best(tmp_path):
    payload = _payload({"fouls|total|O22.5": 4.0,        # edge 140 %, kurz nad stropom
                        "fouls|home|O10.5": 2.4})        # edge 20 % → doplní najlepšie
    tips = autotips.select(payload, NOW)
    assert [(t["recommendation"], t["bm_odds"]) for t in tips] == [("recommend", 2.4), ("watch", 4.0)]
    assert [autotips._store(tmp_path, t) for t in tips] == [1, 1]
    assert [autotips._store(tmp_path, t) for t in tips] == [0, 0]
    saved = load_tips(tmp_path)
    assert sorted(saved.recommendation) == ["recommend", "watch"]


def test_odds_cap_without_replacement_stays_only_in_value():
    tips = autotips.select(_payload({"fouls|total|O22.5": 3.6}), NOW)
    assert [t["recommendation"] for t in tips] == ["watch"]
    assert autotips.select(_payload({"fouls|total|O22.5": 3.5}), NOW)[0]["recommendation"] == "recommend"


def test_rules_are_frozen():
    from model.version import rules_version
    assert rules_version() == config.RULES_FROZEN_VERSION, "pravidlá výberu sú zmrazené, pozri config.py"


def test_1x2_has_no_limit_per_market(tmp_path):
    payload = _payload({})
    payload["leagues"][0]["matches"][0]["markets"]["fouls"]["x12"] = {"1": 0.6, "X": 0.1, "2": 0.55}
    keys = {"fouls|total|O22.5": 2.0, "fouls|1x2|1": 2.0, "fouls|1x2|2": 2.1}
    probs = {"fouls|total|O22.5": 0.6, "fouls|1x2|1": 0.6, "fouls|1x2|2": 0.55}
    payload["book"]["odds"] = {f"premier_league:A_B|{k}": v for k, v in keys.items()}
    payload["book"]["alt"] = {f"premier_league:A_B|{k}": v for k, v in probs.items()}
    tips = autotips.select(payload, NOW)
    assert sorted((t["bet_type"], t["recommendation"]) for t in tips) == [
        ("1x2", "recommend"), ("1x2", "recommend"), ("total", "recommend")]
    assert [autotips._store(tmp_path, t) for t in tips] == [1, 1, 1]
    assert [autotips._store(tmp_path, t) for t in tips] == [0, 0, 0]


def test_closing_odds_from_later_reading(tmp_path, monkeypatch):
    class League:
        def data_dir(self, season):
            return tmp_path

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})
    key = "premier_league:A_B|fouls|total|"
    tip = autotips.select(_payload({"fouls|total|O22.5": 2.0}), NOW)[0]
    autotips._store(tmp_path, {**tip, "book": "Tipsport", "recorded_at": "2026-01-09 10:05"})

    def read(fetched, over, under=1.9):
        payload = _payload({})
        odds = {key + "O22.5": over, **({key + "U22.5": under} if under else {})}
        payload["book"]["books"] = [{"name": "Tipsport", "fetched": fetched, "odds": odds}]
        autotips.update_closing(payload)
        t = load_tips(tmp_path).fillna("").iloc[0]
        return t.closing_odds, t.closing_at

    assert read("2026-01-09 20:00", 1.8) == ("", "")                          # 19 h pred výkopom
    assert read("2026-01-10 09:00", 1.85) == ("1.85", "2026-01-10 09:00")
    assert read("2026-01-10 14:00", 1.75) == ("1.75", "2026-01-10 14:00")     # novšie nahradí
    assert read("2026-01-10 15:30", 1.2) == ("1.75", "2026-01-10 14:00")      # po výkope sa neráta
    assert read("2026-01-10 14:30", 1.7, under=None) == ("1.75", "2026-01-10 14:00")
    assert load_tips(tmp_path).closing_other_odds.iloc[0] == "U=1.9"


def test_later_reading_adds_no_tips_to_tipped_match(tmp_path, monkeypatch):
    class League:
        def data_dir(self, season):
            return tmp_path

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})
    state = tmp_path / "state.json"

    def read(book, fetched, odds):
        payload = _payload(odds, fetched=fetched)
        payload["book"]["name"] = book
        return autotips.record(payload, NOW, state)

    assert read("Fortuna", "2026-01-09 10:00", {"corners|total|O9.5": 2.0}) == {"recommend": 0, "watch": 1}
    # neskôr pribudne trh, ktorý pri zápase ešte nebol: dostane tip; rohy sú už zamknuté
    both = {"corners|total|O9.5": 2.5, "fouls|total|O22.5": 2.0}
    assert read("Fortuna", "2026-01-09 18:00", both) == {"recommend": 1, "watch": 0}
    saved = load_tips(tmp_path)
    assert sorted(zip(saved.market, saved.bm_odds.astype(float))) == [("corners", 2.0), ("fouls", 2.0)]


def test_other_book_has_its_own_first_odds(tmp_path, monkeypatch):
    class League:
        def data_dir(self, season):
            return tmp_path

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})
    state = tmp_path / "state.json"

    def read(book, fetched, odds):
        payload = _payload(odds, fetched=fetched)
        payload["book"]["name"] = book
        return autotips.record(payload, NOW, state)

    assert read("Fortuna", "2026-01-09 10:00", {"corners|total|O9.5": 2.0}) == {"recommend": 0, "watch": 1}
    assert read("Tipsport", "2026-01-09 19:00", {"fouls|total|O22.5": 2.0}) == {"recommend": 1, "watch": 0}


def test_market_judged_without_tip_is_judged_again_only_on_higher_price(tmp_path, monkeypatch):
    class League:
        def data_dir(self, season):
            return tmp_path

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})
    state = tmp_path / "state.json"

    def read(fetched, odds):
        payload = _payload(odds, fetched=fetched)
        payload["book"]["name"] = "Fortuna"
        return autotips.record(payload, NOW, state)

    # v prvom čítaní sú rohy aj fauly, tip vznikne len na rohy
    assert read("2026-01-09 10:00", {"corners|total|O9.5": 2.0, "fouls|total|O22.5": 1.5}) == {
        "recommend": 0, "watch": 1}
    assert read("2026-01-09 18:00", {"fouls|total|O22.5": 1.5}) == {"recommend": 0, "watch": 0}   # kurz sa nezmenil
    assert read("2026-01-09 20:00", {"fouls|total|O22.5": 2.0}) == {"recommend": 1, "watch": 0}   # kurz stúpol


def test_no_fouls_tip_without_referee_until_next_reading(tmp_path, monkeypatch):
    class League:
        def data_dir(self, season):
            return tmp_path

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})
    state = tmp_path / "state.json"

    def read(fetched, referee):
        payload = _payload({"fouls|total|O22.5": 2.0, "corners|total|O9.5": 2.0}, fetched=fetched)
        payload["book"]["name"] = "Fortuna"
        payload["leagues"][0]["matches"][0]["referee"] = referee
        return autotips.record(payload, NOW, state)

    assert read("2026-01-09 10:00", "") == {"recommend": 0, "watch": 1}
    entry = next(iter(json.loads(state.read_text(encoding="utf-8"))["seen"].values()))
    assert entry["markets"] == ["corners"] and entry["waiting"] == ["fouls"]
    assert read("2026-01-09 18:00", "J. Novak") == {"recommend": 1, "watch": 0}
    assert not next(iter(json.loads(state.read_text(encoding="utf-8"))["seen"].values()))["waiting"]


def test_new_line_on_side_without_tip_is_judged_again(tmp_path, monkeypatch):
    class League:
        def data_dir(self, season):
            return tmp_path

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})
    state = tmp_path / "state.json"

    def read(fetched, odds, extra=()):
        payload = _payload(odds, fetched=fetched)
        payload["book"]["name"] = "Fortuna"
        for line, p_over, p_under in extra:
            payload["leagues"][0]["matches"][0]["markets"]["fouls"]["home"].append([line, p_over, p_under])
            for d, pr in (("O", p_over), ("U", p_under)):
                payload["book"]["alt"][f"premier_league:A_B|fouls|home|{d}{line}"] = pr
        return autotips.record(payload, NOW, state)

    new = (11.5, 0.55, 0.45)
    first = {"fouls|total|O22.5": 2.0, "fouls|home|O10.5": 1.5}
    assert sum(read("2026-01-09 10:00", first).values()) == 1                  # tip len na totál
    # známa línia na strane bez tipu sa pri nižšom kurze znova neposudzuje
    assert sum(read("2026-01-09 12:00", {**first, "fouls|home|O10.5": 1.4}).values()) == 0
    # nová línia na strane bez tipu sa posúdi
    assert sum(read("2026-01-09 18:00", {**first, "fouls|home|O11.5": 2.3}, (new,)).values()) == 1
    # strana už má tip: ďalšia nová línia sa nezapíše
    assert sum(read("2026-01-09 20:00", {**first, "fouls|home|O11.5": 2.3, "fouls|home|O12.5": 3.0},
                    (new, (12.5, 0.5, 0.5))).values()) == 0
    tips = load_tips(tmp_path)
    assert sorted(tips.bet_type) == ["home", "total"] and float(tips[tips.bet_type == "home"].line.iloc[0]) == 11.5


def test_higher_price_on_side_without_tip_is_judged_again(tmp_path, monkeypatch):
    class League:
        def data_dir(self, season):
            return tmp_path

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})
    state = tmp_path / "state.json"

    def read(fetched, odds):
        payload = _payload(odds, fetched=fetched)
        payload["book"]["name"] = "Fortuna"
        return autotips.record(payload, NOW, state)

    first = {"fouls|total|O22.5": 2.0, "fouls|home|O10.5": 1.5}
    assert sum(read("2026-01-09 10:00", first).values()) == 1
    assert sum(read("2026-01-09 12:00", {**first, "fouls|home|O10.5": 1.4}).values()) == 0   # kurz klesol
    assert sum(read("2026-01-09 14:00", {**first, "fouls|home|O10.5": 2.4}).values()) == 1   # stúpol, edge stačí
    assert sum(read("2026-01-09 16:00", {**first, "fouls|home|O10.5": 2.8}).values()) == 0   # strana už má tip


def test_new_side_goes_to_value_when_market_already_has_best_tip(tmp_path):
    total = autotips.select(_payload({"fouls|total|O22.5": 2.0}), NOW)[0]
    home = autotips.select(_payload({"fouls|home|O10.5": 2.4}), NOW)[0]
    assert total["recommendation"] == home["recommendation"] == "recommend"
    assert autotips._store(tmp_path, total, per_side=True) == 1
    assert autotips._store(tmp_path, home, per_side=True) == 1            # iná strana, ale trh už má najlepší tip
    tips = load_tips(tmp_path).set_index("bet_type")
    assert tips.loc["total", "recommendation"] == "recommend" and tips.loc["home", "recommendation"] == "watch"


def test_season_edge_is_stored_with_the_tip(tmp_path):
    payload = _payload({"fouls|total|O22.5": 2.0})
    payload["book"]["alt"] = {"premier_league:A_B|fouls|total|O22.5": 0.53}
    tip = autotips.select(payload, NOW)[0]
    assert tip["edge_sezona"] == 0.06
    assert autotips._store(tmp_path, tip) == 1
    row = load_tips(tmp_path).iloc[0]
    assert (row["edge_sezona"], row["edge_sezona_zdroj"]) == ("0.06", "zapis")
    # tip bez sezónneho odhadu: stĺpce ostanú prázdne a nič sa nerozbije
    other = {**autotips.select(_payload({"corners|total|O9.5": 2.0}), NOW)[0], "edge_sezona": None}
    assert autotips._store(tmp_path, other) == 1
    last = load_tips(tmp_path).iloc[-1]
    assert last[["edge_sezona", "edge_sezona_zdroj"]].isna().all()
