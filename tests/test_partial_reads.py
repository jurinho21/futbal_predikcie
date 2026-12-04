"""Dopĺňanie kurzov po častiach: každý zápas má vlastný čas čítania."""
import json
from datetime import datetime

from model.tips import load_tips
from tests.test_autotips import NOW, _payload
from tools.kurzy_import import merge_matches, write_book
from web import autotips, build


def _entry(fetched, price=1.5):
    return {"fetched": fetched, "markets": {"corners": {"total": {"9.5": [price, 2.4]}}}}


def test_merge_keeps_old_reading_time_and_never_overwrites_newer():
    old = {"fetched": "2026-12-04 09:00", "matches": {"a": {"markets": {}}, "b": _entry("2026-12-04 12:00")}}
    new = {"b": _entry("2026-12-04 10:00", 1.7), "c": _entry("2026-12-04 13:00")}
    out = merge_matches(old, new, datetime(2026, 12, 4, 14))
    assert out["a"]["fetched"] == "2026-12-04 09:00"
    assert out["b"]["fetched"] == "2026-12-04 12:00"
    assert out["c"]["fetched"] == "2026-12-04 13:00"
    assert merge_matches(old, {}, datetime(2026, 12, 8, 10)) == {"b": old["matches"]["b"]}


def test_write_book_merges(tmp_path):
    (tmp_path / "data").mkdir()
    now = datetime(2026, 12, 4, 14)
    write_book(tmp_path, "T", {"fetched": "2026-12-04 09:00", "matches": {"a": _entry("2026-12-04 09:00")}}, now=now)
    write_book(tmp_path, "T", {"fetched": "2026-12-04 13:00", "matches": {"b": _entry("2026-12-04 13:00")}}, now=now)
    saved = json.loads((tmp_path / "data" / "kurzy_tipsport.json").read_text(encoding="utf-8"))
    assert saved["fetched"] == "2026-12-04 13:00" and set(saved["matches"]) == {"a", "b"}


def test_load_book_drops_old_matches(tmp_path):
    path = tmp_path / "k.json"
    path.write_text(json.dumps({"fetched": "2026-12-08 09:00", "matches": {
        "old": _entry("2026-12-01 09:00"), "new": _entry("2026-12-08 09:00")}}), encoding="utf-8")
    assert list(build.load_book(path, now=datetime(2026, 12, 8, 10))["matches"]) == ["new"]


def _with_book(price, fetched, read):
    payload = _payload({"fouls|total|O22.5": price}, fetched=fetched)
    payload["book"]["name"] = "Tipsport"
    payload["book"]["books"] = [{"name": "Tipsport", "fetched": fetched, "odds": payload["book"]["odds"],
                                 "read": {"premier_league:A_B": read}}]
    return payload


def _league(monkeypatch, folder):
    class League:
        def data_dir(self, season):
            return folder

    monkeypatch.setattr(autotips, "BY_KEY", {"premier_league": League()})


def test_old_reading_is_not_recorded_again(tmp_path, monkeypatch):
    _league(monkeypatch, tmp_path)
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"snapshots": [], "reads": {"Tipsport": "2026-01-09 10:00"}}), encoding="utf-8")
    stale = _with_book(2.0, "2026-01-09 11:00", "2026-01-09 09:00")
    assert autotips.record(stale, NOW, state) == {"recommend": 0, "watch": 0}
    fresh = _with_book(2.0, "2026-01-09 11:30", "2026-01-09 11:30")
    assert autotips.record(fresh, NOW, state) == {"recommend": 1, "watch": 0}


def test_closing_uses_time_of_the_match_not_of_the_file(tmp_path, monkeypatch):
    _league(monkeypatch, tmp_path)
    key = "premier_league:A_B|fouls|total|"
    tip = autotips.select(_payload({"fouls|total|O22.5": 2.0}), NOW)[0]
    autotips._store(tmp_path, {**tip, "book": "Tipsport", "recorded_at": "2026-01-09 10:05"})

    def closing(read):
        payload = _with_book(1.8, "2026-01-10 14:00", read)
        payload["book"]["books"][0]["odds"] = {key + "O22.5": 1.8, key + "U22.5": 1.9}
        autotips.update_closing(payload)
        return load_tips(tmp_path).fillna("").iloc[0].closing_at

    assert closing("2026-01-09 10:00") == ""                    # zápas sa odvtedy nečítal
    assert closing("2026-01-10 09:00") == "2026-01-10 09:00"
