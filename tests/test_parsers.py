"""
Parsery jednotlivých zdrojov — na malých ručne zostavených vstupoch, bez siete.
Ak web zmení formát, tieto testy ukážu, ktorá časť parsera to nevydrží.
"""
import json

from scrapers.chanceliga.batch import parse_schedule_round
from scrapers.eredivisie.scraper import parse_match as eredivisie_parse
from scrapers.footballdata.scraper import parse_csv
from scrapers.ligue1.scraper import parse_match as ligue1_parse
from scrapers.proleague.scraper import (
    extract_slugs_from_next_data, parse_match as proleague_parse, slug_season,
)


# ---------------------------------------------------------------------------
# Eredivisie (JSON API eredivisie.nl)
# ---------------------------------------------------------------------------

def _ere_raw(with_stats=True, home_score=2, away_score=1):
    stats = {
        "home_team": {"team_stats": [
            {"type": "fkFoulLost", "total": 12, "first_half": 5, "second_half": 7},
            {"type": "wonCorners", "total": 6},
            {"type": "ontargetScoringAtt", "total": 5},
            {"type": "neznamyTyp", "total": 1},
        ]},
        "away_team": {"team_stats": [{"type": "fkFoulLost", "total": 14}]},
    } if with_stats else {}
    return {
        "date": "2026-08-15T20:00:00",
        "progress": "PreMatch",
        "attendance": 18000,
        "officials": [{"type": "Assistant", "given_name": "A", "family_name": "B"},
                      {"type": "Main", "given_name": "Danny", "family_name": "Makkelie"}],
        "home": {"name": "Ajax", "oid": "h1", "score": home_score},
        "away": {"name": "PSV", "oid": "a1", "score": away_score},
        "stats": stats,
        "goals": [{"scored_minute": 10, "team": "h1", "player": {"name": "X"}},
                  {"scored_minute": 50, "team": "a1", "player": {"name": "Y"}, "assist": {"name": "Z"}}],
    }


def test_eredivisie_parse_played():
    p = eredivisie_parse(_ere_raw(), oid="abc", slug="ajax-psv")
    assert p["oid"] == "abc" and p["date"] == "2026-08-15"
    assert p["status"] == "full_time"            # skóre + štatistiky → odohraný
    assert p["referee"] == "Danny Makkelie"      # len hlavný rozhodca
    assert (p["home_team"], p["away_team"], p["home_score"], p["away_score"]) == ("Ajax", "PSV", 2, 1)
    assert p["home"]["fouls"] == {"total": 12, "first_half": 5, "second_half": 7}
    assert p["home"]["corners"]["total"] == 6
    assert p["home"]["shots_on_target"]["total"] == 5
    assert "neznamyTyp" in p["home"]                # neznámy typ ostane pod pôvodným názvom
    assert [g["team"] for g in p["goals"]] == ["home", "away"]
    assert p["goals"][1]["assist"] == "Z"


def test_eredivisie_parse_without_stats_keeps_source_status():
    p = eredivisie_parse(_ere_raw(with_stats=False, home_score=None, away_score=None))
    assert p["status"] == "PreMatch"
    assert p["home"] == {} and p["home_score"] is None


def test_eredivisie_parse_bad_date_falls_back():
    raw = _ere_raw(); raw["date"] = "2026-08-15 nezmysel"
    assert eredivisie_parse(raw)["date"] == "2026-08-15"


# ---------------------------------------------------------------------------
# Ligue 1 (JSON API ligue1.com, štatistiky hráčov → tím)
# ---------------------------------------------------------------------------

def _l1_raw(period="fullTime"):
    def players(fouls_a, fouls_b):
        return {
            "p1": {"playedMatch": True, "stats": {"fouls": fouls_a, "won_corners": 3, "touches": 600,
                                                    "expected_goals": 0.75, "yellow_card": 1}},
            "p2": {"playedMatch": True, "stats": {"fouls": fouls_b, "won_corners": 2, "touches": 0}},
            "p3": {"playedMatch": False, "stats": {"fouls": 99}},      # nehral → nepočíta sa
        }
    return {
        "season": 2026, "date": "2026-09-20T19:00:00Z", "gameWeekNumber": 5, "period": period,
        "officials": [{"type": 2, "name": "Asistent"}, {"type": 1, "name": "Clément Turpin"}],
        "stadium": {"name": "Stade", "attendance": 40000},
        "home": {"clubIdentity": {"shortName": "PSG"}, "score": 3, "formation": "433", "players": players(4, 6)},
        "away": {"clubIdentity": {"shortName": "OM"}, "score": 0, "players": players(7, 8)},
    }


def test_ligue1_parse_played_aggregates_players():
    p = ligue1_parse(_l1_raw(), "m1")
    assert p["status"] == "full_time" and p["date"] == "2026-09-20 21:00" and p["round"] == 5
    assert p["referee"] == "Clément Turpin"
    assert (p["home_team"], p["away_team"]) == ("PSG", "OM")
    assert p["home_fouls"] == 10 and p["away_fouls"] == 15          # hráč, ktorý nehral, sa ignoruje
    assert p["home_corners"] == 5
    assert p["home_yellow"] == 1
    assert p["home_xg"] == 0.75
    assert p["home_possession"] == 50 and p["away_possession"] == 50   # z dotykov
    assert p["home_red"] is None                                        # 0 → prázdne (štatistika nebola)


def test_ligue1_parse_upcoming_has_no_stats():
    p = ligue1_parse(_l1_raw(period="preMatch"), "m2")
    assert p["status"] == "preMatch"
    assert p["home_fouls"] is None and p["home_possession"] is None


# ---------------------------------------------------------------------------
# Pro League (HTML so __NEXT_DATA__)
# ---------------------------------------------------------------------------

SLUG = "saison-2026-2027-jupiler-pro-league-12-club-brugge-vs-rsc-anderlecht"


def _pl_html(data: dict) -> str:
    return (f'<html><head></head><body><div id="__next"></div>'
            f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></body></html>')


def _pl_page(period="FullTime"):
    return _pl_html({"props": {"pageProps": {"data": {
        "game": {
            "date": "2026-11-01T18:30:00+01:00", "period": {"type": period},
            "gameweek": {"week": 12, "name": "Speeldag 12"},
            "referees": [{"role": {"type": "Assistant"}, "referee": {"name": "Asistent"}},
                         {"role": {"type": "Referee"}, "referee": {"name": "Lawrence Visser"}}],
            "homeTeam": {"name": "Club Brugge"}, "awayTeam": {"name": "RSC Anderlecht"},
            "homeScore": 2, "awayScore": 2, "attendance": 25000,
        },
        "stats": {"homeTeamStats": {"stats": {"wonCorners": 7, "ontargetScoringAtt": 4, "neznamy": 1}},
                  "awayTeamStats": {"stats": {"wonCorners": 3}}},
    }}}})


def test_proleague_parse_match():
    p = proleague_parse(_pl_page(), slug=SLUG)
    assert p["slug"] == SLUG and p["date"] == "2026-11-01"
    assert p["round"] == 12 and p["status"] == "FullTime"
    assert p["referee"] == "Lawrence Visser"
    assert (p["home_team"], p["away_team"], p["home_score"], p["away_score"]) == ("Club Brugge", "RSC Anderlecht", 2, 2)
    assert p["home"] == {"corners": 7, "shots_on_target": 4}     # len známe štatistiky
    assert p["away"] == {"corners": 3}


def test_proleague_slug_extraction_ignores_non_match_slugs():
    season = slug_season("2627")
    assert season == "2026-2027"
    html = _pl_html({"props": {"pageProps": {"games": [
        {"slug": SLUG},
        {"slug": "lotto-super-league-2026-2027-calendrier"},        # nie je zápas (kedysi 404)
        {"slug": SLUG.replace("2026-2027", "2025-2026")},           # iná sezóna
        {"text": f"odkaz /match/{SLUG.replace('club-brugge', 'kaa-gent')}"},
    ]}}})
    assert extract_slugs_from_next_data(html, season) == {SLUG, SLUG.replace("club-brugge", "kaa-gent")}


def test_proleague_slug_extraction_without_next_data():
    assert extract_slugs_from_next_data("<html></html>", "2026-2027") == set()


# ---------------------------------------------------------------------------
# football-data.co.uk (CSV)
# ---------------------------------------------------------------------------

FD_CSV = """Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,Referee,HS,AS,HST,AST,HF,AF,HC,AC,HY,AY,HR,AR
E0,15/08/2026,20:00,Arsenal,Chelsea,2,1,M Oliver,15,9,6,3,10,12,7,4,1,2,0,0
E0,16/08/26,15:00,Man City,Liverpool,,,,,,,,,,,,,,,
E0,,,,,,,,,,,,,,,,,,,
"""


def test_footballdata_parse_csv():
    rows = parse_csv(FD_CSV, "E0", "2026")
    assert len(rows) == 2                                   # prázdny riadok sa preskočí
    played, upcoming = rows
    assert played["match_id"] == "E0_20260815_ARSENAL_CHELSEA"
    assert played["date"] == "2026-08-15" and played["status"] == "full_time"
    assert played["referee"] == "M Oliver"
    assert (played["home_fouls"], played["away_fouls"]) == ("10", "12")
    assert (played["home_shots_on_target"], played["away_corners"]) == ("6", "4")
    assert upcoming["date"] == "2026-08-16"                # aj dvojmiestny rok
    assert upcoming["status"] == "pre_match"
    assert upcoming["home_score"] == "" and upcoming["home_fouls"] == ""


# ---------------------------------------------------------------------------
# Chance liga — rozpis kola
# ---------------------------------------------------------------------------

def test_chanceliga_schedule_round_only_main_table():
    html = """
    <table class="table"><tr>
      <td><a href="/zapas/8566-acs-zbr">Sparta — Zbrojovka</a></td>
      <td><a href="/zapas/8566-acs-zbr#stats">stats</a></td>
      <td><a href="/zapas/8567-sla-bol">Slavia — Boleslav</a></td>
    </tr></table>
    <table class="table table-sidebar"><tr><td><a href="/zapas/9999-xxx-yyy">iný zápas</a></td></tr></table>
    <table class="table"><tr><td><a href="/tym/sparta">tím</a></td></tr></table>
    """
    out = parse_schedule_round(html)
    assert sorted(m["id"] for m in out) == [8566, 8567]
    assert out[0]["url"].endswith("/zapas/8566-acs-zbr")


# ---------------------------------------------------------------------------
# ESPN — zjednotenie mien rozhodcov
# ---------------------------------------------------------------------------

def test_espn_referee_name_unified_to_known():
    from scrapers.footballdata.referees_espn import canonical_referee
    known = {"Jon González Esteban", "Ricardo de Burgos", "Alejandro Hernández Hernández",
             "Francisco Hernández Maeso", "Víctor García Verdura", ""}
    assert canonical_referee("Jon Ander González Esteban", known) == "Jon González Esteban"
    assert canonical_referee("Ricardo de Burgos Bengoetxea", known) == "Ricardo de Burgos"
    assert canonical_referee("Alejandro José Hernández Hernández", known) == "Alejandro Hernández Hernández"
    assert canonical_referee("Victor García Verdura", known) == "Víctor García Verdura"     # diakritika
    assert canonical_referee("Nový Rozhodca", known) == "Nový Rozhodca"                     # neznámy ostane
    assert canonical_referee("Esteban González Jon", known) == "Esteban González Jon"       # iné poradie nie
