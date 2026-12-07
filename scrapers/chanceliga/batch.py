"""
Chance liga (chanceliga.cz) — dávkové sťahovanie sezóny do data/chanceliga_{sezóna}/.

Použitie:
    python -m scrapers.chanceliga.batch update              # všetko: obnova, nové zápasy, rozhodcovia, CSV
    python -m scrapers.chanceliga.batch season              # celý rozpis sezóny (aj budúce zápasy)
    python -m scrapers.chanceliga.batch listing             # len ~40 zápasov zo stránky /zapasy
    python -m scrapers.chanceliga.batch referees            # rozhodcovia najbližších kôl z delegácií
    python -m scrapers.chanceliga.batch export-csv
Všetky príkazy berú --season 2627 (default: aktuálna sezóna).
"""

import json
import re
import time
import csv
import argparse
import logging
from pathlib import Path
from typing import Optional

import requests
import pandas as pd
from bs4 import BeautifulSoup

from scrapers.chanceliga.scraper import fetch_html, parse_match, HEADERS
from common.logs import setup_logging
from common.schema import normalize_rows, with_status_column
from common.seasons import CURRENT_SEASON, code_from_dir, league_dir, start_year
from scrapers.window import DAYS_AHEAD

logger = logging.getLogger(__name__)

BASE_URL = "https://www.chanceliga.cz"
LISTING_URL = f"{BASE_URL}/zapasy"
RATE_LIMIT_SLEEP = 1.5
LEAGUE_KEY = "chanceliga"


def data_dir_for(season: str) -> Path:
    return league_dir(LEAGUE_KEY, season)


# ---------------------------------------------------------------------------
# 1. OBJAVENIE ZÁPASOV
# ---------------------------------------------------------------------------

def discover_from_listing() -> list[dict]:
    """
    Stiahne stránku /zapasy a extrahuje linky na zápasy.
    Vracia max ~40 zápasov (stránka ignoruje parametre stránkovania).
    """
    try:
        html = fetch_html(LISTING_URL)
    except requests.HTTPError as e:
        logger.error("HTTP chyba pri /zapasy: %s", e)
        return []

    soup = BeautifulSoup(html, "html.parser")
    matches = []
    seen_ids: set[int] = set()

    for a in soup.select("a[href*='/zapas/']"):
        if a.find_parent(class_="boxes-stats__container"):   # rekordy: odkazy na zápasy spred rokov
            continue
        href = a["href"]
        m = re.search(r"/zapas/(\d+)", href)
        if not m:
            continue
        mid = int(m.group(1))
        if mid in seen_ids:
            continue
        seen_ids.add(mid)

        url = BASE_URL + href if href.startswith("/") else href
        link_text = a.get_text(strip=True)
        score_m = re.search(r"(\d+)\s*:\s*(\d+)", link_text)
        finished = bool(score_m)

        matches.append({
            "id": mid,
            "url": url,
            "finished": finished,
        })

    logger.info("Zo stránky zoznam: %d zápasov", len(matches))
    return matches


def _schedule_url(season: str, stage: int, rnd: int) -> str:
    # URL rozpisu používa rok konca sezóny: 2026/27 → /rozpis-zapasu/2027
    return f"{BASE_URL}/rozpis-zapasu/{start_year(season) + 1}?id_stage={stage}&month=0&round={rnd}&type=1"


def parse_schedule_round(html: str) -> list[dict]:
    """Zápasy jedného kola z hlavnej tabuľky rozpisu (bez bočného panela s inými zápasmi)."""
    soup = BeautifulSoup(html, "html.parser")
    matches: dict[int, dict] = {}
    for table in soup.select("table"):
        if table.get("class") != ["table"]:
            continue
        for a in table.select("a[href*='/zapas/']"):
            m = re.search(r"/zapas/(\d+)-[a-z0-9-]+", a["href"])
            if not m:
                continue
            mid = int(m.group(1))
            matches.setdefault(mid, {"id": mid, "url": BASE_URL + m.group(0)})
    return list(matches.values())


def discover_season(season: str = CURRENT_SEASON, max_stages: int = 4, max_rounds: int = 40) -> list[dict]:
    """Celý rozpis sezóny zo stránky /rozpis-zapasu, kolo po kole.
    Fáza (stage) 1 = základná časť, ďalšie = nadstavba. Fáza končí prvým prázdnym kolom."""
    found: dict[int, dict] = {}
    for stage in range(1, max_stages + 1):
        n_stage = 0
        for rnd in range(1, max_rounds + 1):
            try:
                rows = parse_schedule_round(fetch_html(_schedule_url(season, stage, rnd)))
            except requests.HTTPError as e:
                logger.warning("Rozpis fáza %d kolo %d: %s", stage, rnd, e)
                break
            time.sleep(RATE_LIMIT_SLEEP / 2)
            if not rows:
                break
            for r in rows:
                r["stage"] = stage
                found.setdefault(r["id"], r)
            n_stage += len(rows)
        logger.info("Rozpis %s fáza %d: %d zápasov", season, stage, n_stage)
        if n_stage == 0:
            break
    return sorted(found.values(), key=lambda m: m["id"])


# ---------------------------------------------------------------------------
# 2. DÁVKOVÉ SŤAHOVANIE
# ---------------------------------------------------------------------------

def _load_blacklist(data_dir: Path) -> set:
    path = Path(data_dir) / "blacklist.json"
    if not path.exists():
        return set()
    with open(path, encoding="utf-8") as f:
        return {str(x) for x in json.load(f)}


def fetch_matches(
    matches: list[dict],
    data_dir: Path,
    only_finished: bool = True,
) -> tuple[int, int, int]:
    """
    Stiahne a sparsuje zápasy zo zoznamu.
    Vracia (stiahnuté, preskočené, chyby).
    """
    data_dir = Path(data_dir)
    html_dir = data_dir / "html"
    json_dir = data_dir / "json"
    html_dir.mkdir(parents=True, exist_ok=True)
    json_dir.mkdir(parents=True, exist_ok=True)

    if only_finished:
        to_fetch = [m for m in matches if m.get("finished", True)]
    else:
        to_fetch = matches

    blacklist = _load_blacklist(data_dir)
    downloaded = skipped = errors = 0

    for match in to_fetch:
        mid = match["id"]
        if str(mid) in blacklist:
            skipped += 1
            continue
        json_path = json_dir / f"{mid}.json"
        html_path = html_dir / f"{mid}.html"

        if json_path.exists():
            skipped += 1
            continue

        url = match["url"]
        logger.info("Sťahujem %d: %s", mid, url)

        try:
            if html_path.exists():
                html = html_path.read_text(encoding="utf-8")
            else:
                html = fetch_html(url)
                html_path.write_text(html, encoding="utf-8")
                time.sleep(RATE_LIMIT_SLEEP)

            data = parse_match(html, url)
            data["match_id"] = mid

            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            downloaded += 1
        except Exception as e:
            logger.error("CHYBA %d: %s", mid, e)
            errors += 1

    logger.info("Hotovo. Stiahnuté: %d, preskočené: %d, chyby: %d",
                downloaded, skipped, errors)
    return downloaded, skipped, errors


def _has_placeholder_teams(meta: dict) -> bool:
    """Vráti True ak zápas má placeholder mená tímov (napr. 'vítěz 7/10')."""
    for key in ("home_team", "away_team"):
        val = meta.get(key, "")
        if val and val.startswith("vítěz"):
            return True
    return False


def refresh_recent(data_dir: Path, days_back: int = 14) -> tuple[int, int]:
    """
    Znovu stiahne JSON pre:
      - MINULÉ zápasy bez výsledku (home_score = None), v okne posledných <days_back> dní
      - BUDÚCE zápasy s placeholder názvami tímov (napr. 'vítěz 7/10'), kým nie sú tímy známe
      - zápasy v najbližších DAYS_AHEAD dňoch (termín, rozhodca)
    Vracia (obnovené, chyby).
    """
    from datetime import datetime, timedelta
    from dateutil import parser as dateparser

    data_dir = Path(data_dir)
    json_dir = data_dir / "json"
    html_dir = data_dir / "html"
    index_path = data_dir / "matches_index.json"

    if not index_path.exists():
        return 0, 0

    with open(index_path, encoding="utf-8") as f:
        matches = json.load(f)

    now = datetime.now()
    lookback = now - timedelta(days=days_back)
    refreshed = 0
    errors = 0

    for m in matches:
        mid = m["id"]
        json_path = json_dir / f"{mid}.json"

        if not json_path.exists():
            continue

        with open(json_path, encoding="utf-8") as f:
            d = json.load(f)

        meta = d.get("meta", {})

        # Preskočí zápasy, ktoré už majú výsledok aj skutočné mená tímov
        if meta.get("home_score") is not None and not _has_placeholder_teams(meta):
            continue

        date_str = meta.get("date", m.get("date", ""))
        if date_str:
            try:
                match_date = dateparser.parse(date_str, dayfirst=True)
                if match_date:
                    is_future = match_date > now
                    in_lookback_window = lookback <= match_date <= now
                    # Budúce zápasy s placeholder tímami: refreshni kým tímy nie sú známe
                    if is_future and (_has_placeholder_teams(meta)
                                      or match_date <= now + timedelta(days=DAYS_AHEAD)):
                        pass  # pokračuj — mená tímov, termín alebo rozhodca sa mohli zmeniť
                    # Minulé zápasy bez výsledku: len v lookback okne
                    elif not is_future and in_lookback_window:
                        pass  # pokračuj
                    else:
                        continue
            except Exception:
                pass
        elif not date_str:
            # Ak nie je dátum, preskočíme — nepoznáme kedy sa hral
            continue

        html_path = html_dir / f"{mid}.html"
        if html_path.exists():
            html_path.unlink()

        url = m.get("url", "")
        try:
            html = fetch_html(url)
            html_path.write_text(html, encoding="utf-8")
            data = parse_match(html, url)
            data["match_id"] = mid
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            refreshed += 1
            time.sleep(RATE_LIMIT_SLEEP)
        except Exception as e:
            logger.error("CHYBA refresh %d: %s", mid, e)
            errors += 1

    return refreshed, errors


# ---------------------------------------------------------------------------
# 2b. DELEGÁCIE ROZHODCOV
# ---------------------------------------------------------------------------

DELEGATION_URL = f"{BASE_URL}/delegace-rozhodcich"


def _short_referee_name(full_name: str) -> str:
    """'Stanislav Volek' → 'S. Volek' (formát, aký je v detaile zápasu)."""
    parts = full_name.split()
    if len(parts) < 2:
        return full_name.strip()
    return f"{parts[0][0]}. {' '.join(parts[1:])}"


def parse_delegations(html: str) -> dict[int, str]:
    """Z HTML stránky delegácií vráti {match_id: hlavný rozhodca} (len vyplnené)."""
    soup = BeautifulSoup(html, "html.parser")
    result: dict[int, str] = {}
    for row in soup.select("tr"):
        link = row.select_one("td.game a[href*='/zapas/']")
        refs = row.select_one("td.referees")
        if not link or not refs:
            continue
        m = re.search(r"/zapas/(\d+)", link["href"])
        if not m:
            continue
        for div in refs.find_all("div"):
            label = div.find("strong")
            if label and label.get_text(strip=True).startswith("Hlavní rozhodčí"):
                name = div.get_text(" ", strip=True).replace(label.get_text(strip=True), "", 1).strip()
                if name:
                    result[int(m.group(1))] = _short_referee_name(name)
                break
    return result


def _round_number(round_str: str) -> Optional[int]:
    m = re.match(r"\s*(\d+)\.\s*kolo", round_str or "")
    return int(m.group(1)) if m else None


def update_referees_from_delegation(data_dir: Path, max_rounds: int = 2) -> tuple[int, int]:
    """
    Doplní hlavného rozhodcu do JSON neodohraných zápasov zo stránky
    /delegace-rozhodcich. Kontroluje najbližších <max_rounds> kôl, ktoré
    majú aspoň jeden neodohraný zápas.
    Vracia (aktualizované, stále bez rozhodcu v kontrolovaných kolách).
    """
    data_dir = Path(data_dir)
    json_dir = data_dir / "json"
    pending: dict[int, list[Path]] = {}  # kolo → JSON súbory neodohraných zápasov

    for path in json_dir.glob("*.json"):
        with open(path, encoding="utf-8") as f:
            meta = json.load(f).get("meta", {})
        if meta.get("home_score") is not None:
            continue
        rnd = _round_number(meta.get("round", ""))
        if rnd is not None:
            pending.setdefault(rnd, []).append(path)

    updated = missing = 0
    for rnd in sorted(pending)[:max_rounds]:
        try:
            delegations = parse_delegations(fetch_html(f"{DELEGATION_URL}?round={rnd}"))
        except requests.RequestException as e:
            logger.error("Delegácie %d. kolo: %s", rnd, e)
            missing += len(pending[rnd])
            continue
        time.sleep(RATE_LIMIT_SLEEP)

        for path in pending[rnd]:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            mid = data.get("match_id") or int(path.stem)
            referee = delegations.get(int(mid))
            if not referee:
                missing += 1
                continue
            if data["meta"].get("referee") != referee:
                data["meta"]["referee"] = referee
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                updated += 1
                logger.info("%d. kolo, zápas %s: rozhodca %s", rnd, mid, referee)

    logger.info("Delegácie: aktualizované %d, bez rozhodcu %d", updated, missing)
    return updated, missing


def _load_or_create_index(data_dir: Path, matches: list[dict]) -> list[dict]:
    index_path = data_dir / "matches_index.json"
    if index_path.exists():
        with open(index_path, encoding="utf-8") as f:
            existing = {m["id"]: m for m in json.load(f)}
        for m in matches:
            existing.setdefault(m["id"], m)
        merged = list(existing.values())
    else:
        merged = matches

    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    return merged


# ---------------------------------------------------------------------------
# 3. EXPORT CSV
# ---------------------------------------------------------------------------

def _season_from_date(date_str: str) -> Optional[int]:
    try:
        parts = date_str.split(" ")[0].split("/")
        month, year = int(parts[1]), int(parts[2])
        return year if month >= 7 else year - 1
    except Exception:
        return None


def _stat_val(stats: dict, key: str, side: str) -> Optional[float]:
    total = stats.get("total", stats)
    entry = total.get(key)
    if isinstance(entry, dict):
        return entry.get(side)
    return None


def export_csv(data_dir: Path) -> int:
    """matches.csv z odohraných zápasov v json/. Vracia počet riadkov."""
    data_dir = Path(data_dir)
    json_dir = data_dir / "json"
    matches_csv = data_dir / "matches.csv"

    fields = [
        "match_id", "date", "season", "round", "referee",
        "home_team", "away_team", "home_score", "away_score",
        "home_xg", "away_xg",
        "home_shots", "away_shots",
        "home_shots_on_target", "away_shots_on_target",
        "home_corners", "away_corners",
        "home_fouls", "away_fouls",
        "home_yellow", "away_yellow",
        "home_red", "away_red",
        "home_possession", "away_possession",
        "home_offsides", "away_offsides",
        "attendance",
    ]
    fields = with_status_column(fields)
    rows: list[dict] = []
    blacklist = _load_blacklist(data_dir)
    # Do CSV idú len zápasy sezóny priečinka (data/chanceliga_2627 → 2026),
    # aby sa sem nedostali staré zápasy zo zabudnutých JSON-ov.
    code = code_from_dir(data_dir)
    expected_season = start_year(code) if code else None
    for json_path in sorted(json_dir.glob("*.json")):
        if json_path.stem in blacklist:
            continue
        try:
            with open(json_path, encoding="utf-8") as f:
                d = json.load(f)
        except Exception as e:
            logger.warning("Preskočený %s: %s", json_path.name, e)
            continue

        meta = d.get("meta", {})
        if meta.get("home_score") is None:
            continue
        stats = d.get("stats", {})
        # Preskočí zápasy kde chýbajú všetky hlavné štatistiky (nedohrané/neúplné)
        total = stats.get("total", stats)
        if not any(total.get(k) for k in ("fouls", "corners", "shots_on_target")):
            continue

        match_season = _season_from_date(meta.get("date", ""))
        if expected_season is not None and match_season != expected_season:
            logger.warning("Preskočený %s: zápas zo sezóny %s, nie %s",
                           json_path.name, match_season, expected_season)
            continue

        rows.append({
            "match_id":           d.get("match_id"),
            "date":               meta.get("date", ""),
            "season":             match_season,
            "round":              meta.get("round", ""),
            "referee":            meta.get("referee", ""),
            "home_team":          meta.get("home_team", ""),
            "away_team":          meta.get("away_team", ""),
            "home_score":         meta.get("home_score"),
            "away_score":         meta.get("away_score"),
            "home_xg":            _stat_val(stats, "xg",               "home"),
            "away_xg":            _stat_val(stats, "xg",               "away"),
            "home_shots":         _stat_val(stats, "shots",            "home"),
            "away_shots":         _stat_val(stats, "shots",            "away"),
            "home_shots_on_target": _stat_val(stats, "shots_on_target","home"),
            "away_shots_on_target": _stat_val(stats, "shots_on_target","away"),
            "home_corners":       _stat_val(stats, "corners",          "home"),
            "away_corners":       _stat_val(stats, "corners",          "away"),
            "home_fouls":         _stat_val(stats, "fouls",            "home"),
            "away_fouls":         _stat_val(stats, "fouls",            "away"),
            "home_yellow":        _stat_val(stats, "yellow_cards",     "home"),
            "away_yellow":        _stat_val(stats, "yellow_cards",     "away"),
            "home_red":           _stat_val(stats, "red_cards",        "home"),
            "away_red":           _stat_val(stats, "red_cards",        "away"),
            "home_possession":    _stat_val(stats, "possession",       "home"),
            "away_possession":    _stat_val(stats, "possession",       "away"),
            "home_offsides":      _stat_val(stats, "offsides",         "home"),
            "away_offsides":      _stat_val(stats, "offsides",         "away"),
            "attendance":         meta.get("attendance"),
        })

    with open(matches_csv, "w", newline="", encoding="utf-8") as mf:
        writer = csv.DictWriter(mf, fieldnames=fields)
        writer.writeheader()
        writer.writerows(normalize_rows(rows, code_from_dir(data_dir)))
    logger.info("CSV exportovaný: %s (%d riadkov)", matches_csv, len(rows))

    overrides_path = data_dir / "overrides.csv"
    if overrides_path.exists():
        df = pd.read_csv(matches_csv)
        ov = pd.read_csv(overrides_path)
        for _, row in ov.iterrows():
            mask = df["match_id"] == row["match_id"]
            for col in ov.columns:
                if col == "match_id":
                    continue
                if col in df.columns:
                    df.loc[mask & df[col].isna(), col] = row[col]
        df.to_csv(matches_csv, index=False)
        logger.info("Overrides aplikované z %s", overrides_path)
    return len(rows)


# ---------------------------------------------------------------------------
# 4. CELÁ AKTUALIZÁCIA (pre apku)
# ---------------------------------------------------------------------------

def update(season: str = CURRENT_SEASON) -> dict:
    """Obnoví nedávne zápasy, stiahne nové z /zapasy, doplní rozhodcov a exportuje CSV.
    Vracia {"refreshed", "fetched", "errors", "referees_updated", "referees_missing", "rows"}."""
    d = data_dir_for(season)
    d.mkdir(parents=True, exist_ok=True)
    refreshed, refresh_errors = refresh_recent(d)
    merged = _load_or_create_index(d, discover_from_listing())
    fetched, _, fetch_errors = fetch_matches(merged, d, only_finished=False)
    refs_updated, refs_missing = update_referees_from_delegation(d)
    rows = export_csv(d)
    return {"refreshed": refreshed, "fetched": fetched, "errors": refresh_errors + fetch_errors,
            "referees_updated": refs_updated, "referees_missing": refs_missing, "rows": rows}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Chance liga batch scraper")
    parser.add_argument("cmd", choices=["update", "season", "listing", "referees", "export-csv"])
    parser.add_argument("--season", default=CURRENT_SEASON, help="Sezóna, napr. 2627 = 2026/27")
    parser.add_argument("--rounds", type=int, default=2, help="referees: počet najbližších kôl")
    args = parser.parse_args()
    d = data_dir_for(args.season)
    d.mkdir(parents=True, exist_ok=True)

    if args.cmd == "update":
        logger.info("Výsledok: %s", update(args.season))
    elif args.cmd in ("season", "listing"):
        found = discover_season(args.season) if args.cmd == "season" else discover_from_listing()
        fetch_matches(_load_or_create_index(d, found), d, only_finished=False)
        export_csv(d)
    elif args.cmd == "referees":
        update_referees_from_delegation(d, max_rounds=args.rounds)
    elif args.cmd == "export-csv":
        export_csv(d)


if __name__ == "__main__":
    main()
