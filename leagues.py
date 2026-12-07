"""
Register líg — jediné miesto, kde je opísané, ako sa ktorá liga správa.

Apka aj nástroje sa pýtajú registra (zdroj dát, ako sa aktualizuje, či sa rozhodca
vyberá ručne …) namiesto toho, aby hádali podľa názvu priečinka.

Pridanie ligy: doplň League(...) do LEAGUES a funkciu _update_<liga>.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from common.seasons import CURRENT_SEASON, DATA_ROOT, code_from_dir, label, league_dir


@dataclass
class UpdateResult:
    """Výsledok aktualizácie ligy pre zobrazenie v apke."""
    message: str
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class League:
    key: str                 # názov priečinka bez sezóny, napr. "premier_league"
    name: str                # "Premier League"
    flag: str
    source: str              # odkiaľ sú dáta (zobrazí sa v apke)
    # Ako sú uložené budúce zápasy:
    #   "index"     json/{id}.json + matches_index.json   (Niké liga, Chance liga)
    #   "flat_json" {id}.json priamo v priečinku         (Eredivisie, Ligue 1, Pro League)
    #   "csv"       matches.csv + fixtures.csv (status=pre_match)   (football-data.co.uk + .org)
    layout: str
    manual_only: bool        # apka ponúka ručný výber tímov namiesto zoznamu budúcich zápasov
    referee_select: bool     # pri budúcom zápase bez rozhodcu sa dá vybrať ručne
    update_cli: str          # príkaz na aktualizáciu z príkazového riadku
    updater: Callable[[str], UpdateResult]
    referee_action: tuple[str, Callable[[Path], UpdateResult]] | None = None  # (popis tlačidla, funkcia)

    def data_dir(self, season: str) -> Path:
        return league_dir(self.key, season)

    def label(self, season: str) -> str:
        return f"{self.name} {label(season)[2:]} {self.flag}"   # "Premier League 26/27 🏴"

    @staticmethod
    def can_update(season: str) -> bool:
        """Zdroje väčšinou vracajú len aktuálnu sezónu — staršie sezóny sú uzavreté."""
        return season == CURRENT_SEASON

    def update(self, season: str) -> UpdateResult:
        if not self.can_update(season):
            return UpdateResult("", [f"Sezóna {label(season)} je uzavretá — aktualizovať sa dá len {label(CURRENT_SEASON)}."])
        try:
            return self.updater(season)
        except Exception as exc:  # chyba siete / zmena webu — ukáž ju v apke, nespadni
            return UpdateResult("", [f"{type(exc).__name__}: {exc}"])


# ---------------------------------------------------------------------------
# Aktualizačné funkcie (importy až pri volaní — apka sa načíta rýchlo)
# ---------------------------------------------------------------------------

def _errors(n: int, what: str) -> list[str]:
    return [f"{n} chýb pri {what} (podrobnosti v logu)"] if n else []


def _update_nikeliga(season: str) -> UpdateResult:
    from scrapers.nikeliga.batch import update
    r = update(season)
    return UpdateResult(f"Obnovené: {r['refreshed']}, nové: {r['fetched']}, zápasov v CSV: {r['rows']}.",
                        _errors(r["errors"], "sťahovaní"))


def _nikeliga_referees(data_dir: Path) -> UpdateResult:
    from scrapers.nikeliga.referees import patch_referees
    updated, not_found = patch_referees(data_dir)
    return UpdateResult(f"Rozhodcov aktualizovaných: {updated}" + (f", nenájdených: {not_found}" if not_found else "") + ".")


def _update_chanceliga(season: str) -> UpdateResult:
    from scrapers.chanceliga.batch import update
    r = update(season)
    return UpdateResult(f"Obnovené: {r['refreshed']}, nové: {r['fetched']}, zápasov v CSV: {r['rows']}. "
                        f"Rozhodcovia: doplnení {r['referees_updated']}, ešte nezverejnení {r['referees_missing']}.",
                        _errors(r["errors"], "sťahovaní"))


def _json_updater(module: str, name: str) -> Callable[[str], UpdateResult]:
    """Eredivisie / Ligue 1 / Pro League: scraper.update() + to_csv.export_csv()."""
    def run(season: str) -> UpdateResult:
        import importlib
        scraper = importlib.import_module(f"scrapers.{module}.scraper")
        to_csv = importlib.import_module(f"scrapers.{module}.to_csv")
        r = scraper.update(season)
        rows = to_csv.export_csv(season)
        return UpdateResult(f"{name}: stiahnuté {r['fetched']}, zápasov v CSV: {rows}.",
                            _errors(r["errors"], "sťahovaní zápasov"))
    return run


# football-data.co.uk kód → (football-data.org kód pre rozhodcov, ESPN kód ako druhý zdroj)
_FD_REFEREES = {"E0": (None, None), "D1": ("BL1", None), "SP1": ("PD", "esp.1"),
                "I1": ("SA", None), "P1": ("PPL", "por.1"), "T1": (None, "tur.1")}


def _footballdata_updater(code: str) -> Callable[[str], UpdateResult]:
    def run(season: str) -> UpdateResult:
        from scrapers.footballdata.scraper import update_league
        stats = update_league(code, season)
        msg = f"Zápasov: {stats['matches']} (odohraných {stats['played']}), so sudcom {stats['with_referee']}."
        errors = []
        try:   # football-data.co.uk nemá rozpis budúcich zápasov → football-data.org (Turecko: ESPN)
            if code == "T1":
                from scrapers.espn.season import update_fixtures_for
                fx = update_fixtures_for("super_lig", "tur.1", "T1", season)
            else:
                from scrapers.footballdata.fixtures import update_fixtures
                fx = update_fixtures(code, season)
            msg += f" Rozpis: {fx['fixtures']} budúcich zápasov."
            if fx["unknown_teams"]:
                errors.append("Rozpis: nepreložené tímy " + ", ".join(fx["unknown_teams"]))
        except Exception as exc:
            errors.append(f"Rozpis football-data.org: {exc}")
        fdorg_code, espn_code = _FD_REFEREES[code]
        if fdorg_code:   # football-data.co.uk má rozhodcov len pre Premier League
            try:
                from scrapers.footballdata.referees_fdorg import patch_league
                filled, _, _ = patch_league(fdorg_code, dry_run=False, season=season)
                msg += f" Doplnení rozhodcovia (football-data.org): {filled}."
            except Exception as exc:
                errors.append(f"Rozhodcovia football-data.org: {exc}")
        if espn_code:   # football-data.org niektoré zápasy nemá (napr. prvé kolá La Ligy)
            try:
                from scrapers.footballdata.referees_espn import patch_league as espn_patch
                filled, _, _ = espn_patch(espn_code, dry_run=False, season=season)
                msg += f" Doplnení rozhodcovia (ESPN): {filled}."
            except Exception as exc:
                errors.append(f"Rozhodcovia ESPN: {exc}")
        try:   # football-data.co.uk ofsajdy neuvádza → ESPN
            from scrapers.footballdata.offsides_espn import patch_offsides
            off = patch_offsides(code, season)
            msg += f" Doplnené ofsajdy (ESPN): {off['filled']}, bez nich ostáva {off['missing']}."
            if off["unknown_teams"]:
                errors.append("Ofsajdy: nepreložené tímy " + ", ".join(off["unknown_teams"]))
        except Exception as exc:
            errors.append(f"Ofsajdy ESPN: {exc}")
        return UpdateResult(msg, errors)
    return run


def _update_eliteserien(season: str) -> UpdateResult:
    from scrapers.espn.season import update_league
    r = update_league("eliteserien", season)
    return UpdateResult(f"Odohraných: {r['played']} (nových {r['new']}), so sudcom {r['with_referee']}. "
                        f"Rozpis: {r['fixtures']} budúcich zápasov.")


def _fd(key: str, name: str, flag: str, code: str) -> League:
    # Rozhodcovia sa nominujú pár dní pred zápasom → pri rozpise sa dajú vybrať ručne.
    fixtures = ("python -m scrapers.espn.season --turkey-fixtures && "
                "python -m scrapers.footballdata.referees_espn --league tur.1" if code == "T1"
                else f"python -m scrapers.footballdata.fixtures --league {code}")
    source = "football-data.co.uk + ESPN" if code == "T1" else "football-data.co.uk + football-data.org"
    return League(key, name, flag, source, "csv", manual_only=False, referee_select=True,
                  update_cli=(f"python -m scrapers.footballdata.scraper --league {code} && {fixtures} && "
                              f"python -m scrapers.footballdata.offsides_espn --league {code}"),
                  updater=_footballdata_updater(code))


LEAGUES: list[League] = [
    League("nikeliga", "Niké liga", "🇸🇰", "nikeliga.sk", "index", manual_only=False, referee_select=False,
           update_cli="python -m scrapers.nikeliga.batch update", updater=_update_nikeliga,
           referee_action=("Aktualizovať rozhodcov (PDF SFZ)", _nikeliga_referees)),
    League("chanceliga", "Chance liga", "🇨🇿", "chanceliga.cz", "index", manual_only=False, referee_select=True,
           update_cli="python -m scrapers.chanceliga.batch update", updater=_update_chanceliga),
    League("eredivisie", "Eredivisie", "🇳🇱", "eredivisie.nl", "flat_json", manual_only=True, referee_select=True,
           update_cli="python -m scrapers.eredivisie.scraper && python -m scrapers.eredivisie.to_csv",
           updater=_json_updater("eredivisie", "Eredivisie")),
    League("ligue1", "Ligue 1", "🇫🇷", "ligue1.com", "flat_json", manual_only=True, referee_select=True,
           update_cli="python -m scrapers.ligue1.scraper && python -m scrapers.ligue1.to_csv",
           updater=_json_updater("ligue1", "Ligue 1")),
    League("proleague", "Jupiler Pro League", "🇧🇪", "proleague.be", "flat_json", manual_only=True, referee_select=False,
           update_cli="python -m scrapers.proleague.scraper && python -m scrapers.proleague.to_csv",
           updater=_json_updater("proleague", "Pro League")),
    _fd("premier_league", "Premier League", "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "E0"),
    _fd("bundesliga", "Bundesliga", "🇩🇪", "D1"),
    _fd("la_liga", "La Liga", "🇪🇸", "SP1"),
    _fd("serie_a", "Serie A", "🇮🇹", "I1"),
    _fd("primeira_liga", "Primeira Liga", "🇵🇹", "P1"),
    _fd("super_lig", "Süper Lig", "🇹🇷", "T1"),
    # kalendárna sezóna: priečinok _2627 = rok 2026
    League("eliteserien", "Eliteserien", "🇳🇴", "ESPN", "csv", manual_only=False, referee_select=True,
           update_cli="python -m scrapers.espn.season", updater=_update_eliteserien),
]

BY_KEY: dict[str, League] = {lg.key: lg for lg in LEAGUES}


def available() -> list[tuple[League, str]]:
    """(liga, sezóna) pre všetky priečinky, ktoré existujú — najprv novšie sezóny, poradie líg podľa LEAGUES."""
    out = []
    for lg in LEAGUES:
        seasons = sorted((code_from_dir(p) for p in DATA_ROOT.glob(f"{lg.key}_*") if p.is_dir() and code_from_dir(p)),
                         reverse=True)
        out.extend((lg, s) for s in seasons)
    return out


def from_dir(data_dir: Path | str) -> tuple[League, str] | None:
    """data/premier_league_2627 → (Premier League, '2627'); None pre neznámy priečinok."""
    name = Path(data_dir).name
    code = code_from_dir(name)
    if not code:
        return None
    lg = BY_KEY.get(name[: -len(code) - 1])
    return (lg, code) if lg else None
