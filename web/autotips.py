"""
Automatický zápis tipov zo stránky do tips.csv (vyhodnotí ich model.tips.settle_tips pri ďalších behoch).

Dve skupiny (stĺpec recommendation v tips.csv):
  "recommend" = Najlepšie tipy: to isté, čo ukazuje sekcia na stránke — overené trhy, edge od
                EDGE_RECOMMEND_MIN, zároveň edge len z dát tejto sezóny od BEST_ALT_MIN_EDGE a kurz
                najviac BEST_MAX_ODDS (bez hornej hranice a bez limitu počtu). Poradie: najprv tie,
                ktoré držia aj bez minulej sezóny, potom podľa edge.
  "watch"     = Value tipy: ostatné stávky s edge od VALUE_MIN_EDGE a kurzom najviac
                VALUE_MAX_ODDS, zo všetkých trhov.
Na jednom zápase môže byť viac trhov, ale pri stávkach nad/pod je na jeden trh zápasu v každej
skupine najviac jeden tip. V oboch skupinách naraz je trh len vtedy, keď strop kurzu presunul stávku
s vyšším edge do value a medzi najlepšie sa dostala ďalšia z toho istého trhu.
Stávky 1X2 tento limit nemajú a do limitu nad/pod sa nerátajú.
Záverečný kurz: kým je tip čakajúci, neskoršie odpísanie kurzov tej istej kancelárie najviac
CLOSING_MAX_HOURS pred výkopom sa k nemu doplní samo (update_closing).
Pri viacerých kanceláriách sa berie vyšší kurz a zapíše sa jej názov.
Vklad je vždy AUTO_STAKE. Každé odpísanie kurzov (jeho čas "fetched") sa zapíše iba raz, takže
opakované spustenie nepridáva horšie tipy, keď sa lepšie zápasy medzitým odohrajú. Kurzy sa
dopĺňajú po častiach: tipy sa zapisujú len zo zápasov prečítaných od posledného zápisu.
Zapísaný tip sa už nemení (kurz a pravdepodobnosť z času zápisu). Tipuje sa z prvých kurzov, po trhoch:
keď má zápas tip od kancelárie, jej neskoršie čítania už nič nezapíšu ani nenahradia na trhoch, ktorých
kurzy sa už raz posudzovali (len doplnia záverečný kurz). Trh, ktorý pri zápase pribudne až neskôr,
dostane tipy z prvého čítania, v ktorom sa objaví. Posúdené trhy sú v auto_tipy.json pod "seen".
Najlepší tip môže nahradiť čakajúci value tip iba v tom istom zápise alebo ak ho prinesie iná kancelária.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd

import config
from common.schema import parse_match_date
from leagues import BY_KEY
from model.policy import RECOMMEND, WATCH, classify_bet
from model.version import model_version, rules_version
from model.tips import (MAX_DATE_SHIFT, TIPS_CSV_NAME, _ensure_schema, _tip_id, load_tips, save_tips,
                        set_closing_odds)

logger = logging.getLogger(__name__)

STATE_NAME = "auto_tipy.json"
REFEREE_MARKETS = ("fouls", "yellow_cards")     # bez rozhodcu sa na ne tip nezapisuje (rovnako web/template.html)


def _waits_for_referee(match: dict, market: str) -> bool:
    return market in REFEREE_MARKETS and not match.get("referee")


def _kickoff(date: str) -> datetime | None:
    kickoff = parse_match_date(date)
    if kickoff and (kickoff.hour, kickoff.minute) == (23, 59):   # čas neznámy: počíta sa ako poludnie
        kickoff = kickoff.replace(hour=12, minute=0)
    return kickoff


def candidates(payload: dict, now: datetime) -> list[dict]:
    """Všetky stávky s kurzom a edge od hranice na zápasoch, ktoré sa ešte nezačali."""
    book = payload.get("book") or {}
    odds, alt = book.get("odds", {}), book.get("alt", {})
    source = book.get("src", {})
    per_book = {b["name"]: b["odds"] for b in book.get("books", [])}
    matches, probs = {}, {}
    for league in payload["leagues"]:
        for m in league["matches"]:
            kickoff = _kickoff(m["date"])
            if kickoff is None or kickoff <= now:
                continue
            matches[m["id"]] = (league["key"], m)
            for market, data in m["markets"].items():
                for bet_type in ("total", "home", "away"):
                    for line, p_over, p_under in data.get(bet_type, []):
                        probs[f"{m['id']}|{market}|{bet_type}|O{line}"] = p_over
                        probs[f"{m['id']}|{market}|{bet_type}|U{line}"] = p_under
                for k, p in data.get("x12", {}).items():
                    probs[f"{m['id']}|{market}|1x2|{k}"] = p

    out, version, rules = [], model_version(), rules_version()
    for key, price in odds.items():
        match_id, market, bet_type, selection = key.split("|")
        if match_id not in matches or key not in probs or not price > 1.01:
            continue
        if _waits_for_referee(matches[match_id][1], market):
            continue
        p = probs[key]
        edge = p * price - 1
        if edge < min(config.EDGE_RECOMMEND_MIN, config.VALUE_MIN_EDGE):
            continue
        league_key, m = matches[match_id]
        x12 = bet_type == "1x2"
        direction = selection if x12 else selection[0]
        line = 0 if x12 else float(selection[1:])
        base = f"{match_id}|{market}|{bet_type}|"
        name = source.get(key, book.get("name", ""))
        same_book = per_book.get(name, odds)        # opačné strany musia byť od tej istej kancelárie
        alt_edge = alt[key] * price - 1 if key in alt else None
        if x12:
            other = ";".join(f"{k}={same_book[base + k]}" for k in ("1", "X", "2") if k != direction and base + k in same_book)
        else:
            opposite = "U" if direction == "O" else "O"
            other_price = same_book.get(base + opposite + selection[1:])
            other = f"{opposite}={other_price}" if other_price else ""
        cls = classify_bet(market, bet_type, direction, p, edge)
        flag = cls.flag or ("veľký edge" if edge > config.EDGE_SANITY_MAX else "")
        out.append({
            # 1X2 nemá limit "jeden tip na trh": každá stávka je vlastná skupina
            "league": league_key, "group": key if x12 else f"{match_id}|{market}", "key": key,
            # "strong" = spĺňa všetko pre najlepšie okrem stropu kurzu
            "strong": cls.recommendation == RECOMMEND and alt_edge is not None and alt_edge >= config.BEST_ALT_MIN_EDGE,
            "robust": alt_edge is not None and alt_edge >= config.EDGE_RECOMMEND_MIN,
            "match_id": m["matchId"], "home_team": m["home"], "away_team": m["away"], "match_date": m["date"],
            "market": market, "bet_type": bet_type, "line": line, "direction": direction,
            "book": name, "model_version": version, "rules_version": rules,
            "model_prob": p, "bm_odds": price, "edge": round(edge, 4), "flag": flag, "other_odds": other,
            "edge_sezona": None if alt_edge is None else round(alt_edge, 4),   # edge len z dát tejto sezóny
        })
    return out


def select(payload: dict, now: datetime, rows: list[dict] | None = None, by_side: bool = False) -> list[dict]:
    """Tipy na zápis: najprv Najlepšie, potom Value (bez zápasov a trhov, ktoré už sú medzi najlepšími).

    by_side: z trhu sa berie jedna stávka na stranu (total, domáci, hostia); používa sa len pri nových líniách."""
    rows = candidates(payload, now) if rows is None else rows
    if by_side:
        rows = [r if r["bet_type"] == "1x2" else {**r, "group": f"{r['group']}|{r['bet_type']}"} for r in rows]
    best, chosen = [], {}
    fits = (r for r in rows if r["strong"] and r["bm_odds"] <= config.BEST_MAX_ODDS)
    for r in sorted(fits, key=lambda r: (not r["robust"], -r["edge"])):
        if r["group"] not in chosen:
            chosen[r["group"]] = r
            best.append({**r, "recommendation": RECOMMEND})
    value, taken = [], set()
    for r in sorted(rows, key=lambda r: -r["edge"]):
        if r["group"] in taken or r["bm_odds"] > config.VALUE_MAX_ODDS or r["edge"] < config.VALUE_MIN_EDGE:
            continue
        # pri trhu, ktorý už je medzi najlepšími, sa do value dá len stávka vytlačená stropom kurzu
        displaced = r["strong"] and r["bm_odds"] > config.BEST_MAX_ODDS
        top = chosen.get(r["group"])
        if top and not (displaced and r["edge"] > top["edge"]):
            continue
        taken.add(r["group"])
        value.append({**r, "recommendation": WATCH, "displaced": displaced})
    return best + value


def missing_referees(payload: dict, now: datetime) -> list[str]:
    """Nezačaté zápasy s kurzom na fauly alebo karty, ktoré ešte nemajú rozhodcu."""
    priced = {key.split("|")[0] for key in (payload.get("book") or {}).get("odds", {})
              if key.split("|")[1] in REFEREE_MARKETS}
    return [f"{m['home']} - {m['away']} ({m['date']})" for league in payload["leagues"] for m in league["matches"]
            if m["id"] in priced and not m.get("referee") and (_kickoff(m["date"]) or now) > now]


def _read_at(book: dict, match: dict) -> str:
    """Čas, kedy kancelária prečítala tento zápas; bez údaja o zápase čas celého súboru."""
    return book.get("read", {}).get(match["id"]) or book["fetched"]


def _store(data_dir: Path, tip: dict, per_side: bool = False) -> int:
    """Zapíše tip, ak pre ten istý zápas a trh ešte nie je. Najlepší tip má prednosť pred skorším value."""
    existing = load_tips(data_dir)
    tid = _tip_id(tip["match_id"], tip["market"], tip["bet_type"], tip["line"], tip["direction"],
                  tip["home_team"], tip["away_team"])
    if not existing.empty:
        same = existing[(existing.home_team == tip["home_team"]) & (existing.away_team == tip["away_team"])
                        & (existing.market == tip["market"])]
        if per_side and tip["recommendation"] == RECOMMEND and tip["bet_type"] != "1x2":
            held = same[same.bet_type != "1x2"]     # podobná stávka už je medzi najlepšími → nový tip ide do value
            if (held.recommendation.fillna("").replace("", RECOMMEND) == RECOMMEND).any():
                tip = {**tip, "recommendation": WATCH}
        if tip["bet_type"] == "1x2":                # 1X2: porovnáva sa len ten istý tip
            same = same[same.tip_id == tid]
        elif per_side:                              # nová línia: porovnáva sa len tá istá strana
            same = same[same.bet_type == tip["bet_type"]]
        else:
            same = same[same.bet_type != "1x2"]
        if tip["recommendation"] == WATCH and len(same):
            # vytlačená stropom kurzu smie byť popri najlepšom tipe, nie popri inom value tipe
            if not tip.get("displaced") or (same.recommendation == WATCH).any():
                return 0
        if tip["recommendation"] == RECOMMEND:
            if (same.recommendation.fillna("").replace("", RECOMMEND) == RECOMMEND).any():
                return 0
            if (same.tip_id == tid).any():          # ten istý tip bol doteraz len value → presuň medzi najlepšie
                existing.loc[existing.tip_id == tid, "recommendation"] = RECOMMEND
                existing.to_csv(Path(data_dir) / TIPS_CSV_NAME, index=False)
                return 1
            # iný value tip na tom istom trhu: nahraď, ak ešte čaká; tip s kurzom nad stropom ostáva
            replace = same[pd.to_numeric(same.bm_odds, errors="coerce") <= config.BEST_MAX_ODDS]
            if len(replace):
                if (replace.status != "pending").any():
                    return 0
                existing.drop(replace.index).to_csv(Path(data_dir) / TIPS_CSV_NAME, index=False)
    return save_tips(data_dir, [tip], stake=config.AUTO_STAKE)


def _same_match_date(planned: str, other: str) -> bool:
    """Rovnaká dvojica môže hrať v sezóne viackrát; neznámy termín sa berie ako ten istý zápas."""
    a, b = parse_match_date(str(planned)), parse_match_date(str(other))
    return not a or not b or abs((b.date() - a.date()).days) <= MAX_DATE_SHIFT


def _locked(existing: pd.DataFrame, tip: dict, seen: dict) -> bool:
    """Má zápas skorší tip od tej istej kancelárie a tento trh sa pri ňom už posudzoval?"""
    if existing.empty or "book" not in existing:
        return False
    same = existing[(existing.home_team == tip["home_team"]) & (existing.away_team == tip["away_team"])
                    & (existing.book == tip["book"])]
    same = same[[_same_match_date(tip["match_date"], text) for text in same.match_date]]
    if same.empty:
        return False
    entry = seen.get(f"{tip['book']}|{tip['key'].split('|')[0]}", {})
    judged = set(entry.get("markets", [])) if _same_match_date(tip["match_date"], entry.get("date", "")) else set()
    return tip["market"] in judged | set(same.market)


def _line_is_new(tip: dict, seen: dict) -> bool:
    """Línia, ktorá pri doterajších čítaniach tohto trhu u kancelárie nebola v ponuke, alebo jej kurz oproti
    predošlému čítaniu stúpol (trh musí byť zaznamenaný)."""
    if tip["bet_type"] == "1x2":
        return False
    entry = seen.get(f"{tip['book']}|{tip['key'].split('|')[0]}") or {}
    if not _same_match_date(tip["match_date"], entry.get("date", "")):
        return False
    known = (entry.get("lines") or {}).get(f"{tip['market']}|{tip['bet_type']}")
    if known is None:
        return False
    if str(float(tip["line"])) not in known.split(","):
        return True
    before = (entry.get("odds") or {}).get("|".join(tip["key"].split("|")[1:]))
    return before is not None and tip["bm_odds"] > before


def _side_has_tip(existing: pd.DataFrame, tip: dict) -> bool:
    """Má zápas od tejto kancelárie už tip na tom istom trhu a tej istej strane?"""
    if existing.empty or "book" not in existing:
        return False
    same = existing[(existing.home_team == tip["home_team"]) & (existing.away_team == tip["away_team"])
                    & (existing.book == tip["book"]) & (existing.market == tip["market"])
                    & (existing.bet_type == tip["bet_type"])]
    return bool(any(_same_match_date(tip["match_date"], text) for text in same.match_date))


def _mark_seen(seen: dict, payload: dict) -> bool:
    """Doplní, ktoré trhy ktorej kancelárie sa pri zápase už posudzovali. Vracia True pri zmene."""
    book = payload.get("book") or {}
    matches = {m["id"]: m for league in payload["leagues"] for m in league["matches"]}
    dates = {key: m["date"] for key, m in matches.items()}
    changed = False
    for source in book.get("books") or [{"name": book.get("name", ""), "odds": book.get("odds", {})}]:
        for key in source.get("odds", {}):
            match_id, market = key.split("|")[:2]
            if match_id not in dates:
                continue
            name = f"{source['name']}|{match_id}"
            entry = seen.get(name)
            if not entry or not _same_match_date(dates[match_id], entry.get("date", "")):
                entry = seen[name] = {"date": dates[match_id], "markets": []}
                changed = True
            waiting = set(entry.get("waiting", []))
            if market not in entry["markets"]:
                if _waits_for_referee(matches[match_id], market):
                    # trh ešte nie je posúdený: po doplnení rozhodcu ho treba prečítať znova
                    if market not in waiting:
                        entry["waiting"] = sorted(waiting | {market})
                        changed = True
                    continue
                entry["markets"] = sorted([*entry["markets"], market])
                changed = True
            if market in waiting:
                entry["waiting"] = sorted(waiting - {market})
                changed = True
            parts = key.split("|")
            if parts[2] != "1x2" and market in entry["markets"]:
                lines = entry.setdefault("lines", {})
                slot = f"{market}|{parts[2]}"
                known = set(lines.get(slot, "").split(",")) - {""}
                line = str(float(parts[3][1:]))
                if line not in known:
                    lines[slot] = ",".join(sorted(known | {line}, key=float))
                    changed = True
                price = source["odds"][key]
                if entry.setdefault("odds", {}).get("|".join(parts[1:])) != price:
                    entry["odds"]["|".join(parts[1:])] = price
                    changed = True
    return changed


def record(payload: dict, now: datetime | None = None, state_path: Path | None = None) -> dict:
    """Zapíše tipy z aktuálneho odpísania kurzov. Vracia {"recommend": n, "watch": n}."""
    from common.seasons import DATA_ROOT
    now = now or datetime.now()
    state_path = state_path or DATA_ROOT / STATE_NAME
    saved = {RECOMMEND: 0, WATCH: 0}
    fetched = (payload.get("book") or {}).get("fetched", "")
    if not fetched:
        return saved
    missing = missing_referees(payload, now)
    if missing:
        logger.warning("Chýba rozhodca, tipy na fauly a karty sa nezapisujú: %s", "; ".join(missing))
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        done = state["snapshots"]
    except (OSError, ValueError, KeyError):
        state, done = {}, []
    if fetched in done:
        return saved
    rows = candidates(payload, now)
    tips = select(payload, now, rows=rows)
    seen = state.get("seen", {})
    # nové línie (pri doterajších čítaniach neboli v ponuke) na strane, ktorá ešte nemá tip, sa posúdia znova
    new_lines = select(payload, now, rows=[r for r in rows if _line_is_new(r, seen)], by_side=True)
    reads = dict(state.get("reads", {}))        # kancelária → najnovšie už spracované čítanie
    books = {b["name"]: b for b in payload["book"].get("books", []) if "read" in b}
    # stav pred týmto zápisom: tipy z jedného čítania sa navzájom neblokujú
    before = {key: load_tips(BY_KEY[key].data_dir(payload["season"])) for key in {t["league"] for t in tips + new_lines}}
    for tip in tips:
        if _locked(before[tip["league"]], tip, seen):
            continue                            # tipuje sa z prvých kurzov trhu, neskoršie len záverečný kurz
        book = books.get(tip["book"])
        if book and book["read"].get(tip["key"].split("|")[0], "9") <= reads.get(tip["book"], ""):
            continue                            # starý kurz, už raz posúdený
        data_dir = BY_KEY[tip["league"]].data_dir(payload["season"])
        saved[tip["recommendation"]] += _store(data_dir, tip)
    for tip in new_lines:
        book = books.get(tip["book"])
        if _side_has_tip(before[tip["league"]], tip) or (
                book and book["read"].get(tip["key"].split("|")[0], "9") <= reads.get(tip["book"], "")):
            continue
        saved[tip["recommendation"]] += _store(BY_KEY[tip["league"]].data_dir(payload["season"]), tip, per_side=True)
    changed = _mark_seen(seen, payload)         # až po zápise: tipy z jedného čítania sa neblokujú
    if tips or new_lines:
        for name, book in books.items():
            reads[name] = max([reads.get(name, ""), *book["read"].values()])
        done = (done + [fetched])[-50:]
    if tips or new_lines or changed:
        state_path.write_text(json.dumps({"snapshots": done, "reads": reads, "seen": seen}, ensure_ascii=False,
                                         indent=1), encoding="utf-8")
    return saved


def update_closing(payload: dict) -> int:
    """K čakajúcim tipom doplní záverečný kurz z neskoršieho odpísania kurzov tej istej kancelárie.

    Platí odpísanie po zápise tipu, pred výkopom a najviac CLOSING_MAX_HOURS pred ním; novšie nahradí
    staršie. Musí byť v ňom tá istá stávka aj všetky opačné strany, inak ostane doterajší stav.
    Ručne zadaný záverečný kurz (bez času closing_at) sa neprepisuje. Vracia počet zmenených tipov.
    """
    books = {b["name"]: b for b in (payload.get("book") or {}).get("books", []) if b.get("fetched")}
    changed = 0
    for league in payload["leagues"] if books else []:
        data_dir = BY_KEY[league["key"]].data_dir(payload["season"])
        tips_csv = data_dir / TIPS_CSV_NAME
        if not tips_csv.exists():
            continue
        _ensure_schema(tips_csv)
        df = pd.read_csv(tips_csv, dtype=str, keep_default_na=False)
        rows, times = [], {}
        for m in league["matches"]:
            kickoff = _kickoff(m["date"])
            if kickoff is None:
                continue
            pending = df[(df.status == "pending") & (df.home_team == m["home"]) & (df.away_team == m["away"])]
            for _, tip in pending.iterrows():
                book = books.get(tip["book"])
                planned = parse_match_date(tip["match_date"])
                if not book or (planned and abs((planned.date() - kickoff.date()).days) > MAX_DATE_SHIFT):
                    continue
                read_text = _read_at(book, m)
                read = datetime.strptime(read_text, "%Y-%m-%d %H:%M")
                hours = (kickoff - read).total_seconds() / 3600
                if not 0 < hours <= config.CLOSING_MAX_HOURS or read_text <= tip["recorded_at"]:
                    continue
                if (tip["closing_odds"] and not tip["closing_at"]) or read_text < tip["closing_at"]:
                    continue
                base = f"{m['id']}|{tip['market']}|{tip['bet_type']}|"
                if tip["bet_type"] == "1x2":
                    own, others = tip["direction"], [k for k in ("1", "X", "2") if k != tip["direction"]]
                    line = ""
                else:
                    own, others = tip["direction"], ["U" if tip["direction"] == "O" else "O"]
                    line = str(float(tip["line"]))
                price = book["odds"].get(base + own + line)
                other = {k: book["odds"].get(base + k + line) for k in others}
                if not price or not all(other.values()):
                    continue
                rows.append({"tip_id": tip["tip_id"], "closing_odds": f"{price}",
                             "closing_other_odds": ";".join(f"{k}={v}" for k, v in other.items())})
                times[tip["tip_id"]] = read_text
        if rows:
            changed += set_closing_odds(data_dir, rows)
            df = pd.read_csv(tips_csv, dtype=str, keep_default_na=False)
            for tip_id, fetched in times.items():    # čas sa posunie aj keď sa kurz nezmenil
                df.loc[df.tip_id == tip_id, "closing_at"] = fetched
            df.to_csv(tips_csv, index=False)
    return changed
