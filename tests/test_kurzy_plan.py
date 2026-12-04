from datetime import date, datetime, timedelta

import config
from tools.kurzy_import import ALIASES, checksum
from tools.kurzy_plan import CLOSING_WINDOW, closed_leagues, load_tipped, plan

NOW = datetime(2026, 12, 4, 9, 0)
ALL = {m: {} for m in ("corners", "fouls", "shots_on_target", "yellow_cards")}


def _item(key, day, hour=15):
    return {"key": key, "league": key.split(":")[0], "start": datetime(2026, 12, day, hour), "timed": True}


def test_order_missing_first_within_today_and_tomorrow():
    stored = {"x:full": {"fetched": "2026-12-04 01:00", "markets": ALL},
              "x:part": {"fetched": "2026-12-04 01:00", "markets": {"corners": {}}}}
    items = [_item("x:later", 6), _item("x:part", 5), _item("x:full", 4), _item("x:new", 5),
             _item("x:started", 4, 8), _item("x:far", 12)]
    assert [i["key"] for i in plan(items, stored, NOW)] == ["x:new", "x:part", "x:later"]
    assert [i["key"] for i in plan(items, stored, NOW, refresh=True)] == ["x:new", "x:part", "x:full", "x:later"]


def test_recently_read_incomplete_match_waits():
    stored = {"x:full": {"fetched": "2026-12-04 08:30", "markets": ALL},
              "x:part": {"fetched": "2026-12-04 08:30", "markets": {"corners": {}}}}
    assert plan([_item("x:part", 5)], stored, NOW) == []


def test_two_empty_matches_close_league_and_data_resets_count():
    fixtures = [{"league": "nikeliga", "home": h, "away": "B", "date": date(2026, 12, 5)} for h in "ACD"]

    def line(home, blocks):
        body = "|".join(["T", "1", home, "B", "2026-12-05 15:00", "2026-12-04 09:00", blocks])
        return body + "|" + checksum(body)

    done, closed = closed_leagues("\n".join([line("A", ""), line("C", "")]), fixtures, ALIASES, {})
    assert closed == {"nikeliga"} and len(done) == 2
    _, closed = closed_leagues("\n".join([line("A", ""), line("C", "ct=8.5:1.4/2.7"), line("D", "")]),
                               fixtures, ALIASES, {})
    assert closed == set()
    assert plan([_item("nikeliga:D_B", 5)], {}, NOW, closed={"nikeliga"}) == []


def test_tipped_match_with_all_markets_is_read_only_for_closing_odds():
    stored = {"x:a": {"fetched": "2026-12-03 10:00", "markets": ALL},
              "x:b": {"fetched": "2026-12-03 10:00", "markets": ALL},
              "x:other": {"fetched": "2026-12-03 10:00", "markets": ALL}}
    tipped = {"x:a": {datetime(2026, 12, 4, 20)}, "x:b": {datetime(2026, 12, 6, 15)}}
    items = [_item("x:new", 4), _item("x:a", 4, 0) | {"timed": False}, _item("x:b", 6), _item("x:other", 4)]
    todo = plan(items, stored, NOW, tipped=tipped)
    # x:a má tip a výkop o 11 h; x:b má tip, ale výkop je ďaleko; x:other je dnešný bez tipu
    assert [(i["key"], i["status"]) for i in todo] == [("x:a", "záverečný"), ("x:new", "chýba")]
    stored["x:a"]["fetched"] = "2026-12-04 08:30"
    assert [i["key"] for i in plan(items, stored, NOW, tipped=tipped)] == ["x:new"]
    assert [i["key"] for i in plan(items, stored, NOW + timedelta(hours=2), tipped=tipped)][0] == "x:a"


def test_tipped_match_with_missing_markets_is_read_again():
    stored = {"x:b": {"fetched": "2026-12-04 01:00", "markets": {"corners": {}}}}
    tipped = {"x:b": {datetime(2026, 12, 6, 15)}}
    todo = plan([_item("x:b", 6)], stored, NOW, tipped=tipped)
    assert [(i["status"], i["missing"]) for i in todo] == [
        ("neúplný", ["fouls", "shots_on_target", "yellow_cards"])]
    stored["x:b"]["fetched"] = "2026-12-04 08:30"                    # čítané nedávno: počká
    assert plan([_item("x:b", 6)], stored, NOW, tipped=tipped) == []
    stored["x:b"]["fetched"] = "2026-12-04 01:00"                    # všetky trhy už raz videné
    seen = {"x:b": (datetime(2026, 12, 6, 12), set(ALL))}
    assert plan([_item("x:b", 6)], stored, NOW, tipped=tipped, seen=seen) == []


def test_load_tipped_reads_both_date_formats_per_book(tmp_path):
    data = tmp_path / "data" / "premier_league_2627"
    data.mkdir(parents=True)
    (data / "tips.csv").write_text("home_team,away_team,match_date,book\nA,B,2026-12-06 15:00,Fortuna\n"
                                   "C,D,06/12/2026 18:00,Fortuna\nE,F,2026-12-06 15:00,Tipsport\n", encoding="utf-8")
    assert load_tipped(tmp_path, "Fortuna") == {"premier_league:A_B": {datetime(2026, 12, 6, 15)},
                                                "premier_league:C_D": {datetime(2026, 12, 6, 18)}}
    assert CLOSING_WINDOW == timedelta(hours=config.CLOSING_MAX_HOURS)
