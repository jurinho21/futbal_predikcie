"""Ktoré uložené zápasy má zmysel sťahovať znova: odohrané bez výsledku a tie v najbližších dňoch."""
from __future__ import annotations

from datetime import date, datetime, timedelta

DAYS_AHEAD = 4      # kvôli rozhodcovi a zmene termínu


def is_far(text: str, today: date | None = None) -> bool:
    """True, ak je dátum (RRRR-MM-DD…) ďalej ako DAYS_AHEAD dní. Nečitateľný dátum nie je „ďaleko“."""
    try:
        day = datetime.fromisoformat(str(text)[:10]).date()
    except ValueError:
        return False
    return day > (today or date.today()) + timedelta(days=DAYS_AHEAD)
