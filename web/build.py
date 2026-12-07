"""
Statická stránka s predikciami nadchádzajúcich zápasov — vygeneruje sa vopred, potom sa len otvorí.

Pre každú ligu aktuálnej sezóny načíta nadchádzajúce zápasy, vypočíta predikcie tým istým
modelom ako Streamlit apka (model.core.predict_match) a uloží jeden súbor public/index.html
s dátami vo vnútri. Kurzy bookmakera sa zadávajú priamo na stránke: edge a zaradenie
(odporúčaná / sledovaná stávka) počíta prehliadač podľa pravidiel z config.py.

Použitie:
    python -m web.build                  # vygeneruje public/index.html
    python -m web.build --update         # najprv aktualizuje dáta všetkých líg
    python -m web.build --days 10 --open # zápasy na 10 dní dopredu, otvorí v prehliadači
"""

from __future__ import annotations

import argparse
import json
import logging
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

import config
from common.logs import setup_logging
from common.schema import parse_match_date
from common.seasons import CURRENT_SEASON, DATA_ROOT, PROJECT_ROOT
from leagues import LEAGUES, League, from_dir
from model.core import load_data, load_history, predict_match
from model.eb import is_derby
from model.extra import predict_extra
from common.seasons import code_from_dir
from model.version import rules_version
from model.tips import TIPS_CSV_NAME, closing_value, settle_tips, tips_summary, void_stale, parse_other_odds
from ui.upcoming import load_upcoming

logger = logging.getLogger(__name__)

TEMPLATE = Path(__file__).with_name("template.html")
DEFAULT_OUT = PROJECT_ROOT / "public" / "index.html"
REFEREES_FILE = DATA_ROOT / "rozhodcovia.json"   # doplnení rozhodcovia, ktorých rozpis ešte nemá
# odpísané kurzy kancelárií (predvyplnia sa na stránke); pri každej stávke platí vyšší kurz
ODDS_FILES = [DATA_ROOT / "kurzy_tipsport.json", DATA_ROOT / "kurzy_fortuna.json",
              DATA_ROOT / "kurzy_nike.json"]
ODDS_FILE = ODDS_FILES[0]
ODDS_MAX_AGE = timedelta(days=4)                # staršie kurzy sa na stránku nedávajú
N_LINES = 9            # koľko línií okolo očakávanej hodnoty sa uloží (apka ukazuje 5)
PAGE_MARKET_LABELS = {**config.MARKET_LABELS, **config.EXTRA_MARKET_LABELS}
_WEEKDAYS = ["po", "ut", "st", "št", "pi", "so", "ne"]


# ---------------------------------------------------------------------------
# Predikcie → kompaktné dáta pre stránku
# ---------------------------------------------------------------------------

def _nearest_lines(lines: list[float], lam: float, n: int = N_LINES, extra=()) -> list[float]:
    """n línií najbližších k očakávanej hodnote + línie, na ktoré má kancelária kurz."""
    near = set(sorted(lines, key=lambda line: abs(line - lam))[:n])
    return sorted(near | (set(extra) & set(lines)))


def _ou_rows(ou: dict, lines: list[float]) -> list[list[float]]:
    """[[línia, P(over), P(under)], …] — len línie, ktoré model vrátil."""
    rows = []
    for line in lines:
        p_over, p_under = ou.get(f"O{line}"), ou.get(f"U{line}")
        if p_over is not None and p_under is not None:
            rows.append([line, round(float(p_over), 4), round(float(p_under), 4)])
    return rows


def _too_old(entry: dict, default: str, now: datetime) -> bool:
    """Vek čítania jedného zápasu; bez vlastného času platí čas súboru."""
    try:
        read = datetime.strptime(entry.get("fetched") or default, "%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return True
    return now - read > ODDS_MAX_AGE


def load_book(path: Path | None = None, now: datetime | None = None) -> dict:
    """Kurzy kancelárie zo súboru; prázdny dict, ak súbor chýba, je chybný alebo príliš starý."""
    path = path or ODDS_FILE
    try:
        book = json.loads(path.read_text(encoding="utf-8"))
        fetched = datetime.strptime(book["fetched"], "%Y-%m-%d %H:%M")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Kurzy %s sa nedajú načítať: %s", path.name, exc)
        return {}
    if (now or datetime.now()) - fetched > ODDS_MAX_AGE:
        logger.warning("Kurzy %s z %s sú staré, nepoužijú sa.", path.name, book["fetched"])
        return {}
    book["matches"] = {key: entry for key, entry in book.get("matches", {}).items()
                       if not _too_old(entry, book["fetched"], now or datetime.now())}
    return book


def load_books(paths: list[Path] | None = None, now: datetime | None = None) -> list[dict]:
    """Platné (nie príliš staré) súbory s kurzami."""
    return [book for book in (load_book(p, now) for p in (paths or ODDS_FILES)) if book]


def merge_lines(books: list[dict]) -> dict:
    """Zápasy so všetkými líniami, na ktoré má kurz aspoň jedna kancelária (pre výpočet pravdepodobností)."""
    out: dict = {}
    for book in books:
        for match_id, entry in book.get("matches", {}).items():
            markets = out.setdefault(match_id, {"markets": {}})["markets"]
            for mk, data in entry.get("markets", {}).items():
                for bet_type, prices in data.items():
                    markets.setdefault(mk, {}).setdefault(bet_type, {}).update(prices)
    return {"matches": out}


def best_prices(per_book: dict[str, dict]) -> tuple[dict, dict]:
    """{kancelária: {kľúč: kurz}} → (najvyšší kurz na stávku, kancelária s týmto kurzom)."""
    best, source = {}, {}
    for name, prices in per_book.items():
        for key, price in prices.items():
            if key not in best or price > best[key]:
                best[key], source[key] = price, name
    return best, source


def load_referees(path: Path | None = None) -> dict:
    """{id zápasu: {"date": "RRRR-MM-DD", "referee": meno}}; chýbajúci alebo chybný súbor = prázdne."""
    path = path or REFEREES_FILE
    if not path.exists():
        return {}
    try:
        return dict(json.loads(path.read_text(encoding="utf-8"))["matches"])
    except (ValueError, KeyError, TypeError, OSError) as exc:
        logger.warning("Rozhodcovia %s sa nedajú načítať: %s", path.name, exc)
        return {}


def fill_referee(match: dict, match_id: str, referees: dict) -> str:
    """Rozhodca z rozpisu má prednosť; doplnený platí len pre zápas v ten istý deň."""
    if match.get("referee"):
        return match["referee"]
    extra, when = referees.get(match_id), parse_match_date(match.get("date", ""))
    if extra and when and when.date().isoformat() == extra.get("date"):
        return extra.get("referee", "")
    return ""


def referee_warning(name: str, frames: list) -> str:
    """Upozornenie, keď model meno rozhodcu v dátach ligy nenájde (počítal by bez neho); inak "".

    Páruje rovnako ako model (EBFit.referee_mult): presná zhoda alebo jediné meno, ktoré to druhé obsahuje.
    """
    def clean(value) -> str:
        return value.split(",")[0].strip().lower() if isinstance(value, str) else ""

    key = clean(name)
    known = {clean(v): v for df in frames if df is not None and "referee" in df for v in df["referee"].dropna()}
    known.pop("", None)
    if not key or key in known or sum(key in k or k in key for k in known) == 1:
        return ""
    words = {w for w in key.split() if len(w.rstrip(".")) > 2}
    similar = sorted(v for k, v in known.items() if words & set(k.split()))[:3]
    hint = f"; podobné: {', '.join(similar)}" if similar else " (nový rozhodca alebo iný zápis mena)"
    return f"rozhodcu „{name}“ model v dátach nenašiel, počíta bez neho{hint}"


def book_prices(match: dict, entry: dict) -> dict:
    """{kľúč stávky: kurz} v rovnakom tvare, aký používa stránka; len stávky, ktoré stránka má."""
    out = {}
    for mk, data in entry.get("markets", {}).items():
        shown = match["markets"].get(mk)
        if not shown:
            continue
        for bet_type in ("total", "home", "away"):
            prices = data.get(bet_type, {})
            for line, *_ in shown.get(bet_type, []):
                pair = prices.get(f"{line}")
                if not pair:
                    continue
                for direction, price in zip(("O", "U"), pair):
                    if price:
                        out[f"{match['id']}|{mk}|{bet_type}|{direction}{line}"] = price
        if "x12" in shown:
            for k, price in data.get("x12", {}).items():
                if price:
                    out[f"{match['id']}|{mk}|1x2|{k}"] = price
    return out


def match_probs(match_id: str, markets: dict) -> dict:
    """{kľúč stávky: pravdepodobnosť} z kompaktných dát trhu."""
    out = {}
    for mk, data in markets.items():
        for bet_type in ("total", "home", "away"):
            for line, p_over, p_under in data.get(bet_type, []):
                out[f"{match_id}|{mk}|{bet_type}|O{line}"] = p_over
                out[f"{match_id}|{mk}|{bet_type}|U{line}"] = p_under
        for k, p in data.get("x12", {}).items():
            out[f"{match_id}|{mk}|1x2|{k}"] = p
    return out


def compact_market(market: str, pred: dict, book: dict | None = None) -> dict:
    """Z výstupu predict_match pre jeden trh nechá len to, čo stránka zobrazuje."""
    lam, lam_h, lam_a = pred["lambda_total"], pred.get("lambda_home"), pred.get("lambda_away")
    extra = {bt: [float(x) for x in (book or {}).get(bt, {})] for bt in ("total", "home", "away")}
    out = {
        "lam": round(float(lam), 2),
        "lamH": round(float(lam_h), 2) if lam_h is not None else None,
        "lamA": round(float(lam_a), 2) if lam_a is not None else None,
        "n": [pred.get("home_n"), pred.get("away_n")],
        "total": _ou_rows(pred["over_under"],
                          _nearest_lines(config.MARKET_LINES[market], lam, extra=extra["total"])),
    }
    if "over_under_home" in pred and lam_h is not None and lam_a is not None:
        team_lines = config.TEAM_LINES[market]
        out["home"] = _ou_rows(pred["over_under_home"],
                               _nearest_lines(team_lines, lam_h, extra=extra["home"]))
        out["away"] = _ou_rows(pred["over_under_away"],
                               _nearest_lines(team_lines, lam_a, extra=extra["away"]))
    x_key = config.X1X2_KEYS.get(market)
    fx = pred.get(x_key) if x_key else None
    if fx:
        b = fx.get("blended") or fx
        if all(b.get(k) is not None for k in ("1", "X", "2")):
            out["x12"] = {k: round(float(b[k]), 4) for k in ("1", "X", "2")}
    ref = pred.get("ref_info") or {}
    if market in ("fouls", "yellow_cards") and ref.get("model_n"):
        out["ref"] = {"n": int(ref["model_n"]), "mult": round(float(ref.get("multiplier", 1.0)), 3)}
    return out


def _when(date_str: str) -> tuple[str, str]:
    """(text na zobrazenie, ISO na triedenie)."""
    dt = parse_match_date(date_str)
    if dt is None:
        return date_str or "?", "9999"
    text = f"{_WEEKDAYS[dt.weekday()]} {dt:%d.%m.}"
    if (dt.hour, dt.minute) != (23, 59):      # 23:59 = čas nie je známy
        text += f" {dt:%H:%M}"
    return text, dt.isoformat()


def _data_info(data_dir: Path, df: pd.DataFrame) -> dict:
    csv_path = data_dir / "matches.csv"
    played = df[pd.to_numeric(df.get("home_score"), errors="coerce").notna()] if "home_score" in df else df
    last = str(played["date"].max())[:10] if "date" in played and len(played) else ""
    return {
        "played": int(len(played)),
        "lastPlayed": last,
        "csvTime": datetime.fromtimestamp(csv_path.stat().st_mtime).strftime("%d.%m. %H:%M") if csv_path.exists() else "",
    }


def build_league(lg: League, season: str, days: int, book: dict | None = None) -> dict:
    data_dir = lg.data_dir(season)
    info = {"key": lg.key, "name": lg.name, "flag": lg.flag, "source": lg.source,
            "label": lg.label(season), "matches": [], "note": "", "errors": [], "warnings": []}
    if not (data_dir / "matches.csv").exists():
        info["note"] = f"Chýbajú dáta ({data_dir.name}/matches.csv)."
        return info

    df = load_data(data_dir)
    info.update(_data_info(data_dir, df))
    history = load_history(data_dir)
    info["history"] = 0 if history is None else int(len(history))
    upcoming = load_upcoming(data_dir, lg.layout, days_ahead=days)
    if not upcoming:
        has_schedule = lg.layout != "csv" or (data_dir / "fixtures.csv").exists()
        info["note"] = (f"Žiadne zápasy v najbližších {days} dňoch." if has_schedule else
                        f"Chýba rozpis zápasov — spusti: {lg.update_cli}")
        return info

    referees = load_referees()
    for m in upcoming:
        m = {**m, "referee": fill_referee(m, f"{lg.key}:{m['home']}_{m['away']}", referees)}
        when, sort_key = _when(m["date"])
        try:
            pred = predict_match(df, m["home"], m["away"], m["referee"] or None, history=history)
            pred.update(predict_extra(df, m["home"], m["away"], m["referee"] or None, history=history))
        except Exception as exc:          # nový tím bez histórie a pod. — zápas preskoč, ale ukáž prečo
            logger.warning("%s: %s — %s: %s", lg.name, m["home"], m["away"], exc)
            info["errors"].append(f"{m['home']} — {m['away']}: {type(exc).__name__}: {exc}")
            continue
        warning = referee_warning(m["referee"], [df, history])
        if warning:
            logger.warning("%s: %s — %s: %s", lg.name, m["home"], m["away"], warning)
            info["warnings"].append(f"{m['home']} — {m['away']}: {warning}")
        match_id = f"{lg.key}:{m['home']}_{m['away']}"
        entry = (book or {}).get("matches", {}).get(match_id, {})
        info["matches"].append({
            "id": match_id,
            "matchId": str(m.get("match_id") or ""), "date": m["date"],
            "home": m["home"], "away": m["away"], "referee": m["referee"],
            "derby": is_derby(m["home"], m["away"]),
            "when": when, "sort": sort_key,
            "markets": {mk: compact_market(mk, pred[mk], entry.get("markets", {}).get(mk))
                        for mk in PAGE_MARKET_LABELS if mk in pred},
        })
        if entry:   # druhý pohľad pre "najlepšie tipy": len táto sezóna
            alt = pred
            if history is not None:
                alt = predict_match(df, m["home"], m["away"], m["referee"] or None, history=None)
                alt.update(predict_extra(df, m["home"], m["away"], m["referee"] or None))
            info["matches"][-1]["alt"] = {mk: compact_market(mk, alt[mk], entry.get("markets", {}).get(mk))
                                          for mk in PAGE_MARKET_LABELS if mk in alt}
    info["matches"].sort(key=lambda x: x["sort"])
    return info


# ---------------------------------------------------------------------------
# História tipov (model/tips.py: tips.csv v priečinku ligy)
# ---------------------------------------------------------------------------

def tip_key(league_key: str, match_id, market, bet_type, line, direction) -> str:
    """Rovnaký kľúč počíta stránka pre stávku — podľa neho vie, čo už je uložené."""
    try:
        line_s = f"{float(line or 0):.1f}"
    except (TypeError, ValueError):
        line_s = "0.0"
    return f"{league_key}|{match_id}|{market}|{bet_type}|{line_s}|{direction}"


def _tip_dirs() -> list[Path]:
    from common.seasons import DATA_ROOT
    return sorted(p.parent for p in DATA_ROOT.glob(f"*/{TIPS_CSV_NAME}") if not p.parent.name.startswith("_"))


def settle_all() -> tuple[int, int]:
    """Vyhodnotí čakajúce tipy vo všetkých ligách podľa stiahnutých výsledkov."""
    total = errors = 0
    for d in _tip_dirs():
        n, e = settle_tips(d)
        voided = void_stale(d)
        if voided:
            logger.info("Tipy %s: vrátených (nehral sa / chýba štatistika) %d", d.name, voided)
        total, errors = total + n, errors + e
        if n or e:
            logger.info("Tipy %s: vyhodnotených %d, chýb %d", d.name, n, e)
    return total, errors


def _clv_of(row) -> float | None:
    return closing_value(row.get("bm_odds"), row.get("bet_type"), row.get("closing_odds"), row.get("closing_other_odds"))


def _summary(df: pd.DataFrame) -> dict:
    out = {}
    for g in ("recommend", "watch"):
        s = tips_summary(df, g)
        part = df[df["recommendation"].replace("", "recommend") == g] if "recommendation" in df else df
        values = [v for v in (_clv_of(r) for _, r in part.iterrows()) if v is not None]
        s["clv"], s["clvN"] = (sum(values) / len(values) if values else None), len(values)
        out[g] = s
        out[g]["bands"] = _bands(part)
        out[g]["cal"] = _calibration(part)
        out[g]["void"] = int((part["status"] == "void").sum()) if "status" in part else 0
    out["curve"] = _prob_curve(df)
    return out


def _book_prob(row) -> float:
    """Pravdepodobnosť podľa kancelárie. S kurzmi na všetky ostatné výsledky je očistená o maržu,
    inak je to 1/kurz (o maržu vyššia)."""
    price = float(row["bm_odds"])
    others = parse_other_odds(row.get("other_odds", ""))
    if len(others) == (2 if row.get("bet_type") == "1x2" else 1) and all(o > 1 for o in others):
        return (1 / price) / (1 / price + sum(1 / o for o in others))
    return 1 / price


def _calibration(part: pd.DataFrame) -> dict:
    """Skutočné výhry proti počtu, ktorý čakal model a kancelária; sd = bežný náhodný rozptyl počtu výhier."""
    done = part[part["status"].isin(["won", "lost"])] if "status" in part else part.iloc[0:0]
    probs = pd.to_numeric(done["model_prob"], errors="coerce").fillna(0) if len(done) else pd.Series(dtype=float)
    return {"n": int(len(done)), "wins": int((done["status"] == "won").sum()) if len(done) else 0,
            "model": float(probs.sum()), "book": float(sum(_book_prob(r) for _, r in done.iterrows())),
            "sd": float((probs * (1 - probs)).sum() ** 0.5)}


CURVE_BINS = (0.0, 0.3, 0.4, 0.5, 0.6, 0.7, 1.0001)
CURVE_MIN_BIN = 30        # pod týmto počtom tipov v pásme sa skutočná úspešnosť neukazuje
SHADOW_MIN_N = 100        # od tohto počtu vyhodnotených tipov sa počíta tieňová kalibrácia
EXCEPTIONS_FILE = DATA_ROOT / "vynimky_zmrazenia.json"


def _wilson(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95 % interval úspešnosti (Wilson)."""
    if n == 0:
        return 0.0, 1.0
    p = wins / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def _shadow_platt(p, y, ridge: float = 20.0) -> tuple[float, float]:
    """Tieňová rekalibrácia p' = σ(a + b·logit p) s ridge k a=0, b=1 (rovnaký princíp ako model.backtest.apply_platt)."""
    import numpy as np
    from scipy.optimize import minimize
    from scipy.special import expit, logit
    x = logit(np.clip(p, 1e-4, 1 - 1e-4))

    def nll(t):
        q = np.clip(expit(t[0] + t[1] * x), 1e-6, 1 - 1e-6)
        return -(y * np.log(q) + (1 - y) * np.log(1 - q)).sum() + ridge * (t[0] ** 2 + (t[1] - 1) ** 2)
    a, b = minimize(nll, [0.0, 1.0], method="BFGS").x
    return float(a), float(b)


def _prob_curve(df: pd.DataFrame) -> dict:
    """Kalibračná krivka: skutočná úspešnosť podľa pásma P(model) pri vyhodnotených tipoch.
    Tieňový režim: kalibrovaná pravdepodobnosť sa len počíta (model_prob ani výber tipov sa nemenia)."""
    done = df[df["status"].isin(["won", "lost"])].reset_index(drop=True) if "status" in df else df.iloc[0:0]
    p = pd.to_numeric(done["model_prob"], errors="coerce") if len(done) else pd.Series(dtype=float)
    ok = p.notna()
    won = (done["status"] == "won").astype(int)[ok] if len(done) else pd.Series(dtype=int)
    p = p[ok]
    bins = []
    for lo, hi in zip(CURVE_BINS[:-1], CURVE_BINS[1:]):
        m = (p >= lo) & (p < hi)
        n, w = int(m.sum()), int(won[m].sum()) if len(won) else 0
        enough = n >= CURVE_MIN_BIN
        lo_ci, hi_ci = _wilson(w, n)
        bins.append({"label": f"{lo:.0%} – {min(hi, 1.0):.0%}", "n": n, "wins": w,
                     "model": float(p[m].mean()) if n else None,
                     "hit": w / n if enough else None, "lo": lo_ci if enough else None, "hi": hi_ci if enough else None})
    out = {"n": int(len(p)), "minBin": CURVE_MIN_BIN, "minShadow": SHADOW_MIN_N, "bins": bins, "shadow": None}
    if len(p) >= SHADOW_MIN_N:
        try:
            a, b = _shadow_platt(p.to_numpy(), won.to_numpy())
            from scipy.special import expit, logit
            import numpy as np
            q = expit(a + b * logit(np.clip(p.to_numpy(), 1e-4, 1 - 1e-4)))
            out["shadow"] = {"a": a, "b": b, "expected_raw": float(p.sum()), "expected_cal": float(q.sum()), "wins": int(won.sum())}
        except Exception:
            logger.exception("Tieňová kalibrácia zlyhala")
    return out


def _freeze_exceptions() -> list[dict]:
    """Evidencia výnimiek zo zmrazených pravidiel (data/vynimky_zmrazenia.json)."""
    try:
        return json.loads(EXCEPTIONS_FILE.read_text(encoding="utf-8")).get("vynimky", [])
    except (OSError, ValueError):
        return []



def _split(df: pd.DataFrame, keys: list[str]) -> list[dict]:
    """Vyhodnotenie po skupinách (trh/stávka/smer alebo kancelária/verzia modelu) pre obe skupiny tipov."""
    out = []
    for values, part in df.groupby(keys, sort=True):
        row = {"key": [str(v) for v in values]}
        for g in ("recommend", "watch"):
            sub = part[part["recommendation"] == g]
            row[g] = {**tips_summary(part, g), "expected": _calibration(sub)["model"],
                      "void": int((sub["status"] == "void").sum())}
        out.append(row)
    return out


def _bands(part: pd.DataFrame) -> list[dict]:
    """Vyhodnotené tipy podľa veľkosti edge — ukáže, či sa veľkému edge dá veriť."""
    if part.empty or "edge" not in part:
        return []
    edge = pd.to_numeric(part["edge"], errors="coerce")
    low, high = min(config.EDGE_RECOMMEND_MIN, config.VALUE_MIN_EDGE), config.EDGE_SANITY_MAX
    out = []
    for label, mask in ((f"{low * 100:.0f} – 15 %", edge < 0.15), (f"15 – {high:.0%}", (edge >= 0.15) & (edge <= high)),
                        (f"nad {high:.0%}", edge > high)):
        s = tips_summary(part[mask])
        out.append({"label": label, **s})
    return out


def _bands_by_book(df: pd.DataFrame) -> list[dict]:
    """Pásma edge zvlášť pre každú kanceláriu s vyhodnoteným tipom (Tipsport a Fortuna prvé)."""
    if df.empty or "status" not in df:
        return []
    books = df["book"].fillna("") if "book" in df else pd.Series("", index=df.index)
    names = set(books[df["status"].isin(["won", "lost"])])
    first = ("Tipsport", "Fortuna")
    return [{"book": name or "neznáma",
             **{g: {"bands": _bands(df[(books == name) & (df["recommendation"].replace("", "recommend") == g)])}
                for g in ("recommend", "watch")}}
            for name in sorted(names, key=lambda n: (first.index(n) if n in first else len(first), n))]


def _by_day(df: pd.DataFrame) -> list[dict]:
    """Vyhodnotenie po dňoch zápasu (nie dňoch zápisu), od najnovšieho."""
    days = df["match_date"].map(lambda v: d.date() if (d := parse_match_date(str(v))) else None)
    names = ("po", "ut", "st", "št", "pi", "so", "ne")
    return [{"label": f"{names[day.weekday()]} {day:%d.%m.%Y}",
             **{g: tips_summary(part, g) for g in ("recommend", "watch")}}
            for day, part in sorted(df.groupby(days), key=lambda item: item[0], reverse=True)]


def _rules_state(df: pd.DataFrame) -> dict:
    """Koľko najlepších tipov je vyhodnotených pod zmrazenými pravidlami a či sa pravidlá nezmenili."""
    out = {"since": config.RULES_FROZEN_SINCE, "target": config.RULES_FREEZE_TARGET, "done": 0, "models": 0,
           "changed": rules_version() != config.RULES_FROZEN_VERSION,
           "exceptions": _freeze_exceptions()}
    if "rules_version" in df:
        part = df[(df["recommendation"] == "recommend") & df["status"].isin(["won", "lost"])
                  & (df["rules_version"] == config.RULES_FROZEN_VERSION)]
        out["done"], out["models"] = int(len(part)), int(part["model_version"].nunique())
    return out


def _order_rows(rows: list[dict]) -> list[dict]:
    """Zoradenie tabuľky tipov: najlepšie pred value, potom deň zápasu, potom liga (poradie ako na stránke).
    V každej skupine sú najprv čakajúce od najbližšieho dňa, potom vyhodnotené od najnovšieho."""
    order = {lg.key: i for i, lg in enumerate(LEAGUES)}

    def key(r):
        when = parse_match_date(str(r["match_date"] or r["recorded_at"]))
        day = when.date().toordinal() if when else 0
        settled = r["status"] != "pending"
        return (r["recommendation"] == "watch", settled, -day if settled else day,
                order.get(r["leagueKey"], len(order)), when.strftime("%H:%M") if when else "", r["home_team"])

    return sorted(rows, key=key)


def _shown_rows(df: pd.DataFrame, max_rows: int, recent_days: int) -> pd.DataFrame:
    """Riadky do prehľadu: čakajúce a všetky tipy zápasov z posledných `recent_days` dní,
    a aspoň `max_rows` najnovších (df je už zoradený: čakajúce hore, potom od najnovších)."""
    since = (datetime.now() - timedelta(days=recent_days)).strftime("%Y-%m-%d")
    recent = (df["status"] == "pending") | (df["match_date"].astype(str).str[:10] >= since)
    keep = recent.copy()
    keep.iloc[:max_rows] = True
    return df[keep]


def tips_payload(max_rows: int = 300, recent_days: int = 7) -> dict:
    frames = []
    for d in _tip_dirs():
        known = from_dir(d)
        df = pd.read_csv(d / TIPS_CSV_NAME, dtype=str, keep_default_na=False)
        if df.empty:
            continue
        df["_league"] = known[0].label(known[1]) if known else d.name
        df["_key"] = known[0].key if known else d.name
        df["_season"] = code_from_dir(d) or ""
        frames.append(df)
    if not frames:
        return {"saved": [], "newest": "", "new": [], "total": _summary(pd.DataFrame()), "bookBands": [], "days": [], "markets": [], "versions": [], "leagues": [], "rows": [],
                "rules": _rules_state(pd.DataFrame())}
    df = pd.concat(frames, ignore_index=True)
    if "recommendation" not in df:
        df["recommendation"] = ""
    df["recommendation"] = df["recommendation"].replace("", "recommend")
    saved = sorted({tip_key(r["_key"], r["match_id"], r["market"], r["bet_type"], r["line"], r["direction"])
                    for _, r in df.iterrows()})
    # "nové" = posledná dávka zapísaných tipov (všetky majú rovnaký čas zápisu)
    newest = df["recorded_at"].fillna("").max()
    new = sorted({tip_key(r["_key"], r["match_id"], r["market"], r["bet_type"], r["line"], r["direction"])
                  for _, r in df[df["recorded_at"] == newest].iterrows()})
    leagues = [{"label": lbl, **_summary(g)} for lbl, g in df.groupby("_league", sort=True)]
    by_day = _by_day(df)
    for col in ("book", "model_version", "other_odds"):
        df[col] = df[col].fillna("") if col in df else ""
    markets = _split(df, ["market", "bet_type", "direction"])
    df["rules_version"] = df["rules_version"].fillna("") if "rules_version" in df else ""
    rules = _rules_state(df)
    versions = _split(df, ["book", "model_version"])
    book_bands = _bands_by_book(df)
    df["_settled"] = df["status"] != "pending"            # čakajúce hore, potom od najnovších
    df = df.sort_values(["_settled", "recorded_at"], ascending=[True, False])
    cols = ["recorded_at", "match_date", "home_team", "away_team", "market", "bet_type", "line", "direction",
            "bm_odds", "edge", "stake", "status", "actual_value", "profit", "recommendation", "flag",
            "tip_id", "other_odds", "closing_odds", "closing_other_odds", "book", "model_version", "closing_at", "card_check"]
    df = df.fillna("")                                    # staršie súbory nemajú stĺpce s kurzami
    rows = [{"league": r["_league"], "leagueKey": r["_key"], "season": r["_season"], "clv": _clv_of(r),
             **{c: r.get(c, "") for c in cols}} for _, r in _shown_rows(df, max_rows, recent_days).iterrows()]
    return {"saved": saved, "newest": newest, "new": new, "total": _summary(df), "bookBands": book_bands, "days": by_day, "markets": markets, "versions": versions, "leagues": leagues, "rows": _order_rows(rows), "rules": rules}


def policy_for_js() -> dict:
    """Pravidlá z config.py pre JavaScript verziu model.policy.classify_bet."""
    return {
        "betPolicy": {f"{m}|{t}": v for (m, t), v in config.BET_POLICY.items()},
        "edgeRecommendMin": config.EDGE_RECOMMEND_MIN,
        "edgeSanityMax": config.EDGE_SANITY_MAX,
        "x12MinProb": config.X1X2_MIN_PROB,
        "x12WatchOutcomes": list(config.X1X2_WATCH_OUTCOMES),
        "bigEdgeStakeFactor": config.BIG_EDGE_STAKE_FACTOR,
        "edgeGreen": config.EDGE_GREEN,
        "edgeYellow": config.EDGE_YELLOW,
        "edgeShowMin": 0.02,
        "bestAltMin": config.BEST_ALT_MIN_EDGE,
        "bestMaxOdds": config.BEST_MAX_ODDS,      # rovnako ako apka: value stávka od edge 2 %
        "closingMaxHours": config.CLOSING_MAX_HOURS,
    }


def build_payload(season: str = CURRENT_SEASON, days: int = 7, leagues: list[League] | None = None) -> dict:
    out = []
    books = load_books()
    book = merge_lines(books)
    per_book: dict[str, dict] = {b.get("book", ""): {} for b in books}
    # čas čítania každého zápasu (kurzy sa dopĺňajú po častiach)
    read_at = {b.get("book", ""): {key: entry.get("fetched") or b["fetched"]
                                   for key, entry in b.get("matches", {}).items()} for b in books}
    alt_probs: dict[str, float] = {}
    priced = 0
    for lg in leagues or LEAGUES:
        if not lg.data_dir(season).exists():
            continue
        logger.info("%s …", lg.label(season))
        info = build_league(lg, season, days, book)
        out.append(info)
        for match in info["matches"]:
            alt = match_probs(match["id"], match.pop("alt", {}))
            found_any = False
            for b in books:
                entry = b.get("matches", {}).get(match["id"])
                if entry:
                    found = book_prices(match, entry)
                    per_book[b.get("book", "")].update(found)
                    found_any = found_any or bool(found)
            if found_any:
                alt_probs.update(alt)
                priced += 1
    prices, source = best_prices(per_book)
    return {
        "generated": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "season": season,
        "days": days,
        "marketLabels": PAGE_MARKET_LABELS,
        "teamStatLabels": config.TEAM_STAT_LABELS,
        "x12Labels": config.X1X2_LABELS,
        "policy": policy_for_js(),
        "leagues": out,
        "tips": tips_payload(),
        "book": {"name": " + ".join(b.get("book", "") for b in books),
                 "fetched": " · ".join(f"{b.get('book', '')} {b['fetched']}" for b in books), "matches": priced,
                 "note": " ".join(b["note"] for b in books if b.get("note")), "odds": prices, "alt": alt_probs,
                 "src": source,
                 "books": [{"name": b.get("book", ""), "fetched": b["fetched"], "odds": per_book[b.get("book", "")],
                            "read": read_at[b.get("book", "")]} for b in books]},
    }


def render(payload: dict) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/{}", data)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Vygeneruje statickú stránku s predikciami")
    parser.add_argument("--days", type=int, default=7, help="Koľko dní dopredu (default 7)")
    parser.add_argument("--update", action="store_true", help="Najprv aktualizuje dáta líg")
    parser.add_argument("--league", action="append", help="Len vybrané ligy (kľúč, napr. nikeliga); dá sa opakovať")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--open", action="store_true", help="Otvorí stránku v prehliadači")
    parser.add_argument("--no-tips", action="store_true", help="Nezapisuje tipy do tips.csv")
    args = parser.parse_args()

    leagues = [lg for lg in LEAGUES if not args.league or lg.key in args.league]
    if args.update:
        for lg in leagues:
            res = lg.update(CURRENT_SEASON)
            logger.info("Aktualizácia %s: %s", lg.name, res.message)
            for err in res.errors:
                logger.warning("  %s", err)

    settled, _ = settle_all()
    if settled:
        logger.info("Vyhodnotených tipov: %d", settled)
    payload = build_payload(CURRENT_SEASON, args.days, leagues)
    if not args.no_tips and not args.league:      # výber najlepších potrebuje všetky ligy
        from web.autotips import record, update_closing
        new = record(payload)
        if any(new.values()):
            logger.info("Zapísané tipy: najlepšie %d, value %d", new["recommend"], new["watch"])
        closed = update_closing(payload)
        if closed:
            logger.info("Doplnené záverečné kurzy: %d", closed)
        if closed or any(new.values()):
            payload["tips"] = tips_payload()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(payload), encoding="utf-8")
    n = sum(len(lg["matches"]) for lg in payload["leagues"])
    logger.info("Hotovo: %d zápasov → %s", n, args.out)
    if args.open:
        webbrowser.open(args.out.resolve().as_uri())


if __name__ == "__main__":
    main()
