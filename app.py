"""
Streamlit apka — fair kurzy bočných trhov (fauly, strely na bránu, rohy, žlté karty) pre všetky ligy.
Spustenie: streamlit run app.py

Ligy, ich zdroje a spôsob aktualizácie sú opísané v leagues.py.
"""

import logging
from pathlib import Path

import streamlit as st
import pandas as pd

from model.core import load_data, load_history
from model.tips import settle_tips, load_tips, tips_summary
from config import DECAY, MARKET_LABELS
from common.github_sync import get_github_token

from model.predictions import cached_predict, run_backtest
from leagues import UpdateResult, available, from_dir
from ui.upcoming import load_upcoming
from ui.widgets import (
    parse_match_date as _parse_match_date,
    show_market, render_match,
    show_value_bets, show_backtest as _show_backtest,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

# ---------------------------------------------------------------------------
# Ochrana heslom
# ---------------------------------------------------------------------------
def _check_auth() -> bool:
    try:
        correct = st.secrets["APP_PASSWORD"]
    except Exception:
        return True  # lokálne bez secrets = voľný prístup

    if st.session_state.get("authenticated"):
        return True

    st.title("🔒 Prístup chránený heslom")
    pwd = st.text_input("Heslo", type="password")
    if st.button("Prihlásiť"):
        if pwd == correct:
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            st.error("Nesprávne heslo.")
    st.stop()

_check_auth()

_OPTIONS = {lg.label(season): (lg, season) for lg, season in available()}


# ---------------------------------------------------------------------------
# NAČÍTANIE DÁT
# ---------------------------------------------------------------------------

@st.cache_data
def get_df(data_dir_str: str, csv_mtime: float = 0.0):
    return load_data(Path(data_dir_str))


def _csv_mtime(data_dir_str: str) -> float:
    p = Path(data_dir_str) / "matches.csv"
    return p.stat().st_mtime if p.exists() else 0.0


@st.cache_data
def get_history(data_dir_str: str, csv_mtime: float = 0.0):
    return load_history(Path(data_dir_str))


@st.cache_data(ttl=300)
def get_upcoming(data_dir_str: str, layout: str, days_ahead: int = 5) -> list[dict]:
    return load_upcoming(Path(data_dir_str), layout, days_ahead)


# ---------------------------------------------------------------------------
# HLAVNÁ APPKA
# ---------------------------------------------------------------------------

st.set_page_config(page_title="Futbal — Fair kurzy", page_icon="⚽", layout="wide")

# Sidebar
with st.sidebar:
    st.header("Nastavenia")
    league_name = st.selectbox("Liga", list(_OPTIONS.keys()))
    LEAGUE, SEASON = _OPTIONS[league_name]
    DATA_DIR = LEAGUE.data_dir(SEASON)
    data_dir_str = str(DATA_DIR)
    st.divider()
    n_lines = st.slider("Počet zobrazených línií", min_value=3, max_value=12, value=5)
    margin_pct = st.slider("Marža bookmakera %", min_value=4, max_value=15, value=8)
    st.session_state["bm_margin"] = margin_pct / 100
    balanced = 2 / (1 + margin_pct / 100)
    st.caption(f"Pri 50/50: O={balanced:.2f}  U={balanced:.2f}")
    st.divider()
    st.caption(f"Model: Poisson exp-decay={DECAY}")
    st.caption(f"Dáta: {LEAGUE.source}")
    st.divider()

    def _show_result(res) -> None:
        if res.message:
            (st.success if res.ok else st.warning)(res.message)
        for err in res.errors:
            st.error(err)

    if LEAGUE.can_update(SEASON):
        if st.button("🔄 Aktualizovať dáta", width="stretch"):
            with st.spinner(f"Aktualizujem {LEAGUE.name} ({LEAGUE.source}) …"):
                _res = LEAGUE.update(SEASON)
            st.cache_data.clear()
            st.session_state["_update_result"] = _res
            st.rerun()
        if LEAGUE.referee_action:
            _ref_label, _ref_fn = LEAGUE.referee_action
            if st.button(_ref_label, width="stretch"):
                with st.spinner("Sťahujem rozhodcov …"):
                    try:
                        _res = _ref_fn(DATA_DIR)
                    except Exception as _exc:
                        _res = UpdateResult("", [f"{type(_exc).__name__}: {_exc}"])
                st.cache_data.clear()
                st.session_state["_update_result"] = _res
                st.rerun()
        if "_update_result" in st.session_state:
            _show_result(st.session_state.pop("_update_result"))
    else:
        st.caption("Sezóna je uzavretá — dáta sa už neaktualizujú.")

    if st.button("Reštart", width="stretch"):
        import importlib, config, model.core
        importlib.reload(config)
        importlib.reload(model.core)
        st.cache_data.clear()
        st.session_state.pop("_manual_pred", None)
        st.session_state.pop("_bt_results", None)
        st.rerun()

st.title(f"⚽ {league_name}")

# Načítaj dáta
_mtime = _csv_mtime(data_dir_str)
try:
    df = get_df(data_dir_str, csv_mtime=_mtime)
except Exception as e:
    st.error(f"Chyba pri načítaní dát: {e}")
    df = None

history = None
if df is not None:
    try:
        history = get_history(data_dir_str, csv_mtime=_mtime)
    except Exception as e:
        st.warning(f"Históriu predošlej sezóny sa nepodarilo načítať: {e}")
    st.caption(f"Model počíta aj s predošlou sezónou: {len(history)} zápasov." if history is not None
               else "Predošlá sezóna nie je k dispozícii, model počíta len z vybranej.")

upcoming = get_upcoming(data_dir_str, LEAGUE.layout) if df is not None else []

_is_manual_league = LEAGUE.manual_only

if df is None or not upcoming or _is_manual_league:
    if df is not None:
        if _is_manual_league:
            st.info(
                f"Načítané historické dáta ({len(df)} zápasov). "
                "Zadaj tímy manuálne pre predikciu."
            )
            _teams = sorted(set(df["home_team"].dropna()) | set(df["away_team"].dropna()))
            mc1, mc2 = st.columns(2)
            with mc1:
                _manual_home = st.selectbox("Domáci tím", _teams, key="manual_home")
            with mc2:
                _manual_away = st.selectbox("Hosťujúci tím",
                                            [t for t in _teams if t != _manual_home],
                                            key="manual_away")
            _referees = sorted(df["referee"].dropna().unique())
            _manual_ref = st.selectbox("Rozhodca (voliteľné)", [""] + _referees, key="manual_ref")
            if st.button("Vypočítať predikciu", width="stretch"):
                try:
                    _pred = cached_predict(df, _manual_home, _manual_away, _manual_ref or None,
                                          data_v=_mtime, league=league_name, _history=history)
                    st.session_state["_manual_pred"] = (_manual_home, _manual_away, _manual_ref, _pred)
                except Exception as _e:
                    st.error(f"Chyba predikcie: {_e}")

            if "_manual_pred" in st.session_state:
                _mh, _ma, _mr, _mpred = st.session_state["_manual_pred"]
                _mk = f"{_mh}_{_ma}".replace(" ", "_")
                st.divider()
                st.markdown(f"### {_mh} vs {_ma}")
                if _mr:
                    st.caption(f"Rozhodca: {_mr}")

                _manual_upcoming = [{
                    "home": _mh,
                    "away": _ma,
                    "date": "",
                    "referee": _mr or "",
                    "match_id": 0,
                }]
                show_value_bets(_manual_upcoming, {_mk: _mpred}, DATA_DIR)
                st.divider()

                _tabs = st.tabs([MARKET_LABELS[m] for m in MARKET_LABELS])
                for _tab, (_market, _label) in zip(_tabs, MARKET_LABELS.items()):
                    with _tab:
                        show_market(_mk, _market, _label, _mpred[_market], n_lines, _mh, _ma, df)
        else:
            _lookahead = get_upcoming(data_dir_str, LEAGUE.layout, days_ahead=21)
            if _lookahead:
                from datetime import datetime as _dt
                def _sort_key(m):
                    d = _parse_match_date(m.get("date", ""))
                    return d if d else _dt.max
                _next = min(_lookahead, key=_sort_key)
                _label = f"{_next['home']} — {_next['away']}"
                _date_part = f" ({_next['date']})" if _next.get("date") else ""
                st.info(f"Žiadne zápasy v najbližších 3 dňoch. Najbližší: **{_label}**{_date_part}")
            else:
                fetch_hint = f"`{LEAGUE.update_cli}`"
                st.info(f"Žiadne nadchádzajúce zápasy. Spusti najprv: {fetch_hint}")

else:
    st.markdown(f"**{len(upcoming)} nadchádzajúcich zápasov** — zadaj kurzy bookmakera a uvidíš kde je hodnota.")
    st.divider()

    all_predictions: dict = {}
    _needs_ref_select = LEAGUE.referee_select
    for _m in upcoming:
        _mk = f"{_m['home']}_{_m['away']}".replace(" ", "_")
        try:
            _mot_h = float(st.session_state.get(f"{_mk}_mot_home", 1.0))
            _mot_a = float(st.session_state.get(f"{_mk}_mot_away", 1.0))
            _ref = _m['referee'] or (st.session_state.get(f"{_mk}_referee_override", "") if _needs_ref_select else "")
            all_predictions[_mk] = cached_predict(
                df, _m['home'], _m['away'], _ref or None, _mot_h, _mot_a,
                data_v=_mtime, league=league_name, _history=history
            )
        except Exception:
            pass

    show_value_bets(upcoming, all_predictions, DATA_DIR)
    st.divider()

    for match in upcoming:
        render_match(match, df, n_lines, league_name, _needs_ref_select, data_v=_mtime, history=history)

    st.divider()
    st.caption("Edge = (pravdepodobnosť modelu × kurz bookmakera) − 1. Stávkuj len ak edge > 0.")

# História tipov a backtest — viditeľné vždy (nezávisia od upcoming)
if df is not None:
    with st.expander("📋 História tipov", expanded=False):
        tips_df = load_tips(DATA_DIR)

        for _grp, _title in (("recommend", "✅ Odporúčané stávky"), ("watch", "👁 Len sledované (virtuálny vklad)")):
            _g = tips_summary(tips_df, _grp)
            if _g["pending"] + _g["won"] + _g["lost"] == 0:
                continue
            st.markdown(f"**{_title}**")
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Pending", _g["pending"])
            m2.metric("Vyhrané", _g["won"])
            m3.metric("Prehrané", _g["lost"])
            m4.metric("Profit (j.)", f"{_g['profit']:+.2f}")
            m5.metric("ROI", f"{_g['roi']:.1%}" if _g["roi"] is not None else "—")

        c_settle, c_refresh = st.columns([1, 1])
        with c_settle:
            if st.button("✅ Vyhodnoť tipy", key="settle_tips_btn", width="stretch"):
                with st.spinner("Vyhodnocujem..."):
                    settled, errs = settle_tips(DATA_DIR, github_token=get_github_token())
                if errs:
                    st.warning(f"Vyhodnotených: {settled}, chyby: {errs}")
                    st.rerun()
                elif settled > 0:
                    st.success(f"Vyhodnotených: {settled} tipov.")
                    st.rerun()
                else:
                    # Skontroluj či sú pending tipy pre minulé zápasy bez výsledkov
                    from datetime import datetime as _dt2, timedelta as _td
                    _fresh = load_tips(DATA_DIR)
                    _pending = _fresh[_fresh["status"] == "pending"] if not _fresh.empty else _fresh
                    _stale = []
                    for _, _tip in _pending.iterrows():
                        _raw_date = str(_tip.get("match_date", "")).strip()
                        _match_date_str = "" if _raw_date.lower() in ("nan", "none", "") else _raw_date
                        _md = _parse_match_date(_match_date_str) if _match_date_str else None
                        if _md is None:
                            # Fallback: ak match_date chýba, použi recorded_at + 1 deň
                            _rec = str(_tip.get("recorded_at", "")).strip()
                            try:
                                _rec_dt = _dt2.strptime(_rec[:16], "%Y-%m-%d %H:%M")
                                if _rec_dt < _dt2.now() - _td(hours=24):
                                    _md = _rec_dt
                            except Exception:
                                pass
                        if _md and _md < _dt2.now():
                            _label = _match_date_str or str(_tip.get("recorded_at", ""))[:10]
                            _stale.append(f"{_tip['home_team']} — {_tip['away_team']} ({_label})")
                    if _stale:
                        _refresh_hint = "🔄 Aktualizovať dáta"
                        st.warning(
                            f"Zápas ešte nemá stiahnutý výsledok. "
                            f"Klikni **{_refresh_hint}** v sidebari a potom skús znova.\n\n"
                            + "\n".join(f"- {s}" for s in _stale)
                        )
                    else:
                        st.info("Žiadne tipy na vyhodnotenie (zápasy ešte nenastali).")
        with c_refresh:
            if st.button("🔄 Obnoviť históriu", key="refresh_tips_btn", width="stretch"):
                st.rerun()

        if not tips_df.empty:
            display_cols = ["recorded_at", "home_team", "away_team", "market",
                            "bet_type", "line", "direction", "model_prob",
                            "bm_odds", "edge", "stake", "status", "actual_value", "profit"]
            show_df = tips_df[[c for c in display_cols if c in tips_df.columns]].copy()
            for col in ("model_prob", "edge"):
                if col in show_df.columns:
                    show_df[col] = pd.to_numeric(show_df[col], errors="coerce").map(
                        lambda v: f"{v:.1%}" if pd.notna(v) else "")
            st.dataframe(show_df, hide_index=True, width="stretch")
        else:
            st.info("Zatiaľ žiadne uložené tipy. Zadaj BM kurzy a klikni 💾 Uložiť tipy.")

    with st.expander("🔬 Backtest modelu", expanded=False):
        if st.button("Spustiť backtest", key="run_backtest_btn"):
            with st.spinner("Počítam walk-forward backtest — chvíľu strpenia..."):
                bt = run_backtest(df, league=league_name, _history=history)
            st.session_state["_bt_results"] = bt
        bt = st.session_state.get("_bt_results")
        if bt is not None:
            if bt.empty:
                st.warning("Nedostatok historických dát.")
            else:
                _show_backtest(bt)

_data_root = Path(__file__).resolve().parent / "data"
_league_tips_frames = []
for _ld in sorted(_data_root.iterdir()):
    if _ld.is_dir():
        _tp = _ld / "tips.csv"
        if _tp.exists():
            _lf = pd.read_csv(_tp, dtype=str)
            _known = from_dir(_ld)
            _lf.insert(0, "league", _known[0].label(_known[1]) if _known else _ld.name)
            _league_tips_frames.append(_lf)

if _league_tips_frames:
    with st.expander("📊 Všetky tipy — súhrnný prehľad", expanded=False):
        _all_df = pd.concat(_league_tips_frames, ignore_index=True)
        _all_df["stake"] = pd.to_numeric(_all_df["stake"], errors="coerce")
        _all_df["bm_odds"] = pd.to_numeric(_all_df["bm_odds"], errors="coerce")
        # Prepočítaj profit podľa aktuálneho stake
        _all_df["profit"] = _all_df.apply(
            lambda r: round((r["bm_odds"] - 1) * r["stake"], 2) if r["status"] == "won"
            else (-r["stake"] if r["status"] == "lost" else float("nan")),
            axis=1,
        )

        # Filtre
        _league_filter = st.multiselect(
            "Filtruj ligu", options=sorted(_all_df["league"].unique()),
            default=sorted(_all_df["league"].unique()), key="all_tips_league_filter"
        )
        _col_f1, _col_f2 = st.columns(2)
        with _col_f1:
            _status_filter = st.multiselect(
                "Filtruj status", options=["won", "lost", "pending"],
                default=["won", "lost", "pending"], key="all_tips_status_filter"
            )
        with _col_f2:
            _market_options = sorted(_all_df["market"].dropna().unique())
            _market_filter = st.multiselect(
                "Filtruj market", options=_market_options,
                default=_market_options, key="all_tips_market_filter"
            )
        _filtered = _all_df[
            _all_df["league"].isin(_league_filter)
            & _all_df["status"].isin(_status_filter)
            & _all_df["market"].isin(_market_filter)
        ]

        # Metriky celkovo (z filtrovaných dát)
        _settled = _filtered[_filtered["status"].isin(["won", "lost"])]
        _total_profit = _settled["profit"].sum()
        _total_stake = _settled["stake"].sum()
        _roi = _total_profit / _total_stake if _total_stake > 0 else None
        _cm1, _cm2, _cm3, _cm4, _cm5 = st.columns(5)
        _cm1.metric("Celkom tipov", len(_filtered))
        _cm2.metric("Vyhrané", int((_filtered["status"] == "won").sum()))
        _cm3.metric("Prehrané", int((_filtered["status"] == "lost").sum()))
        _cm4.metric("Profit (j.)", f"{_total_profit:+.2f}")
        _cm5.metric("ROI", f"{_roi:.1%}" if _roi is not None else "—")

        # Súhrn per liga (z filtrovaných dát)
        st.markdown("**Per liga:**")
        _league_grp = []
        for _lg, _grp in _filtered.groupby("league"):
            _s = _grp[_grp["status"].isin(["won", "lost"])]
            _p = _s["profit"].sum()
            _sk = _s["stake"].sum()
            _league_grp.append({
                "Liga": _lg,
                "Tipy": len(_grp),
                "Won": int((_grp["status"] == "won").sum()),
                "Lost": int((_grp["status"] == "lost").sum()),
                "Pending": int((_grp["status"] == "pending").sum()),
                "Profit": round(_p, 2),
                "ROI": f"{_p/_sk:.1%}" if _sk > 0 else "—",
            })
        if _league_grp:
            st.dataframe(pd.DataFrame(_league_grp), hide_index=True, width="stretch")
        else:
            st.info("Žiadne tipy zodpovedajú filtru.")

        # Detailná tabuľka
        st.markdown("**Detailná história:**")
        _disp_cols = ["league", "recorded_at", "home_team", "away_team", "market",
                      "bet_type", "line", "direction", "bm_odds", "edge",
                      "stake", "status", "actual_value", "profit"]
        st.dataframe(
            _filtered[[c for c in _disp_cols if c in _filtered.columns]],
            hide_index=True, width="stretch"
        )
