# Płytka testowa przetwornicy 3,3 V: sprawność, 2026-11-29 (szkic w toku)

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

Burst Mode utrzymał 3,356 V przy 61 mA i 4,0 V w stanie ustalonym.
