# Płytka testowa przetwornicy 3,3 V: sprawność, 2026-11-29

Płytka testowa nr 1 (oznaczona markerem), [README przetwornicy](../../przetwornica-3v3/README.md#pomiar). Pomiar: właściciel, prowadzenie krok po kroku: sesja Claude Code.

## Przyrządy

- zasilacz FNIRSI DPS-150 (wejście 19,41 V z ładowarki PD); prąd wejścia z jego wyświetlacza (rozdzielczość 1 mA);
- Nordic PPK2 (Power Profiler 4.4.1), Source meter, 100 kS/s; prąd wejścia przy małych prądach;
- FNIRSI 2D15P jako multimetr: VIN na śrubkach zacisku wejścia, VOUT na śrubkach zacisku wyjścia.

Prąd wyjścia liczony z VOUT i rezystancji obciążeń zmierzonej przed włączeniem (przewody miernika 0,2 Ω odjęte): R8 („150”) 21,9 Ω, R7 („+30”) 110,0 Ω, R6 („30 mA”) 110,0 Ω; „30 mA” + „+30” równolegle 55,0 Ω.

## PPK2 zaniża prąd w Burst Mode

Burst Mode, 30 mA, 4,0 V: PPK2 pokazał średnio 14,11 mA (max 61,81 mA), czyli sprawność 184%, fizycznie niemożliwą. Obciążenie było podłączone (3,38 V na rezystorze). Przy tym samym obciążeniu w PWM PPK2 pokazał 34,16 mA, a DPS-150 34 mA; w Burst Mode DPS-150 pokazał 30–32 mA. Wniosek: PPK2 w trybie Source meter nie mierzy poprawnie impulsowego prądu Burst Mode tej przetwornicy; punkty pod obciążeniem mierzone zasilaczem DPS-150. Niepewność odczytu ±1 mA (wahanie wyświetlacza), dokładność zasilacza według producenta ±5 mA; zgodność z PPK2 w PWM 0,2 mA.

## Bez obciążenia, 4,00 V (PPK2)

| Stan | Prąd wejścia | VOUT |
|---|---|---|
| wyłączona (RUN 2–3) | 2,38 µA | 0 V |
| Burst Mode | 42,96 µA | 3,340–3,384 V (miernik) |
| PWM | 9,02 mA | 3,292 V |

Nastawa PPK2 4090 mV dawała 4,00 V na zacisku (przy 4000 mV: 3,91 V).

## Sprawność

| VIN nominalne | Tryb | Obciążenie | VIN | IIN | VOUT | IOUT | Sprawność |
|---|---|---|---|---|---|---|---|
| 4,0 V | Burst | 30 mA | 3,985 V | 31–33 mA | 3,384 V | 30,8 mA | 81,6% (79,1–84,3%) |
| 4,0 V | Burst | 60 mA | 4,002 V | 64 mA | 3,356 V | 61,0 mA | 80,0% |
| 4,0 V | PWM | 30 mA | 3,989 V | 34,16 mA (PPK2) | 3,293 V | 29,9 mA | 72,3% |
| 4,0 V | PWM | 60 mA | 3,997 V | 58 mA | 3,293 V | 59,9 mA | 85,1% |
| 4,0 V | PWM | 150 mA | 3,998 V | 135 mA | 3,293 V | 150,4 mA | 91,8% |
| 6,0 V | PWM | 150 mA | 5,999 V | 93 mA | 3,294 V | 150,4 mA | 88,8% |
| 6,0 V | PWM | 60 mA | 5,999 V | 42 mA | 3,293 V | 59,9 mA | 78,2% |
| 6,0 V | Burst | 60 mA | 5,998 V | 42 mA | 3,369 V | 61,3 mA | 81,9% |
| 6,0 V | Burst | 30 mA | 5,998 V | 22 mA | 3,395 V | 30,9 mA | 79,4% (75,9–83,2%) |
| 7,3 V | Burst | 30 mA | 7,297 V | 18 mA | 3,398 V | 30,9 mA | 80,0% (75,7–84,6%) |
| 7,3 V | Burst | 60 mA | 7,303 V | 35 mA | 3,375 V | 61,4 mA | 81,0% (78,8–83,4%) |
| 7,3 V | PWM | 60 mA | 7,300 V | 37 mA | 3,293 V | 59,9 mA | 73,0% (71,1–75,0%) |
| 7,3 V | PWM | 150 mA | 7,305 V | 78 mA | 3,293 V | 150,4 mA | 86,9% |
| 12,8 V | PWM | 150 mA | 12,804 V | 49 mA | 3,294 V | 150,4 mA | 79,0% (77,4–80,6%) |
| 12,8 V | PWM | 60 mA | 12,804 V | 26 mA | 3,293 V | 59,9 mA | 59,2% (57,0–61,6%) |
| 12,8 V | Burst | 60 mA | 12,805 V | 20 mA | 3,389 V | 61,6 mA | 81,5% (77,7–85,8%) |
| 12,8 V | Burst | 30 mA | 12,798 V | 10 mA | 3,407 V | 31,0 mA | 82,4% (74,9–91,6%) |

W nawiasach zakres z niepewności odczytu prądu ±1 mA. Odczyt prądu z zasilacza 0,049 A przy 12,8 V i 150 mA zapisany przez właściciela jako „0,49”; przyjęto 49 mA (przy 0,49 A sprawność wyszłaby 8%).

## Wnioski

- **Burst Mode w zakresie ogniw (4,0–7,3 V, 30–60 mA): 79–82%** (środki odczytów 79,4–81,9%). `EFFICIENCY_PERCENT` w `firmware/src/cells.h` przyjmuje 78%, czyli mniej; propozycja: 80%, decyzja przy wpisie stałych (Z11 w [projekcie zasilania](../../r02/zasilanie.md)). Szacunek z krzywych dla 5 V (74–83%) się potwierdza, dolna granica 74% nie.
- **Burst Mode utrzymał 3,356 V przy 61 mA i 4,0 V w stanie ustalonym**, powyżej typowej granicy z karty (poniżej 50 mA). Start ESP32-S3 z panelem i radiem (krótkie szczyty) to osobna próba z L0.
- **PWM bez obciążenia przy 4,0 V: 9,02 mA** (README v2 szacował około 12 mA). Przy 30–60 mA PWM jest mniej sprawny niż Burst Mode, z wyjątkiem 60 mA przy 4,0 V (85,1% wobec 80,0%); przy 150 mA 79–92%.
- Prąd wyłączenia 2,38 µA i bez obciążenia 42,96 µA zmierzone tylko przy 4,0 V. Przy 6,0 i 12,8 V (README przetwornicy, punkty 1 i 2) wymagają amperomierza µA w szereg z zasilaczem: PPK2 daje najwyżej 5 V, a DPS-150 nie mierzy µA. Do zrobienia z drugim multimetrem.
