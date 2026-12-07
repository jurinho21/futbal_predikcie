# Pravidlá počítania kariet

Stav k 4. 12. 2026.

| Kancelária | Druhá žltá karta hráča | Realizačný tím | Lavička / po zápase | Zdroj informácie |
|---|---|---|---|---|
| Tipsport | **ráta sa ako ďalšia žltá** | neráta | neoverené | druhá žltá: potvrdil používateľ 4. 12. 2026 („na 100 %“), v dokumentoch Tipsportu neoverené; realizačný tím: názov trhu na stránke zápasu |
| Fortuna | neráta | neráta | neráta | názov trhu na ifortuna.sk a skill vyhodnotenie-tipov |
| Niké | bodovanie: žltá 1, priama červená 2, žltá + druhá žltá 3 | neráta | neráta | Herný plán Niké, čl. 14; kartové kurzy Niké do modelu neberieme |

## Dôsledok
Pri zápase s druhou žltou môže mať tá istá hranica na Tipsporte iný výsledok ako na Fortune.

## Zdroj štatistík (football-data.co.uk)
Overené na jednom zápase: Casa Pia – Sp Braga 30. 11. 2026. Dvaja hráči dostali druhú žltú (Kaly 61', Travassos 69'). V dátach je žltých 3 a 2, červených 1 a 1: druhá žltá je teda započítaná medzi žlté (zhodne s Tipsportom, inak ako Fortuna, pri ktorej by vyšlo 2 a 1). Červená pre člena realizačného tímu Casa Pie (51') ani zrušená žltá (Moutinho) započítané nie sú.
Karty overené podľa Flashscore, A Bola a Maisfutebol (červenú realizačného tímu uvádza Maisfutebol).

## Otvorené
- Anglicko: podľa https://www.football-data.co.uk/notes.txt sa pri druhej žltej prvá žltá hráča neráta (neoverené na zápase).
- Ligy s vlastným zdrojom (Chance liga, Niké liga, Eredivisie, Ligue 1): neoverené.

## Overovanie vo vyhodnotení (od 4. 12. 2026, len žlté karty)
Tip na ŽK zo zápasu s červenou kartou (v Eredivisie každý, zdroj červené neuvádza) dostane po vyhodnotení stav „treba overiť“. Výsledok sa určí podľa priebehu zápasu a pravidla kancelárie príkazom `python -m tools.over_zk`. Potvrdený výsledok ďalšie vyhodnotenie neprepíše; záznam je v `data/overenie_zk.csv`.
