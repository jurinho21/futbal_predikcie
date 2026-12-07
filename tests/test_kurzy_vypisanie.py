import csv
from datetime import date
from pathlib import Path

from tools.kurzy_import import ALIASES, checksum, convert, write_log
from tools.kurzy_plan import slug_for

FIXTURES = [{"league": "premier_league", "home": "Man United", "away": "Coventry", "date": date(2026, 12, 5)}]


def _line(blocks, read="2026-12-04 09:00"):
    body = "|".join(["F", "x", "Manchester United", "Coventry", "2026-12-05 16:00", read, blocks])
    return body + "|" + checksum(body)


def test_log_records_empty_and_filled_reads(tmp_path: Path):
    log: list = []
    convert("\n".join([_line("", "2026-12-04 08:00"), _line("ct=8.5:1.39/2.75", "2026-12-04 09:00")]),
            FIXTURES, ALIASES, log)
    assert [r["markets"] for r in log] == ["", "corners"]
    assert log[1]["hours_before"] == "31.0"
    (tmp_path / "data").mkdir()
    assert "+2" in write_log(tmp_path, log) and "+0" in write_log(tmp_path, log)   # druhýkrát bez duplicít
    with open(tmp_path / "data" / "kurzy_vypisanie.csv", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 2


FORTUNA_PATHS = """slovensko-6/1-slovensko-2/dun-streda-skalica
slovensko-6/1-slovensko-2/fc-kosice-podbrezova
cesko-3/1-cesko-1/ostrava-hradec-kralove
cesko-3/1-cesko-1/bohemians-zlin
cesko-3/1-cesko-1/plzen-teplice
holandsko/1-holandsko/ajax-utrecht
holandsko/1-holandsko/heerenveen-cambuur
holandsko/1-holandsko/g-a-eagles-twente-enschede
holandsko/1-holandsko/den-haag-sbv-excelsior
portugal/1-portugalsko-1/estrela-amadora-gil-vicente
portugal/1-portugalsko-1/estoril-praia-vitoria-guimaraes
spanielsko-6/1-spanielsko-2/fc-sevilla-malaga
spanielsko-6/1-spanielsko-2/atl-madrid-betis
spanielsko-6/1-spanielsko-2/bilbao-real-madrid
anglicko/1-anglicko-1/man-united-coventry-city
anglicko/1-anglicko-1/coventry-city-man-united""".split()

PLAN_ITEMS = [("nikeliga", "FC DAC 1904 Dunajská Streda - MFK Skalica", 0),
              ("nikeliga", "FC Košice - FK Železiarne Podbrezová", 1),
              ("chanceliga", "FC Baník Ostrava - FC Hradec Králové", 2),
              ("chanceliga", "Bohemians Praha 1905 - FC Zlín", 3),
              ("chanceliga", "FC Viktoria Plzeň - FK Teplice", 4),
              ("eredivisie", "Ajax - FC Utrecht", 5),
              ("eredivisie", "sc Heerenveen - SC Cambuur", 6),
              ("eredivisie", "Go Ahead Eagles - FC Twente", 7),
              ("eredivisie", "ADO Den Haag - Excelsior Rotterdam", 8),
              ("primeira_liga", "Estrela - Gil Vicente", 9),
              ("primeira_liga", "Estoril - Guimaraes", 10),
              ("la_liga", "Sevilla - Malaga", 11),
              ("la_liga", "Ath Madrid - Betis", 12),
              ("la_liga", "Ath Bilbao - Real Madrid", 13),
              ("premier_league", "Man United - Coventry", 14)]


def test_slug_for_matches_real_fortuna_addresses():
    for league, name, index in PLAN_ITEMS:
        assert slug_for({"league": league, "name": name}, FORTUNA_PATHS, ALIASES) == FORTUNA_PATHS[index], name


def test_slug_for_needs_unique_match_and_right_league():
    item = {"league": "la_liga", "name": "Sevilla - Malaga"}
    assert slug_for(item, [FORTUNA_PATHS[11], "spanielsko-6/1-spanielsko-2/sevilla-malaga"], ALIASES) is None
    assert slug_for({"league": "serie_a", "name": "Sevilla - Malaga"}, FORTUNA_PATHS, ALIASES) is None
    assert slug_for({"league": "premier_league", "name": "Coventry - Man United"}, FORTUNA_PATHS, ALIASES) == FORTUNA_PATHS[15]
