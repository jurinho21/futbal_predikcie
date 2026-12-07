# Tipovací model: štatistické trhy

Fauly, strely na bránu, rohy a žlté karty v 12 ligách. Kurzy Tipsport a Fortuna (Niké len ručne).
Príkazy sa spúšťajú v koreni projektu.

## Týždenný postup

| Kedy | Čo | Ako |
|---|---|---|
| po a ut 20:00 | stiahnutie odohraných zápasov (samo) | úloha Windows „Futbal - stiahnutie dat“ → `stiahni_data.bat`, záznam `_zalohy/stiahni_data.log` |
| pred kurzami | **najprv doplniť chýbajúcich rozhodcov** z flashscore.com | `data/rozhodcovia.json`, celé meno ako v `data/<liga>_*/matches.csv` |
| potom | kurzy | požiadať Claude (kurzy Tipsport / Fortuna); zápis cez `python tools/kurzy_import.py vstup.txt --write` |
| po kurzoch | stránka a zápis tipov | `zostav_stranku.bat` (`python -m web.build`) |
| v deň zápasu | záverečné kurzy (čím bližšie k výkopu) | znova kurzy a `zostav_stranku.bat` |
| po zápasoch | vyhodnotenie | `vyhodnot.bat` (`python -m tools.vyhodnot`) |
| po vyhodnotení | žlté karty zo zápasov s červenou | `python -m tools.over_zk` (pravidlá v `PRAVIDLA_KARIET.md`) |

`aktualizuj.bat` stiahne dáta, vyhodnotí, zapíše tipy a otvorí stránku naraz.

Pozor: `python -m web.build` zapisuje do `tips.csv` (vyhodnotenie, nové tipy, záverečné kurzy).
Upozornenie o nenájdenom rozhodcovi pri zostavení oprav skôr, než sa spoľahneš na tipy na fauly a karty.

Mobilná stránka (https://claude.ai/artifact/RDaZRnozTud2raY9xZEy7P): naplánovaná úloha v aplikácii Claude
(8:47 a 16:47) zostaví stránku (`python -m web.build`, bez sťahovania), spustí `python -m tools.mobil` a ak sa zmenila, celú ju prečíta a nahrá.
Na mobile je malá stránka bez skriptov (čakajúce tipy a fair kurzy hlavných trhov), úplná ostáva v `public/index.html`.

## Prehľad spätného testu

`python -m tools.prehlad_testu` (asi 16 minút) pripraví podklady do `_build/prehlad_testu/`.
Naplánovaná úloha v aplikácii Claude (streda 9:00) ich nahrá do prehľadu „Spätný test líg“
(https://claude.ai/artifact/KvSKqSWepAJVf8weB9m8qM). Tipy v ňom sú len tie, ktoré sú už vyhodnotené.

## Doplnkové trhy

Strely spolu a ofsajdy (`model/extra.py`, od 7. 12. 2026): tipy idú vždy len medzi sledované, v Streamlit appke nie sú.
Ofsajdy: v ligách z football-data.co.uk ich dopĺňa ESPN
(`scrapers/footballdata/offsides_espn.py`).
V `kurzy_import.py` majú bloky kód `r` (strely) a `o` (ofsajdy). Kurzy na ne čítajú `tools/fortuna_api.js`
a `tools/tipsport_zapasy.js` (pri Tipsporte spustiť túto kópiu, nie tú zo skillu).

## Nórsko a Turecko (od 7. 12. 2026)

- **Eliteserien** je celá z ESPN: `python -m scrapers.espn.season`. Hrá na kalendárny rok, priečinok
  `eliteserien_2627` je sezóna 2026. Sezónu 2027 bude treba doriešiť pred jej začiatkom (marec 2027).
- **Süper Lig**: štatistiky z football-data.co.uk (T1), ofsajdy, rozhodcovia a rozpis z ESPN.
- ESPN pri novších zápasoch rozhodcov často neuvádza, dopĺňajú sa z flashscore.com.
- ESPN za rok 2025 (a Nórsko do mája 2026) ofsajdy nemá a píše nuly; tie sa nechávajú prázdne.
- Tipsport: čísla súťaží Nórsko 131, Turecko 142 (nie sú v zozname skillu).
  Fortuna: `.../futbal/norsko-5` a `.../futbal/turecko-3`.

## Pravidlá počas zmrazenia

Kým nie je vyhodnotených 200 odporúčaných tipov, nemeniť hranice, `BET_POLICY` ani výber tipov (`config.py`).
Výnimky zapisovať do `data/vynimky_zmrazenia.json`. Zmena v `model/core.py` alebo `model/eb.py` mení verziu modelu.

## Po zmene kódu

    python -m pytest
    python -m tools.health --current

Potom commit a push. Zálohy kódu netreba, slúži na to git.

## Kde čo je

- `model/` výpočet, `web/` stránka a automatický zápis tipov, `scrapers/` dáta líg, `tools/` pomocné príkazy
- `app.py`, `ui/`, `nikeliga_app.py` Streamlit aplikácia (`streamlit run app.py`)
- `_build/` dočasné zostavenia (negituje sa)
- `_zalohy/kurzy_historia/` predošlé súbory kurzov, `_zalohy/archiv/` staré zálohy
