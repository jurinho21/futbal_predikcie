"""Sťahujú sa len odohrané bez výsledku a zápasy v najbližších dňoch."""
import json
from datetime import date, datetime, timedelta

from scrapers.eredivisie import scraper as eredivisie
from scrapers.ligue1 import scraper as ligue1
from scrapers.nikeliga.batch import parse_meta_date
from scrapers.proleague import scraper as proleague
from scrapers.window import is_far


def _day(offset):
    return (date.today() + timedelta(days=offset)).isoformat()


def _save(folder, name, **data):
    (folder / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")


def test_is_far():
    assert is_far(_day(5)) and not is_far(_day(4)) and not is_far(_day(-30)) and not is_far("")


def test_eredivisie_skips_only_unchanged_far_matches(tmp_path):
    for name, offset in (("near", 2), ("far", 30), ("moved", 30)):
        _save(tmp_path, name, date=_day(offset), status="pre_match", home_score=0)
    fixtures = [{"oid": "near", "date": _day(2)}, {"oid": "far", "date": _day(30)},
                {"oid": "moved", "date": _day(20)}, {"oid": "new", "date": _day(30)}]
    assert eredivisie.unchanged_far(tmp_path, fixtures) == {"far"}


def test_ligue1_settled(tmp_path):
    _save(tmp_path, "done", date=_day(-3), status="full_time")
    _save(tmp_path, "waiting", date=_day(-3), status="preMatch")
    _save(tmp_path, "near", date=_day(3), status="preMatch")
    _save(tmp_path, "far", date=_day(10), status="preMatch")
    assert ligue1.load_settled(tmp_path) == {"done", "far"}


def test_proleague_far(tmp_path):
    _save(tmp_path, "near", date=_day(1), home_score=None)
    _save(tmp_path, "far", date=_day(10), home_score=None)
    _save(tmp_path, "done", date=_day(-1), home_score=2)
    assert proleague.load_far_slugs(tmp_path) == {"far"}


def test_nikeliga_date_with_slovak_weekday():
    assert parse_meta_date("nedeľa 06.12.2026, 15:30") == datetime(2026, 12, 6, 15, 30)
    assert parse_meta_date("") is None
