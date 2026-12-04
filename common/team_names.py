"""
Zjednotenie názvov tímov medzi sezónami.

Zdroj dát občas premenuje klub medzi sezónami. Model by ho potom považoval za nový tím
a jeho históriu by zahodil. Kľúčom je starý názov, hodnotou názov z aktuálnej sezóny.
"""

from __future__ import annotations

import pandas as pd

TEAM_ALIASES: dict[str, dict[str, str]] = {
    "proleague": {
        "Royal Sporting Club Anderlecht": "RSC Anderlecht",
        "Royale Union St-Gilloise": "Royale Union Saint-Gilloise",
        "Sporting de Charleroi": "Sporting Charleroi",
        "Cercle Brugge KSV": "Cercle Brugge",
    },
}


def apply_aliases(df: pd.DataFrame, league_key: str) -> pd.DataFrame:
    """Vráti kópiu s aktuálnymi názvami tímov (stĺpce home_team, away_team)."""
    aliases = TEAM_ALIASES.get(league_key)
    if not aliases:
        return df
    df = df.copy()
    for col in ("home_team", "away_team"):
        if col in df.columns:
            df[col] = df[col].replace(aliases)
    return df
