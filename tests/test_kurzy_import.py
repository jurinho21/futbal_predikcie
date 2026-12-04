from datetime import date

from tools.kurzy_import import ALIASES, checksum, convert

FIXTURES = [{"league": "premier_league", "home": "Man United", "away": "Coventry", "date": date(2026, 12, 5)}]


def _line(blocks, book="T", start="2026-12-05 16:00", read="2026-12-04 09:00", home="Manchester United"):
    body = "|".join([book, "1", home, "Coventry", start, read, blocks])
    return body + "|" + checksum(body)


def test_checksum_matches_browser_fnv1a():
    assert checksum("a") == "e40c292c"


def test_convert_pairs_by_alias_and_keeps_over_under_order():
    books, _, ok = convert(_line("ct=8.5:1.39/2.75;cx=2.32/7.98/1.83"), FIXTURES, ALIASES)
    entry = books["T"]["matches"]["premier_league:Man United_Coventry"]
    assert ok and entry["markets"]["corners"]["total"]["8.5"] == [1.39, 2.75]
    assert entry["markets"]["corners"]["x12"]["X"] == 7.98
    assert books["T"]["fetched"] == "2026-12-04 09:00"


def test_changed_line_is_rejected():
    books, notes, ok = convert(_line("ct=8.5:1.39/2.75").replace("1.39", "1.93"), FIXTURES, ALIASES)
    assert not ok and not books and "súčet" in notes[0]


def test_stop_blocks_writing():
    assert convert("STOP: zápas 1, stav 403", FIXTURES, ALIASES)[2] is False


def test_started_unknown_and_suspicious_are_skipped():
    text = "\n".join([_line("ct=8.5:1.39/2.75", read="2026-12-05 16:30"),
                      _line("ct=8.5:1.39/2.75", home="Neznamy"),
                      _line("ct=8.5:3.00/3.00")])
    books, notes, ok = convert(text, FIXTURES, ALIASES)
    assert ok and not books
    assert any("začal" in n for n in notes) and any("NESPÁROVANÉ" in n for n in notes)
    assert any("marža" in n for n in notes)


def test_non_monotonic_table_is_dropped():
    books, notes, _ = convert(_line("ct=8.5:2.75/1.39,9.5:1.67/2.08"), FIXTURES, ALIASES)
    assert not books and any("línie" in n or "líniou" in n for n in notes)


def test_nike_is_a_third_book():
    books, _, ok = convert(_line("ct=8.5:1.39/2.75", book="N"), FIXTURES, ALIASES)
    assert ok and "premier_league:Man United_Coventry" in books["N"]["matches"]


def test_nike_cards_are_dropped():
    books, notes, _ = convert(_line("ct=8.5:1.39/2.75;yt=3.5:1.50/2.37", book="N"), FIXTURES, ALIASES)
    entry = books["N"]["matches"]["premier_league:Man United_Coventry"]
    assert list(entry["markets"]) == ["corners"] and any("karty" in n for n in notes)
