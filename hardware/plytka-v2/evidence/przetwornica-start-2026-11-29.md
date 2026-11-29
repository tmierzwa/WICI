# Start L0 z płytki testowej przetwornicy 3,3 V, 2026-11-29

Pytanie z [README v2, „Blokuje zamówienie prototypów”](../README.md#blokuje-zamówienie-prototypów) i [proby.md, „Przed płytką v2”](../proby.md#przed-płytką-v2), wiersz 2: czy LTC3115-1 w Burst Mode od startu utrzyma 3,3 V przy starcie ESP32-S3, ekranu i radia przy 4,0 V na wejściu. Pomiar: właściciel, prowadzenie krok po kroku: sesja Claude Code.

## Układ

- Płytka testowa nr 1 (ta sama co w [pomiarze sprawności](przetwornica-sprawnosc-2026-11-29.md)), Burst Mode (JP5 2–3), RUN 1–2, bez obciążeń.
- L0 (DevKitC N8R8 na płytce v1.1, z ekranem, FRAM, nadzorcą U3 i Wio), bez USB. Program na L0: wersja nieodczytana (`INFO` nie wysłane); przy starcie z USB ekran się włącza, brzęczyk cicho.
- Zasilanie L0: nasadka JP1 zdjęta, dwa przewody Dupont z obu pinów JP1 (strona DevKitC i strona szyny +3V3 płytki) do zacisku VOUT+ płytki testowej; masa z J11.1 do VOUT−. Przewody około 10 cm. Opór: VOUT+ – pin 3V3 DevKitC 0,28 Ω, VOUT− – J12.2 0,26 Ω (z przewodami miernika 0,2 Ω).
- Zasilacz FNIRSI DPS-150: ograniczenie 1,000 A; przez cały czas startów w CV.
- Oscyloskop FNIRSI 2D15P, kanał 1, sonda 10X, DC, filtr 20 MHz, 0,5 V/działkę, 1 ms/działkę, pamięć 1M, wyzwalanie Single, zbocze opadające, poziom 3,10 V; ładowarka oscyloskopu podłączona (słaba bateria). Punkt pomiaru: końcówka sondy przy VOUT+ (położenie haczyka nie zapisane), masa przy VOUT−.

## Kalibracja oscyloskopu

Przy pracującym L0 w Burst Mode i 4,0 V: oscyloskop Vavg 3,22 V, Vmax 3,27 V, Vmin 3,18 V; multimetr 2D15P w tych samych punktach 3,336 V. Oscyloskop zaniża o około 0,12 V (3,5%), więc poziom wyzwalania 3,10 V odpowiada około 3,21 V rzeczywistym.

## Wynik

| Wejście | Tryb | Starty | Wyzwolenie poniżej około 3,21 V | L0 |
|---|---|---|---|---|
| 4,00 V | Burst | 6 (1 + seria 5) | żadne | ekran OK |
| 7,30 V | Burst | 3 | żadne | ekran OK |
| 12,80 V | Burst | 3 | żadne | ekran OK |

Przed każdym startem: zasilacz wyłączony na 10 s, oscyloskop uzbrojony („Await Trigger”), włączenie wyjścia zasilacza.

## Obciążenie jak przy nadawaniu

L0 po starcie, 4,00 V, dołożone 60 mA z płytki testowej („30 mA” + „+30”, 55,0 Ω), odpowiednik nadawania radia przy 13 dBm (około 60 mA, [pomiar na L0](../../xiao-wici/evidence/prad-wio-2026-11-17.md)). Oscyloskop w trybie Auto, wartości rzeczywiste = oscyloskop + 0,12 V.

| Tryb | Vavg (oscyloskop) | Vmin (oscyloskop) | Vavg rzeczywiste | Vmin rzeczywiste | Prąd wejścia (DPS-150) |
|---|---|---|---|---|---|
| Burst | 3,23 V | 3,17 V | około 3,35 V | około 3,29 V | 119,6 mA |
| PWM | 3,18 V | 3,13 V | około 3,30 V | około 3,25 V | 103,5 mA |

Burst Mode utrzymał napięcie przy pracy L0 i dodatkowych 60 mA; PWM spełnia kryterium ≥3,2 V z [T6 „Tor zasilania”](../../../docs/spec/odbior.md#próby) i przy tym obciążeniu bierze z wejścia o 16 mA mniej. Skoku obciążenia (nasadka zakładana w trakcie pracy z wyzwalaniem) nie mierzono.

## Wniosek

Przy 4,0 V w Burst Mode od startu napięcie 3,3 V nie spadło poniżej około 3,21 V w żadnym z 12 startów; kryterium 3,0 V i próg nadzorcy FRAM (U3, 2,66–2,74 V) mają zapas. Według [README v2](../README.md#blokuje-zamówienie-prototypów): bez zmiany płytki i bez zmiany programu (PWM od startu niepotrzebny). Pojemność szyny L0 z płytką testową odpowiada v2; różnicę robią przewody około 10 cm.

Ograniczenia: najniższej wartości nie zmierzono (tylko „nie poniżej około 3,21 V”); punkt pomiaru przy wyjściu przetwornicy, nie przy samym procesorze (spadek na przewodzie nieuwzględniony); wersja programu na L0 nieznana.
