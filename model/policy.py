"""
policy.py — rozhodnutie, ktorá stávka sa odporúča a ktorá sa len sleduje.

Čistá funkcia bez závislosti na UI. Pravidlá a hranice sú v config.py (BET_POLICY, EDGE_*, X1X2_*).
"""
from dataclasses import dataclass

from config import (
    BET_POLICY, EDGE_RECOMMEND_MIN, EDGE_SANITY_MAX,
    X1X2_MIN_PROB, X1X2_WATCH_OUTCOMES, BIG_EDGE_STAKE_FACTOR,
)

RECOMMEND = "recommend"
WATCH = "watch"


@dataclass(frozen=True)
class BetClass:
    recommendation: str      # "recommend" | "watch"
    flag: str                # "" | "veľký edge" | "podozrivý edge"
    stake_factor: float      # násobok vkladu (1.0 alebo BIG_EDGE_STAKE_FACTOR)
    reason: str              # krátke vysvetlenie pre UI


def classify_bet(market: str, bet_type: str, direction: str, prob: float, edge: float) -> BetClass:
    """Zaradí stávku medzi odporúčané a sledované.

    Poradie pravidiel:
      1. 1X2 remíza -> watch
      2. 1X2 s P(model) < X1X2_MIN_PROB -> watch
      3. edge < EDGE_RECOMMEND_MIN -> watch
      4. trh nie je v BET_POLICY ako "recommend" -> watch (pri edge > EDGE_SANITY_MAX s príznakom "podozrivý edge")
      5. overený trh s edge > EDGE_SANITY_MAX -> recommend s príznakom "veľký edge" a zníženým vkladom
      6. inak recommend
    """
    big = edge > EDGE_SANITY_MAX
    if bet_type == "1x2":
        if str(direction) in X1X2_WATCH_OUTCOMES:
            return BetClass(WATCH, "", 1.0, "remíza sa len sleduje")
        if prob < X1X2_MIN_PROB:
            return BetClass(WATCH, "", 1.0, f"P(model) pod {X1X2_MIN_PROB:.0%}")
    if edge < EDGE_RECOMMEND_MIN:
        return BetClass(WATCH, "", 1.0, f"edge pod {EDGE_RECOMMEND_MIN:.0%}")
    if BET_POLICY.get((market, bet_type), WATCH) != RECOMMEND:
        return BetClass(WATCH, "podozrivý edge" if big else "", 1.0, "trh bez overenej výhody")
    if big:
        return BetClass(RECOMMEND, "veľký edge", BIG_EDGE_STAKE_FACTOR, "veľký edge na overenom trhu")
    return BetClass(RECOMMEND, "", 1.0, "overený trh")


def estimate_counter_odds(odds: float, margin: float) -> float | None:
    """Odhad kurzu na opačnú stranu z marže. Len orientačný — nikdy sa z neho nepočíta value bet."""
    if not odds or odds <= 1.01:
        return None
    fair_p = (1.0 / odds) / (1.0 + margin)
    other_gross = (1.0 - fair_p) * (1.0 + margin)
    return round(1.0 / other_gross, 2) if other_gross > 0.01 else None
