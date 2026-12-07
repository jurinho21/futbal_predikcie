"""
config.py — centrálna konfigurácia Niké liga projektu
Všetky laditeľné parametre a definície trhov sú tu.
"""

# ---------------------------------------------------------------------------
# PARAMETRE MODELU
# ---------------------------------------------------------------------------

DECAY = 0.07          # decay pre zobrazované priemery a 1X2 win-rate (predikcie používajú EB_DECAY_DEFAULT)
CREDIBILITY_K = 10    # pri 10 zápasoch = 50/50 váha model vs empirika
REFEREE_MIN = 5       # min zápasov rozhodcu na zobrazenie jeho štatistík (vplyv na predikciu rieši EB)

# Stiahnutie lambda k priemeru pre 1X2 (vyhladzuje extrémne predikcie)
X1X2_SHRINKS = {
    "fouls": 0.6,
    "shots_on_target": 0.6,
    "corners": 0.6,
    "yellow_cards": 0.6,
}

# ---------------------------------------------------------------------------
# DEFINÍCIE TRHOV
# ---------------------------------------------------------------------------

MARKETS = {
    "fouls": {
        "home_col": "home_fouls",
        "away_col": "away_fouls",
        "total_col": "total_fouls",
    },
    "shots_on_target": {
        "home_col": "home_shots_on_target",
        "away_col": "away_shots_on_target",
        "total_col": "total_sot",
    },
    "corners": {
        "home_col": "home_corners",
        "away_col": "away_corners",
        "total_col": "total_corners",
    },
    "yellow_cards": {
        "home_col": "home_yellow",
        "away_col": "away_yellow",
        "total_col": "total_yellow",
    },
}

MARKET_LABELS = {
    "fouls": "Fauly",
    "shots_on_target": "Strely na bránu",
    "corners": "Rohové kopy",
    "yellow_cards": "Žlté karty",
}

# Doplnkové trhy (model/extra.py): v BET_POLICY nie sú, takže tipy na ne idú len medzi sledované
EXTRA_MARKETS = {
    "shots": {"home_col": "home_shots", "away_col": "away_shots", "total_col": "total_shots"},
    "offsides": {"home_col": "home_offsides", "away_col": "away_offsides", "total_col": "total_offsides"},
}
EXTRA_MARKET_LABELS = {"shots": "Strely spolu", "offsides": "Ofsajdy"}
# Úroveň minulej sezóny sa pred výpočtom posunie k tejto: (n * táto + K * minulá) / (n + K).
# Striel je v 2026/27 viac; spätný test 7. 12. 2026 (898 zápasov): K=20 lepšie než bez posunu.
EXTRA_LEVEL_K = {"shots": 20}

# Zobrazované línie pre totálne O/U
MARKET_LINES = {
    "fouls": [l + 0.5 for l in range(14, 36)],
    "shots_on_target": [l + 0.5 for l in range(3, 18)],
    "corners": [l + 0.5 for l in range(5, 18)],
    "yellow_cards": [l + 0.5 for l in range(1, 10)],
    "shots": [l + 0.5 for l in range(15, 40)],
    "offsides": [l + 0.5 for l in range(0, 10)],
}

# Zobrazované línie pre individuálne tímové štatistiky
TEAM_LINES = {
    "fouls": [l + 0.5 for l in range(7, 23)],
    "shots_on_target": [l + 0.5 for l in range(1, 11)],
    "corners": [l + 0.5 for l in range(1, 11)],
    "yellow_cards": [l + 0.5 for l in range(0, 6)],
    "shots": [l + 0.5 for l in range(4, 25)],
    "offsides": [l + 0.5 for l in range(0, 6)],
}

# Kľúče výsledného dicts pre 1X2 výstupy
X1X2_KEYS = {
    "fouls": "foul_1x2",
    "shots_on_target": "sot_1x2",
    "corners": "corner_1x2",
    "yellow_cards": "yellow_1x2",
    "shots": "shots_1x2",
    "offsides": "offsides_1x2",
}

X1X2_LABELS = {
    "shots_on_target": "Viac striel na bránu — 1X2",
    "corners": "Viac rohov — 1X2",
    "yellow_cards": "Viac žltých kariet — 1X2",
    "shots": "Viac striel — 1X2",
    "offsides": "Viac ofsajdov — 1X2",
}

TEAM_STAT_LABELS = {
    "fouls": "fauly",
    "shots_on_target": "SoT",
    "corners": "rohy",
    "yellow_cards": "žlté karty",
    "shots": "strely",
    "offsides": "ofsajdy",
}

# Maximálny fair kurz pre X v 1X2 — ak by bol vyšší, prebytok sa prerozdelí na 1 a 2
# Metóda výpočtu 1X2 špeciálov: "nb" = rozdiel NB rozdelení z lambd EB modelu, "winrate" = staré win-rate
X1X2_METHOD = "nb"
# Korekcia pravdepodobnosti remízy (1.0 = bez zmeny); nastavuje sa podľa backtestu
X1X2_DRAW_SCALE = {"yellow_cards": 1.4}  # žlté karty: remíz je viac než pri nezávislých NB (Nike liga aj Chance liga)

X1X2_MAX_DRAW_ODDS = {
    "fouls": 15,
    "shots_on_target": 9,
    "corners": 10,
    "yellow_cards": 4.5,
}

X1X2_MIN_DRAW_ODDS = {
    "corners": 6,
}

# Unifikovaný rozsah línií pre hit rate výpočty (oba moduly používali rôzne rozsahy: 35 vs 40)
HR_LINES = tuple(l + 0.5 for l in range(0, 40))

# ---------------------------------------------------------------------------
# UI PRAHY PRE ZOBRAZENIE EDGE
# ---------------------------------------------------------------------------

EDGE_GREEN = 0.08
EDGE_YELLOW = 0.03

# ---------------------------------------------------------------------------
# SEZÓNNY BLENDING
# ---------------------------------------------------------------------------
# Váhy pri prechode na novú sezónu podľa počtu odohraných zápasov na danej strane (H alebo A).
# n_new=0 → 100% stará sezóna, n_new>=5 → 100% nová (implicitné).
# Formát: (max_n_new, w_old)
SEASON_BLEND_STEPS = [
    (0, 1.0),
    (1, 0.8),
    (2, 0.6),
    (3, 0.4),
    (4, 0.2),
]


# ---------------------------------------------------------------------------
# MODEL (nikeliga_eb.py) — zmršťovací model
# ---------------------------------------------------------------------------
# "shots_index" = zložený index rohov a striel; v spätnom teste (10 líg, 3 503 zápasov, 2025/26 aj 2026/27)
# mal pri rohoch menšiu chybu než "direct". "index" a "pressure" potrebujú aj xG a držanie lopty.
CORNERS_MODE = "shots_index"   # "direct" | "shots_index" | "index" | "pressure"
YELLOW_MODE = "direct"         # "direct" | "via_fouls" | "blend" (via_fouls/blend žlté karty nezlepšili, ponechané direct)
SOT_MODE = "index"             # "direct" | "via_shots" | "index" (zložený index SoT+strely+xG; v backtestoch na oboch sezónach ≥ direct)
EB_DECAY_DEFAULT = 0.04       # v rozsahu 0–0,07 sa výsledky v backtestoch štatisticky nelíšia
EB_DECAY = {}                  # decay na zápas podľa trhu; prázdne = EB_DECAY_DEFAULT
EB_OLD_SEASON_W = 0.6          # váha zápasov z predošlých sezón
EB_ICC_PRIOR_STRENGTH = 80     # koľko "zápasov" váži prior pri odhade ICC
# Úroveň ligy pre vybrané trhy: priemer = (n_tejto * priemer_tejto + K * priemer_minulej) / (n_tejto + K),
# tímy a rozhodcovia sa porovnávajú s priemerom vlastnej sezóny. Trh, ktorý tu nie je, používa EB_OLD_SEASON_W.
# Overené len pre fauly (v Premier League stúpol počet faulov a model ho podhodnocoval).
EB_LEVEL_K = {"fouls": 60}

# Derby a veľké rivality: o koľko faulov (spolu) viac než by zodpovedalo tímom.
# Odhad z 10 líg 2025/26 + 2026/27: +2,1 (95 % interval 1,5 až 2,8). Zoznam je zostavený ručne; poradie tímov nerozhoduje.
DERBY_FOULS = 2.0
# To isté pre žlté karty. Spätný test 10 líg (178 derby): model bez príplatku čakal o 0,8 karty menej.
DERBY_YELLOW = 0.8
DERBIES = [
    # Premier League
    ("Arsenal", "Tottenham"), ("Newcastle", "Sunderland"), ("Liverpool", "Everton"), ("Man United", "Man City"),
    ("Man United", "Liverpool"), ("Brighton", "Crystal Palace"), ("Chelsea", "Tottenham"), ("Chelsea", "Arsenal"),
    ("Chelsea", "Fulham"), ("Arsenal", "West Ham"), ("Tottenham", "West Ham"), ("Aston Villa", "Wolves"),
    ("Leeds", "Man United"),
    # Bundesliga
    ("Dortmund", "Schalke 04"), ("Hamburg", "St Pauli"), ("Werder Bremen", "Hamburg"), ("FC Koln", "M'gladbach"),
    ("FC Koln", "Leverkusen"), ("Mainz", "Ein Frankfurt"), ("Stuttgart", "Freiburg"), ("Dortmund", "Bayern Munich"),
    # La Liga
    ("Real Madrid", "Barcelona"), ("Real Madrid", "Ath Madrid"), ("Sevilla", "Betis"), ("Ath Bilbao", "Sociedad"),
    ("Barcelona", "Espanol"), ("Valencia", "Levante"), ("Valencia", "Villarreal"), ("Real Madrid", "Getafe"),
    # Serie A
    ("Milan", "Inter"), ("Roma", "Lazio"), ("Juventus", "Torino"), ("Juventus", "Inter"), ("Napoli", "Roma"),
    ("Fiorentina", "Juventus"), ("Atalanta", "Verona"), ("Fiorentina", "Pisa"), ("Genoa", "Torino"),
    # Ligue 1
    ("PSG", "OM"), ("OL", "OM"), ("RC Lens", "LOSC"), ("Brest", "Rennes"), ("FC Nantes", "Rennes"),
    ("AS Monaco", "OGC Nice"),
    # Eredivisie
    ("Ajax", "Feyenoord"), ("Ajax", "PSV"), ("PSV", "Feyenoord"), ("Feyenoord", "Sparta Rotterdam"),
    ("Feyenoord", "Excelsior Rotterdam"), ("Sparta Rotterdam", "Excelsior Rotterdam"),
    ("FC Twente", "Heracles Almelo"),
    # Chance liga
    ("AC Sparta Praha", "SK Slavia Praha"), ("AC Sparta Praha", "Bohemians Praha 1905"),
    ("SK Slavia Praha", "Bohemians Praha 1905"), ("SK Slavia Praha", "FK Dukla Praha"),
    ("AC Sparta Praha", "FK Dukla Praha"), ("SK Sigma Olomouc", "FC Baník Ostrava"),
    ("FC Baník Ostrava", "MFK Karviná"), ("FC Zlín", "1.FC Slovácko"), ("FK Jablonec", "FC Slovan Liberec"),
    ("FC Hradec Králové", "FK Pardubice"), ("FC Zbrojovka Brno", "SK Artis Brno"),
    # Niké liga
    ("FC Spartak Trnava", "ŠK Slovan Bratislava"), ("ŠK Slovan Bratislava", "FC DAC 1904 Dunajská Streda"),
    ("MŠK Žilina", "AS Trenčín"), ("FC Košice", "FC Tatran Prešov"), ("MFK Ružomberok", "MŠK Žilina"),
    # Primeira Liga
    ("Benfica", "Sp Lisbon"), ("Benfica", "Porto"), ("Porto", "Sp Lisbon"), ("Guimaraes", "Sp Braga"),
    # Jupiler Pro League
    ("RSC Anderlecht", "Club Brugge"), ("RSC Anderlecht", "Standard de Liège"), ("Club Brugge", "Cercle Brugge"),
    ("KAA Gent", "Club Brugge"), ("RSC Anderlecht", "Royale Union Saint-Gilloise"),
    ("Standard de Liège", "Sporting Charleroi"),
]
# Priory ICC (podiel rozptylu vysvetlený tímom/rozhodcom), odhad zo sezóny 2025/26 (192 zápasov).
# commit = čo tím produkuje, receive = čo proti nemu produkujú súperi, referee = efekt rozhodcu na total.
EB_ICC_PRIORS = {
    "fouls":           {"commit": 0.095, "receive": 0.095, "referee": 0.04},
    "shots_on_target": {"commit": 0.064, "receive": 0.018, "referee": 0.0},
    "shots":           {"commit": 0.099, "receive": 0.036, "referee": 0.028},
    "corners":         {"commit": 0.02,  "receive": 0.04,  "referee": 0.016},
    "yellow_cards":    {"commit": 0.037, "receive": 0.006, "referee": 0.094},
    "sot_index":       {"commit": 0.145, "receive": 0.04,  "referee": 0.0},
    "corners_index":   {"commit": 0.107, "receive": 0.134, "referee": 0.016},
    "corners_pressure": {"commit": 0.176, "receive": 0.136, "referee": 0.016},
    "yellow_per_foul": {"commit": 0.03,  "receive": 0.0,   "referee": 0.10},
    "_default":        {"commit": 0.05,  "receive": 0.03,  "referee": 0.02},
}
# Edge nad touto hranicou je v takejto lige podozrivý (chyba v kurze/línii/strane, alebo prehnaný model)
EDGE_SANITY_MAX = 0.30

# ---------------------------------------------------------------------------
# ODPORÚČANÉ vs. SLEDOVANÉ STÁVKY (model/policy.py)
# ---------------------------------------------------------------------------
# Rozsah stávky (bet_type): "total", "home", "away", "1x2".
# "recommend" = trh, kde model v backtestoch (10 líg, 2026/27 mimo vzorky) konzistentne prekonáva priemer ligy.
# "watch"     = len sledovať a zapisovať do ledgera; po zbere kurzov sa rozhodne na dátach.
# Čo tu nie je uvedené, sa berie ako "watch".
BET_POLICY = {
    ("fouls", "total"): "recommend",
    ("fouls", "home"): "recommend",
    ("fouls", "away"): "recommend",
    ("fouls", "1x2"): "recommend",
    ("shots_on_target", "home"): "recommend",
    ("shots_on_target", "away"): "recommend",
    ("shots_on_target", "1x2"): "recommend",
}
EDGE_RECOMMEND_MIN = 0.10        # najlepšie tipy: pod touto hranicou len sledovať
X1X2_MIN_PROB = 0.50             # 1X2: model musí dávať výberu aspoň 50 % (tam je kalibrácia overená)
X1X2_WATCH_OUTCOMES = ("X",)     # remíza sa len sleduje (7-10 % výskyt, veľký rozptyl)
BIG_EDGE_STAKE_FACTOR = 1.0      # veľký edge na overenom trhu vklad nekráti; vyhodnocuje sa zvlášť podľa pásma edge

# Automatický zápis a vyhodnocovanie tipov (web/autotips.py)
AUTO_STAKE = 1.0                 # vklad každého tipu
BEST_ALT_MIN_EDGE = 0.05         # najlepšie tipy: edge aj len z dát tejto sezóny aspoň toľko
BEST_MAX_ODDS = 3.50             # najlepšie tipy: vyšší kurz patrí medzi value tipy
VALUE_MIN_EDGE = 0.10            # value tipy: najmenší zapisovaný edge
CLOSING_MAX_HOURS = 12           # záverečný kurz: odpísanie najviac toľkoto hodín pred výkopom
# Zmrazenie pravidiel výberu: kým nebude vyhodnotených RULES_FREEZE_TARGET najlepších tipov, nemeniť
# hranice vyššie, BET_POLICY ani logiku v web/autotips.py. Test porovnáva RULES_FROZEN_VERSION s odtlačkom
# nastavenia; pri zámernej zmene logiky zvýš RULES_LOGIC a zapíš nový odtlačok aj dátum.
RULES_LOGIC = 2
RULES_FROZEN_SINCE = "2026-12-04"
RULES_FROZEN_VERSION = "15b56cd"
# Výnimka 2026-12-04 (rozhodnutie používateľa): web/autotips.py po prvom tipe na zápas od kancelárie
# už z jej neskorších čítaní nič nezapisuje. RULES_LOGIC sa nezvýšil, aby vzorka pokračovala.
# Upresnenie 2026-12-04 (rozhodnutie používateľa): zámok platí po trhoch. Trh, ktorý pri zápase pribudne
# až po prvom tipe, dostane tipy z prvého čítania, v ktorom sa objaví. RULES_LOGIC sa opäť nezvýšil.
# Upresnenie 2026-12-05 (rozhodnutie používateľa): strana trhu (total, domáci, hostia) bez tipu sa posúdi znova, ak je
# línia nová alebo jej kurz stúpol. Strana s tipom ostáva zamknutá. RULES_LOGIC sa nezvýšil.
RULES_FREEZE_TARGET = 200
VALUE_MAX_ODDS = 5.0             # value tipy s vyšším kurzom sa nezapisujú (príliš veľký rozptyl na vyhodnotenie)
