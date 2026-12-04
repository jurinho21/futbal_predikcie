"""
Verzia modelu zapisovaná ku každému tipu, aby sa výsledky pred zmenou a po zmene nepomiešali.
Mení sa sama, keď sa zmení výpočet (model/eb.py, model/core.py) alebo nastavenie modelu v config.py.
Hranice a výber tipov do verzie nepatria.
"""
import hashlib
from pathlib import Path

import config

_PREFIXES = ("EB_", "DERBY", "CORNERS", "DECAY")


def model_version() -> str:
    here = Path(__file__).resolve().parent
    h = hashlib.sha1()
    for name in ("eb.py", "core.py"):
        h.update((here / name).read_bytes().replace(b"\r\n", b"\n"))
    for key in sorted(k for k in dir(config) if k.startswith(_PREFIXES)):
        value = getattr(config, key)
        h.update(f"{key}={sorted(value, key=repr) if isinstance(value, (set, frozenset)) else value!r};".encode())
    return h.hexdigest()[:7]


_RULES = ("RULES_LOGIC", "BET_POLICY", "EDGE_RECOMMEND_MIN", "BEST_ALT_MIN_EDGE", "BEST_MAX_ODDS",
          "VALUE_MIN_EDGE", "VALUE_MAX_ODDS", "X1X2_MIN_PROB", "X1X2_WATCH_OUTCOMES", "AUTO_STAKE")


def rules_version() -> str:
    """Odtlačok pravidiel výberu tipov (hranice, overené trhy, vklad a verzia logiky výberu)."""
    h = hashlib.sha1()
    for key in _RULES:
        value = getattr(config, key)
        if isinstance(value, dict):
            value = sorted(value.items())
        elif isinstance(value, (set, frozenset)):
            value = sorted(value)
        h.update(f"{key}={value!r};".encode())
    return h.hexdigest()[:7]
