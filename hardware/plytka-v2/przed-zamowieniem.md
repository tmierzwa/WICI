# Płytka v2: praca przy biurku przed zamówieniem prototypów

Plan na 2026-11-29 dla właściciela: co trzeba zrobić osobiście (pomiary, przymiarka, zakupy, decyzje), zanim zamówienie dwóch prototypów v2 w JLC zostanie zatwierdzone i opłacone. Warunki są w [README, „Blokuje zamówienie prototypów”](README.md#blokuje-zamówienie-prototypów). Ten plan mówi, w jakiej kolejności je wykonać, czym i co zapisać. Wymagań nie przepisuje.

**Razem: 8 sesji przy biurku, około 17–19 h pracy.** Najdłużej blokuje dostawa próbek obudowy (sesje 5 i 6). Jeśli przymiarka wymusi zmianę rozmieszczenia, dochodzi jeszcze nowy przebieg routera i sprawdzenia w repozytorium. Sesje 2–4 (przetwornica i DevKitC) można robić od razu, jeśli płytki testowe przetwornicy są już dostarczone.

Znak **⚠ ZMIANA PŁYTKI** oznacza krok, którego wynik może wymusić zmianę v2 przed zamówieniem. Wtedy zamówienie czeka na poprawkę, nowy przebieg `build.sh` i ponowny podgląd JLC (sesja 8).

## Kolejność

| Sesja | Co | Czas | Wymaga | Blokuje |
|---|---|---|---|---|
| 1 | decyzje, zamówienia, zdjęcia (krok 0) | 1 h | — | wszystkie |
| 2 | płytka testowa przetwornicy: pierwsze włączenie i sprawność | 3–3,5 h | drugi multimetr, ładowarka PD ≥20 V | `EFFICIENCY_PERCENT`, Z11 |
| 3 | start L0 z płytki testowej przy 4 V, obciążenie jak przy nadawaniu | 2,5 h | sesja 2 (punkty 2.1–2.3) | ⚠ PWM i pojemność 3V3 |
| 4 | pobór DevKitC przez 3V3 bez USB (PPK2) | 1,5 h | wolna DevKitC, przewód USB bez VBUS | `AWAKE_UA`, `SLEEP_UA`, R24 |
| 5 | makieta płytki 1:1 i obróbka skrzynki | 3–4 h | próbki obudowy, szablon frontu | sesja 6 |
| 6 | przymiarka i próba przycisków w rękawicach | 3 h | sesja 5 | ⚠ rozmieszczenie |
| 7 | przegląd zmiany części (U6, U1, R62) i poprawek po przymiarce | 1–1,5 h | zmiana z drugiej sesji, wyniki 3 i 6 | sesja 8 |
| 8 | dzień zamówienia w JLC | 1–1,5 h | sesja 7 | — |

Sesje 2–4 i 5–6 są od siebie niezależne. Sesja 7 czeka na zmianę części z drugiej sesji (U6, U1, R62, nowe ścieżki) i na wyniki z sesji 3 i 6, bo każda poprawka płytki idzie w tym samym przebiegu routera.

## Dowody

- Każda sesja kończy się raportem `hardware/plytka-v2/evidence/<próba>-RRRR-MM-DD.md` według [zasad planu prób](proby.md#zasady): osoba, data, przyrządy z numerami, numer płytki (która z dwóch płytek testowych, który zestaw L0), wersja programu z `INFO`, przebieg, wynik, odchylenia. Obok zrzuty oscyloskopu, eksport PPK2 (jeśli ma rozsądny rozmiar), zdjęcia.
- [README przetwornicy](../przetwornica-3v3/README.md#pomiar) kieruje wyniki do `hardware/r02/checks/`. Ten plan przyjmuje jedno miejsce, `hardware/plytka-v2/evidence/`, a wpis w Z11 [projektu zasilania](../r02/zasilanie.md) odsyła do raportu. Odnośnik w README przetwornicy poprawia sesja, która wpisuje wyniki.
- Wyniki wpisuje do repozytorium sesja w repozytorium (stałe w `firmware/src/cells.h`, Z11, `MEASUREMENTS` w [założeniach obudowy](../obudowa/zalozenia.py), [proby.md](proby.md#przed-płytką-v2)). Właściciel tylko mierzy i zapisuje odczyty.
- Każdy odczyt zapisuje się od razu, z jednostką i miejscem pomiaru (TP1, TP3, JP3.1), także wynik poza kryterium. Brakującej wartości się nie szacuje.

## Przyrządy

Stan z [uruchomienia, „Przyrządy i ich granice”](uruchomienie.md#przyrządy-i-ich-granice) i z przekazania sesji pomiaru startu 3,3 V (2026-11-29):

| Przyrząd | Do czego tu | Granica |
|---|---|---|
| FNIRSI DPS-150 | źródło 4,0–12,8 V dla płytki testowej | odczyt prądu ±5 mA, bezużyteczny poniżej około 10 mA; wyjście zawsze niższe od napięcia ładowarki, więc 12,8 V wymaga ładowarki PD 15–20 V |
| Nordic PPK2 | źródło 4,0 V z pomiarem prądu (sesja 2), źródło 3,3 V dla DevKitC (sesja 4), profil prądu startu (sesja 3) | 0,8–5,0 V, do 1 A (dwa przewody USB); masa PPK2 to masa laptopa; bocznik dokłada spadek, więc przebieg napięcia z tego przebiegu się nie liczy |
| FNIRSI 2D15P, oscyloskop | spadki +3V3 przy starcie | dwa kanały ze wspólną masą, 100 MHz przy jednym, 50 MHz przy dwóch; pamięć ustawić na 1M; pomiar bez ładowarki (masa pływająca) |
| FNIRSI 2D15P, multimetr | napięcia, rezystancje, prąd mA tylko przy odłączonych sondach | jeden miernik; jako amperomierz tylko z pustymi wejściami oscyloskopu ([pomiar prądu Wio](../xiao-wici/evidence/prad-wio-2026-11-17.md)) |

**Brakuje:**
- **drugiego multimetru z zakresem mA i µA.** Sprawność przy 6,0, 7,3 i 12,8 V wymaga naraz amperomierza na wejściu (PPK2 mierzy prąd tylko na przewodzie do 5 V, a DPS-150 ma ±5 mA) i woltomierza na TP1 i TP3. Bez niego sesja 2 daje tylko punkty 4,0 V. [Plan prób](proby.md#przyrządy) i tak wymaga dwóch multimetrów, w tym jednego z µA (stan wyłączony przy 6–7,3 V);
- **ładowarki USB-PD 20 V** do DPS-150, jeśli obecna daje mniej (punkty 12,8 V); do 24 i 28,8 V w [uruchomieniu](uruchomienie.md) potrzebne jest zasilanie wejścia 32 V, ale to nie blokuje zamówienia;
- **suwmiarki**, jeśli jej nie ma (sesje 5 i 6).

## Sesja 1: decyzje, zamówienia i zdjęcia (około 1 h)

1.1. **Zakupy:** złożyć zamówienia z [listy zakupów](#lista-zakupów). Najpierw próbki obudowy, bo dostawa jest najdłuższa (Hammond 1599KBAT: DigiKey miał 2026-10-08 2 sztuki na stanie, reszta w fabryce około 4 tygodni, [obudowa R02](../r02/obudowa.md)).
- Zapis: data zamówień, dostawca, termin dostawy, w raporcie sesji 5.
- Decyzja zależna: termin sesji 5 i 6, a więc termin zamówienia płytki.

1.2. **Decyzje właściciela** (wpisać w raporcie sesji 1, `evidence/decyzje-przed-zamowieniem-RRRR-MM-DD.md`):
- **makieta płytki do przymiarki:** wydruk 1:1 naklejony na płytę 1,5–2 mm (zalecane, sesja 5) albo osobne zamówienie gołych PCB obecnej wersji (kilka dni i koszt, a obrys i otwory są te same; po zmianie części ścieżki i tak się zmienią);
- **która DevKitC do sesji 4:** zapasowa albo wyjęta z L0 (L0 jest potrzebny w sesji 3); jeśli R24 ma być odlutowany na próbę, tylko na zapasowej;
- **moduły do prototypów v2:** dwie DevKitC N8R8 v1.1 i dwa Wio SX1262 z L0 czy nowe (jeśli nowe, dopisać do zakupów);
- **drugi multimetr i ładowarka PD** (sekcja [Przyrządy](#przyrządy));
- **oznaczenie zamówienia:** tag pliku zamówienia, np. `hw-plytka-v2-r1`, jak `hw-przetwornica-3v3-r1` dla płytki testowej.

1.3. **Krok 0 z przekazania pomiaru startu** (wysłany 2026-11-11, bez odpowiedzi): zdjęcia i odpowiedzi, zanim cokolwiek się podłączy.
- zdjęcie L0 od góry: JP1, JP2, JP3, J11, J12, czytelne napisy (czy JP1 jest założona i czy listwa JP3 jest wlutowana);
- zdjęcie płytki testowej przetwornicy z napisem „WICI 3V3” na dole: J1, J2, zworki JP1–JP5, numer płytki;
- zdjęcie ekranu DPS-150 i tabliczki ładowarki (napięcia PD);
- program na L0: wiersz `INFO` (obraz `l0`, wersja) przez USB, z L0 zasilanym tylko z USB, i czy przy starcie włącza panel i radio;
- czy są dwa krótkie (do około 10 cm) przewody Dupont żeńskie z gołym końcem do zacisku J2 płytki testowej.
- Dowód: zdjęcia w `evidence/`, odpowiedzi w raporcie sesji 2.

## Sesja 2: płytka testowa przetwornicy, pierwsze włączenie i sprawność (3–3,5 h)

Procedura: [README przetwornicy, „Pomiar”](../przetwornica-3v3/README.md#pomiar). Zakres: [proby.md, „Przed płytką v2”](proby.md#przed-płytką-v2), wiersz 1. Dowód: `evidence/przetwornica-sprawnosc-RRRR-MM-DD.md`.

2.1. **Przed zasilaniem.**
- Biegunowość J1 i J2 na zdjęciu z 1.3: J1 (VIN) GND u góry, + na dole; J2 (VOUT) + u góry, GND na dole, przy napisie „WICI 3V3” na dole. Płytka nie ma ochrony przed odwrotną polaryzacją: zamiana przewodów niszczy U1.
- 2D15P (omomierz): R6, R7 (110 Ω) i R8 (22 Ω) na pinach JP1–JP3 i rezystancja przewodów miernika. Zapisać; z nich liczy się prąd wyjścia, jeśli nie ma amperomierza w miejscu zworki.
- Zaliczone: zgodność z README, rezystory w tolerancji 1%.

2.2. **Pierwsze włączenie samej płytki** (bez L0).
- Przyrządy: DPS-150, 2D15P jako woltomierz.
- Ustawienia: 4,0 V, limit 0,2 A przy wyłączonym wyjściu; JP4 1–2, JP5 2–3 (Burst Mode), zworki obciążeń zdjęte.
- Zapis: VOUT na TP3, czy zasilacz jest w CV.
- Zaliczone: VOUT około 3,31 V, zasilacz w CV. Inaczej STOP i zgłoszenie.

2.3. **Prąd wyłączenia i bez obciążenia.**
- Przyrządy: PPK2 jako źródło 4,0 V (punkt 4,0 V); przy 6,0 i 12,8 V drugi multimetr na zakresie µA w szereg z DPS-150.
- Ustawienia: JP4 2–3 (wyłączenie), potem JP4 1–2 i JP5 2–3 bez obciążeń.
- Zapis: prąd wejścia przy każdym napięciu.
- Zaliczone: wyłączenie ≤10 µA (karta: typowo 3 µA); bez obciążenia zapisane (obejmuje 2,3 µA dzielnika FB i R9).

2.4. **Sprawność**, siatka 4,0 / 6,0 / 7,3 / 12,8 V × cztery punkty obciążenia z README przetwornicy (Burst 30 i 60 mA, PWM 60 i 150 mA), razem 16 punktów, każdy odczyt po minucie.
- Przyrządy i podłączenie:
  - 4,0 V: PPK2 jako źródło (Source meter) 4,0 V daje VIN i IIN; 2D15P kolejno na TP1 (VIN) i TP3 (VOUT);
  - 6,0, 7,3 i 12,8 V: DPS-150, limit 0,5 A; drugi multimetr w szereg na wejściu (mA), 2D15P na TP1 i TP3. Przy jednym multimetrze tych punktów nie da się zrobić: zapisać to w raporcie.
- Zworki: JP5 2–3 z JP1, potem z JP1 + JP2; JP5 1–2 z JP1 + JP2, potem z JP3. Prądu 150 mA nie mierzy się w Burst Mode.
- Zapis: tabela VIN (TP1), IIN, VOUT (TP3), IOUT, tryb, η = VOUT·IOUT / (VIN·IIN).
- Zaliczone: bez progu. Wynik to liczba.
- Decyzja zależna: `EFFICIENCY_PERCENT` (dziś 78%) w `firmware/src/cells.h` i Z11. Przy 74% model energii daje około 47 h, czyli mniej niż W23 (48 h) ([README przetwornicy](../przetwornica-3v3/README.md)). Niska sprawność nie zmienia płytki przed zamówieniem prototypów. Zmienia budżet energii, a o 48 h rozstrzyga próba 10 na v2.

## Sesja 3: start L0 z płytki testowej przy 4 V (2,5 h)

Pytanie: czy LTC3115-1 w Burst Mode od startu utrzyma +3V3 przy starcie ESP32-S3, panelu i radia przy 4,0 V na wejściu ([README, „Blokuje”](README.md#blokuje-zamówienie-prototypów), [proby.md](proby.md#przed-płytką-v2), wiersz 2). Na v2 R63 trzyma PWM_SYNC (GPIO45) nisko do startu programu, więc start zawsze idzie w Burst Mode. Program L0 nie steruje PWM płytki testowej, więc tryb ustawia JP5; to najgorszy przypadek. Pojemność szyny L0 z płytką testową odpowiada v2 (przekazanie pomiaru startu), więc wynik przenosi się na v2, jeśli przewody mają do około 10 cm. Dowód: `evidence/przetwornica-start-RRRR-MM-DD.md`.

3.1. **Podłączenie.**
- L0 bez USB. Nigdy USB do DevKitC przy zasilaniu z płytki testowej: DevKitC dopuszcza jedno źródło.
- VOUT (J2 +) do +3V3 L0: JP3.1 albo JP1, według zdjęcia z 1.3. GND J2 do masy L0: J11.1 albo J12.2. JP1 na L0 zostaje założona. Przewody krótkie, do około 10 cm.
- DPS-150: 4,0 V, **limit 1,0 A** (przy 0,5 A limit wejścia około 2 W sam mógłby wywołać spadek). JP4 1–2, JP5 2–3, zworki obciążeń zdjęte.
- Start wywołuje włączenie wyjścia zasilacza.

3.2. **Oscyloskop** (2D15P bez ładowarki, sondy 10X):
- CH1 na +3V3 L0 przy JP1 albo DevKitC, DC, 0,5 V/działkę, przesunięcie tak, żeby 3,3 V było w środku ekranu;
- CH2 na VIN (TP1), żeby odróżnić spadek ze źródła od spadku przetwornicy;
- wyzwalanie Single, zbocze opadające CH1 na 3,1 V, potem 3,0 i 2,9 V; 1 ms/działkę, pamięć 1M (przy 10K próbkowanie spada do około 1 MSa/s i krótkie spadki Burst Mode mogą zniknąć);
- drugie okno 200 ms/działkę na cały start panelu i radia;
- przebieg ze znacznikiem startu programu: CH2 przełożony na EXTCOMIN (GPIO17, J5.10 na L0; licznik EXTCOMIN rusza dopiero w programie). Spadek przed pierwszym zboczem EXTCOMIN jest w czasie ładowania programu, po nim w kodzie stacji.

3.3. **Seria startów:** 4,0 V, 7,3 V i 12,8 V w Burst Mode (JP5 2–3), potem 4,0 V w PWM (JP5 1–2) dla porównania. Każdy punkt co najmniej 5 razy, bo starty się różnią. Na zasilaczu sprawdzić, że w czasie startu jest w CV, a nie w CC.
- Zapis: dla każdego startu najniższe +3V3 (najwyższy poziom wyzwalania, który nie wyzwolił, i odczyt kursorem ze zrzutu), czas spadku od narastania +3V3, czy przed czy po EXTCOMIN, VIN w chwili spadku, tryb CV/CC, czy L0 wystartował (ekran, dioda).
- Zaliczone: +3V3 ≥ około 3,0 V we wszystkich startach przy 4,0 V w Burst Mode. Bezwzględna granica: powyżej progu nadzorcy FRAM U3, 2,66–2,74 V.

3.4. **Profil prądu startu** (PPK2 jako amperomierz w przewodzie VOUT → +3V3 L0, masa wspólna): 4,0 V, Burst Mode, 3 starty. Napięć z tego przebiegu się nie ocenia (spadek na boczniku).
- Zapis: eksport PPK2, czas i wartość prądu powyżej 50 mA (Burst Mode obsługuje typowo poniżej 50 mA i sam nie przechodzi w PWM).

3.5. **Obciążenie jak przy nadawaniu** (radio około 60 mA przy 13 dBm, zmierzone na L0 2026-11-17):
- sama płytka testowa, 4,0 V: JP1 + JP2 (60 mA) w Burst Mode i w PWM; skok obciążenia: JP2 zakładany przy pracującym JP1, wyzwalanie zboczem opadającym na 3,2 V;
- L0 z płytki testowej, 4,0 V, po starcie dołożone JP1 + JP2 (praca L0 plus 60 mA, czyli nadawanie na v2) w Burst Mode i w PWM.
- Zapis: średnie VOUT, najniższe VOUT przy skoku, tętnienia (zrzuty).
- Zaliczone: w PWM +3V3 ≥3,2 V ([T6 „Tor zasilania”](../../docs/spec/odbior.md#próby)). W Burst Mode bez progu (dlatego program włącza PWM na czas nadawania); wynik zapisany.

**⚠ ZMIANA PŁYTKI.** Wynik 3.3 i 3.4 rozstrzyga, według [README](README.md#blokuje-zamówienie-prototypów):
- +3V3 ≥3,0 V w Burst Mode przy 4,0 V: bez zmian;
- spadek poniżej 3,0 V tylko po EXTCOMIN (w kodzie stacji): bez zmiany płytki, program włącza PWM (GPIO45) zaraz po starcie, przed panelem i radiem (`CONVERTER`);
- spadek przed EXTCOMIN (w czasie ładowania programu) albo ciągłe osuwanie przez dłuższy czas, bo start bierze ponad 50 mA: **zmiana płytki przed zamówieniem.** Kolejno: większa pojemność na 3V3 albo rozdzielenie PWM_SYNC i GPIO45 (0 Ω od PWM/SYNC do VCC przetwornicy). Ten drugi wariant daje stały PWM, około 12 mA bez obciążenia, czyli około 60 mW przy 6 V, i spycha pracę na ogniwach wyraźnie poniżej 48 h. GPIO45 wysoki przy resecie odpada (flash 1,8 V). Wybór wariantu robi sesja w repozytorium na podstawie przebiegów, a właściciel zatwierdza w sesji 7.

## Sesja 4: pobór DevKitC przez 3V3 bez USB (1,5 h)

Zakres: [proby.md](proby.md#przed-płytką-v2), wiersz 3, i [elektronika, punkt 1](../../docs/spec/elektronika.md#zasilanie-stacji). Dowód: `evidence/devkitc-pobor-RRRR-MM-DD.md`.

4.1. **Przygotowanie.**
- DevKitC N8R8 v1.1 z decyzji 1.2, poza płytką. Obraz `l0` wgrany wcześniej przez USB (polecenie `NAP` jest tylko w obrazach `l0` i `v2`, a `v2` na gołej DevKitC może sam przejść do wyłączania przez przypadkowy pomiar ogniw).
- PPK2 jako źródło (Source meter) 3,30 V, dwa przewody USB (do 1 A), próbkowanie 100 kS/s. Wyjście PPK2 na pin 3V3 (J1.1 DevKitC), masa na GND. USB DevKitC odłączone.

4.2. **Trzy stany**, każdy po 60 s średniej z PPK2:
- (a) reset: pin EN zwarty do GND przewodem. Mierzy obciążenie samej płytki: dioda zasilania, CP2102N, prąd wsteczny przez R24 do wyjścia SGM2212;
- (b) praca bez uśpienia: start z PPK2, bez USB (program działa sam);
- (c) lekkie uśpienie: przewód USB **bez VBUS** do złącza USB (natywnego), `PREP 1`, `NAP 30000`, zaraz potem odłączyć przewód; średnia PPK2 z okna uśpienia. Że DevKitC zgłasza się bez VBUS, trzeba sprawdzić na miejscu. Jeśli nie, stan (c) przechodzi do próby 9 na v2.
- Zapis: trzy średnie, zrzuty i eksport PPK2, wersja z `INFO`.
- Zaliczone: bez progu, liczby.
- Decyzje zależne: `AWAKE_UA` (dziś 45 mA) i `SLEEP_UA` (dziś 3 mA) w `firmware/src/cells.h`; R24 na DevKitC: gdy stan (a) jest istotny wobec W23 (48 h), R24 się usuwa. Istotność liczy sesja w repozytorium z modelu energii (`software/reference/obliczenia.py`). R24 jest na DevKitC, nie na v2, więc **ten wynik nie zmienia płytki v2.**
- Opcjonalnie, tylko na zapasowej DevKitC i za zgodą z 1.2: stan (a) i (c) z odlutowanym R24.

## Sesja 5: makieta płytki i obróbka skrzynki (3–4 h)

Wymaga próbek z [listy zakupów](#lista-zakupów). Kolejność obróbki: [Montaż w obudowie](README.md#montaż-w-obudowie), punkt 1. Dowód: `evidence/przymiarka-obudowy-RRRR-MM-DD.md` (wspólny z sesją 6).

5.1. **Makieta płytki 1:1** (decyzja 1.2).
- Wydruk obrysu, otworów i obrysów części (F.Fab, B.Fab, Edge.Cuts) poleceniem z [uruchomienia, „Rysunek montażowy”](uruchomienie.md#jak-orientować-płytkę-i-gdzie-mierzyć), skala 1:1 (`--scale 1` zamiast `--scale 0`). Obrys, otwory i złącza na krawędzi nie zmieniają się przy zmianie części U6, U1, R62; po przymiarce i tak sprawdza je sesja 7.
- Sprawdzenie skali suwmiarką: 200,0 × 120,0 mm ±0,3 mm. Inaczej drukować ponownie.
- Naklejenie na płytę 1,5–2 mm, wycięcie obrysu z językiem USB-C i wycięciem EN3, otwory H1–H6 Ø3,5 mm, sześć otworów Ø20 mm.

5.2. **Obróbka frontu i dolnej ściany** (jedna z dwóch skrzynek; druga zostaje na próbę gwintu i drugą sztukę).
- Szablon wiercenia frontu z położeń `PANEL` w [założeniach obudowy](../obudowa/zalozenia.py) i [Frontu w wariancie 2](README.md#front-w-wariancie-2-2026-11-09): pięć otworów PV6, CISZA Ø11,91 mm z noskiem 1,65 × 0,79 mm, ALARM Ø5,5 mm, kratka 7 × Ø1,5 mm, SERWIS Ø4 mm. Generatora szablonu w repozytorium jeszcze nie ma (`build.py` odmawia bez pomiarów), więc szablon przygotowuje sesja w repozytorium przed tą sesją. **To zależność do zlecenia w sesji 1.**
- Dolna ściana: USB-C 13,2 × 7,2 mm, EN3 Ø15,5 mm ze ścięciem, SMA ([obudowa R02](../r02/obudowa.md)).
- Zeszlifowanie słupków (20, 30) i (80, 30) na równo z frontem.
- Zapis: zmierzone średnice i położenia otworów wobec szablonu, wysokość słupków (`hammond_boss_height`, z modelu 4,5 mm) i grubość frontu pod słupkiem (`hammond_front_under_boss`, 2,9 mm) suwmiarką.
- Zaliczone: otwory w położeniach szablonu ±0,3 mm, słupki zgodne z modelem ±0,2 mm. Większa różnica słupków: **⚠ ZMIANA PŁYTKI** (wysokości liczone na modelu STEP, [Dopasowanie do obudowy](README.md#dopasowanie-do-obudowy-2026-11-09)).

## Sesja 6: przymiarka i próba przycisków w rękawicach (3 h)

Lista punktów to [README, „Blokuje”](README.md#blokuje-zamówienie-prototypów), pierwszy punkt. Tu w kolejności złożenia. Przy każdym: zapis wymiaru albo tak/nie, zdjęcie. Wymiary trafiają do `MEASUREMENTS` w [założeniach obudowy](../obudowa/zalozenia.py) przez sesję w repozytorium.

6.1. **Elementy panelu** (EN3, SMA, pięć PV6, CISZA z GT-4R, zawias u góry), jak w [Montażu](README.md#montaż-w-obudowie), punkt 2.
- Tuleja przełącznika (do Ø12,24 mm) w otworze Ø12,2 mm płytki GT-4R: wchodzi czy nie. Nie wchodzi: rozwiercenie płytki osłony (bez zmiany v2), zapisać.
- Dźwignia 18 mm pod osłoną (opis: 17,5 mm): klapka zamyka się, zamknięta spycha dźwignię w dół; puszczona klapka nie przerzuca dźwigni z położenia CISZA.
- Kierunek CISZY miernikiem między końcówkami: klapka zamknięta, przerwa; otwarta i dźwignia do zawiasu, zwarcie ([Front w wariancie 2](README.md#front-w-wariancie-2-2026-11-09)).
- Zaliczone: wszystkie trzy tak. Klapka się nie zamyka: inny przełącznik albo osłona; zmiana panelu, nie płytki (zapisać, decyzja właściciela).

6.2. **Makieta na tulejkach** (Harwin 6 mm, wkręty 3 × 12 z podkładką 1 mm).
- H1–H6 trafiają w słupki bez naprężenia; PV6 i CISZA przechodzą przez otwory Ø20 mm z luzem; język USB-C przy otworze w ścianie, czoło J4 według wydruku 0–1 mm od ściany; wycięcie EN3 mieści korpus i przewody, oś EN3 około 0,8 mm pod płytką; oś SMA i trasa przewodu do u.FL.
- Długość i trasa wiązki EN3 do J2 (J2 po lewej stronie wycięcia, obrócony) i kolejność żył według [polaczenia.md](polaczenia.md).
- Zaliczone: wszystko bez naprężenia i kolizji. **⚠ ZMIANA PŁYTKI** przy każdym niedopasowaniu otworu, języka, wycięcia albo położenia złącza: poprawka rozmieszczenia w `make_pcb.py`, nowy przebieg routera, sprawdzenia i pliki ([README, „Blokuje”](README.md#blokuje-zamówienie-prototypów)).

6.3. **Gwint słupka** (druga skrzynka): jeden wkręt 3 × 12 z podkładką w jednym słupku, dokręcanie do zerwania. Zapis: moment albo opis (liczba obrotów po oparciu), czy słupek Ø4,75 mm pęka. Zaliczone: słupek nie pęka przed dociśnięciem płytki. Pęka: inne wkręty albo wkładki; **⚠ ZMIANA PŁYTKI** tylko wtedy, gdy zmieni się średnica otworu. To, czy płytka trzyma się po kilku miesiącach, sprawdza się na prototypie, nie przed zamówieniem.

6.4. **Koszyk BH4AAW na klapce pokrywy**, cienka taśma ≤0,3 mm, na środku w osi u, z czterema ogniwami; pokrywa klapką po lewej ([Montaż](README.md#montaż-w-obudowie), punkty 6 i 7).
- Odstęp końcówek WSTECZ i GÓRA (PV6 we froncie, końcówki w linii rzędu) od koszyka z ogniwami: plastelina na końcówkach albo pomiar suwmiarką przez zdjętą pokrywę. Z modelu 1,4–2,7 mm.
- Mocowanie koszyka płasko czy na obrzeżu klapki; pokrywa zamyka się bez docisku.
- Zaliczone: odstęp ≥1 mm (zapas z modelu przy cienkiej taśmie), pokrywa się zamyka. Mniej: **⚠ ZMIANA PŁYTKI albo panelu** (rząd przycisków, inne przyciski, [odrzucone warianty](README.md#front-w-wariancie-2-2026-11-09)).

6.5. **Ekran:** stos szybki, panelu i pianki we froncie ([obudowa R02](../r02/obudowa.md)), panel Sharp z L0 bez odklejania albo zapasowy. Zapis: wysokość stosu i długość taśmy FPC do położenia J7 na makiecie. Zaliczone: taśma dochodzi do J7 bez ostrego zagięcia. Za krótka: **⚠ ZMIANA PŁYTKI** (położenie J7).

6.6. **D1 i BZ1.**
- D1 (WP7113ID z zakupów) osadzona kołnierzem pod otworem Ø5,5 mm, zasilona przez rezystor z DPS-150: widoczność z kilku metrów w świetle dziennym i przy przyciemnieniu.
- BZ1: L0 ma ten sam brzęczyk CEM-1203(42). L0 z USB, polecenie `BUZZ`, front przyłożony kratką nad brzęczyk w odległości jak na v2. Zapis: słyszalność z kilku metrów, ewentualnie odczyt miernika dźwięku w telefonie, z adnotacją.
- Zaliczone: dioda widoczna, sygnał słyszalny w pomieszczeniu. Nie: większa kratka albo otwór we froncie (zmiana panelu, nie płytki).

6.7. **Wio i u.FL:** prawdziwy Wio przyłożony do makiety w miejscu J8/J9. Według README moduł wisi elementami w dół, J9 po lewej i J8 po prawej patrząc z góry, piny 1 przy y 67,4, u.FL przy pinie 7 J2 modułu ([README, „Blokuje”](README.md#blokuje-zamówienie-prototypów)). Zapis: zdjęcie zestawienia ze schematem pinów Seeed. Zaliczone: pin „3V3” Wio trafia w J9.3, „GND” w J9.2 ([uruchomienie](uruchomienie.md), krok 13), u.FL dostępne przy zamkniętej obudowie. Inaczej **⚠ ZMIANA PŁYTKI** (gniazda albo ich strona).

6.8. **Kable USB-C:** 3–4 kable o różnych osłonach wtyku w otworze ściany przy języku makiety. Zapis: czy osłona przechodzi przez otwór 13,2 × 7,2 mm i czy wtyk dochodzi do położenia gniazda bez oporu o ścianę (gniazda na makiecie nie ma, więc mierzy się głębokość wejścia suwmiarką). Zaliczone: wszystkie kable wchodzą. Nie: większy otwór w ścianie (bez zmiany płytki) albo **⚠ ZMIANA PŁYTKI** (położenie czoła J4).

6.9. **Strzałki „GÓRA”** na pokrywie i ścianie ([Montaż](README.md#montaż-w-obudowie), punkt 7): naklejone, pokrywa obrócona o 180° nie zamyka się (sprawdzić bez dociskania śrub).

6.10. **Przyciski w rękawicach** ([README](README.md#blokuje-zamówienie-prototypów), drugi punkt; [odbiór T8](../../docs/spec/odbior.md#próby): grube rękawice). Front z pięcioma PV6, każdy przycisk na miernik (ciągłość) albo na wejście L0.
- Rękawice: grube zimowe i robocze; co najmniej dwie osoby, jeśli się da.
- Przebieg: każdy z czterech przycisków nawigacji po 20 naciśnięć w rękawicach; sekwencja GÓRA, DÓŁ, GÓRA, OK 5 razy; wyłącznik przytrzymany 2 s.
- Zapis: liczba chybionych i podwójnych naciśnięć, naciśnięcia sąsiedniego przycisku przy rozstawie 32 mm, uwagi osób.
- Zaliczone: bez naciśnięć sąsiada, chybienia pojedyncze i bez powtórzeń. Inaczej rozstaw albo przyciski: **⚠ ZMIANA PŁYTKI** (otwory Ø20 mm, J10) i frontu.

## Sesja 7: przegląd zmiany części i poprawek (1–1,5 h)

Druga sesja zmienia na v2 trzy części, których zabrakło w JLC: U6 LTC2955ITS8-2 → LTC2955ITS8-1 z inwerterem (BSS138 i rezystor), U1 → CY15B104Q-SXI, R62 432k → Viking ARG05FTC4323N; płytka będzie przetrasowana od nowa. Właściciel tej zmiany nie robi, tylko ją przegląda. Dowód: komentarz w PR tej zmiany i wpis w raporcie sesji 8.

7.1. **Przegląd zmiany.**
- W PR: opis w README zgodny z [torem zasilania](README.md#tor-zasilania): włączenie zboczem ON, przytrzymanie przy wyłączaniu bez MCU i KILL działają tak samo jak w wersji `-2` (według karty wersje `-1` i `-2` różnią się polaryzacją wyjścia EN, którą odwraca inwerter); `schemat.pdf` przy U6 i nowym tranzystorze; U1 zgodny z `firmware/src/fram_id.h` (CY15B104Q jest na liście); R62 432 kΩ 1% jak dotąd.
- W `checks/`: ERC 0, DRC 0 poza sitodrukiem, 0 niepołączonych; nowe części w [tools/jlc_models.txt](tools/jlc_models.txt).
- Zaliczone: wszystko tak. Pytania zapisać w PR przed zatwierdzeniem.

7.2. **Poprawki z sesji 3 i 6** (jeśli były): w tym samym przebiegu routera co zmiana części; przegląd jak w 7.1.

7.3. **Zatwierdzenie stanu do zamówienia:** commit z plikami w `fabrication/`, z którego idzie zamówienie, i tag z decyzji 1.2. Zapis: commit, tag, SHA-256 `plytka-v2-gerber.zip`, `jlc-bom.csv`, `jlc-cpl.csv`.

## Sesja 8: dzień zamówienia w JLC (1–1,5 h)

Procedura podglądu: [README, „Sprawdzenie w podglądzie JLC”](README.md#sprawdzenie-w-podglądzie-jlc-dla-właściciela). Dowód: `evidence/zamowienie-jlc-RRRR-MM-DD.md` (pliki z sumami, stany, zrzuty, numer zamówienia, kwota).

**Pliki**
- [ ] `fabrication/plytka-v2-gerber.zip`, `fabrication/jlc-bom.csv`, `fabrication/jlc-cpl.csv` z commita z 7.3; SHA-256 zgodne z zapisanymi.
- [ ] Gerbery wczytane w podglądzie JLC: 4 warstwy miedzi, obrys z językiem USB-C i wycięciem EN3, sześć otworów Ø20 mm, H1–H6 Ø3,5 mm.

**Opcje płytki** ([Liczba warstw](README.md#liczba-warstw-4))
- [ ] 4 warstwy, 1,6 mm, stos JLC04161H-7628.
- [ ] Wykończenie ENIG (części bez nóżek U5, D18, D19), nie HASL.
- [ ] Przelotki zakryte maską, jak na płytce testowej. README v2 tego nie ustala, więc potwierdzić z sesją w repozytorium przed zamówieniem.
- [ ] **5 PCB, montaż 2 sztuk.**
- [ ] Montaż obu stron: SMD od góry, przewlekane od spodu i od góry (SW6, JP3, D1, BZ1).

**Stany magazynu JLC** (odczyt w dniu zamówienia, zapis stanu przy każdej części)
- [ ] Mały stan: U7 LTC3115-1 (20 sztuk przy ostatnim odczycie), U3 TPS3840PH27DBVRQ1 (39), C13 LMK325ABJ107MM-P (20), BZ1 CEM-1203(42) (58).
- [ ] Nowe części z sesji 7: LTC2955ITS8-1, CY15B104Q-SXI, ARG05FTC4323N, BSS138 i rezystor inwertera.
- [ ] Pozostałe z [Numerów LCSC](README.md#numery-lcsc) z małym stanem: U2, D1, L1, L2.
- [ ] Zaliczone: każda linia ma stan na 2 płytki plus naddatek, który doliczy formularz. Brak w dniu zamówienia: zamówienie czeka; sesja w repozytorium szuka zamiennika (jak przy U6, U1, R62) albo część trafia do lutowania ręcznego. **⚠ ZMIANA PŁYTKI**, jeśli zamiennik ma inny footprint.

**Lista części w formularzu**
- [ ] Każda linia potwierdzona, żadnej bez części; linia F1A/F1B zaznaczona ręcznie (ostrzeżenie o typach części).
- [ ] D20 nie jest montowany (nie ma go w plikach).

**Podgląd rozmieszczenia, obie strony** (zrzuty strony górnej i dolnej, duże, do sprawdzenia przed opłaceniem)
- [ ] Nowe części: U6 (LTC2955ITS8-1), tranzystor i rezystor inwertera, U1 (CY15B104Q-SXI): różowa kropka przy znaczniku pinu 1 na sitodruku.
- [ ] F1A i F1B: lustrzane odbicia, płytka ogranicznika każdego po stronie zewnętrznej, przy białej kresce (F1A 180°, F1B 0°; po zmianie z 2026-11-11 podglądu F1 jeszcze nie powtórzono).
- [ ] D1: ścięcie obudowy po stronie ścięcia na sitodruku (w bibliotece JLC pad 1 to anoda).
- [ ] L1: końcówki na górnym i dolnym padzie, nie w poprzek (zły obrót zwiera węzeł przetwornicy 5 V z +3V3).
- [ ] Reszta tabeli „Na co patrzeć” z README, bo po nowym przebiegu routera położenia części mogły się zmienić.

**Przed opłaceniem**
- [ ] Zrzuty przesłane do sprawdzenia i potwierdzone.
- [ ] Zapisane: numer zamówienia, kwota (montaż około 270 €), termin.
- [ ] Osobno, poza JLC: bezpiecznik T1A, zworka JP3, D20 i dwa Nichicon UKL na zapas (EXTRAS w `tools/design.py`), jeśli nie były w zakupach z sesji 1.

## Lista zakupów

Ilości dla przymiarki. Numery i źródła są w [bom.csv](bom.csv) (EXTRAS w `tools/design.py`), [obudowie](../obudowa/README.md#następne-kroki) i [obudowie R02](../r02/obudowa.md).

**Obudowa i panel** (sesje 5 i 6; w repozytorium zalecane, bez decyzji o zakupie)
- Hammond 1599KBAT, 2 sztuki (jedna do obróbki, druga na próbę gwintu i drugą sztukę; [obudowa R02](../r02/obudowa.md) zaleca dwie);
- E-Switch PV6F240SS, 5 sztuk (cztery przyciski i wyłącznik);
- E-Switch 100SP1T8B13M1QEH i CW Industries GT-4R, po 1;
- Switchcraft EN3, gniazdo 2-stykowe (EN3P2F16X albo EN3P2FX) i pasujący wtyk;
- gniazdo SMA i przewód u.FL–SMA (krawędziowe czy przepustowe nie jest rozstrzygnięte w [obudowie R02](../r02/obudowa.md); do przymiarki przepustowe z przewodem);
- Hammond BH4AAW i taśma dwustronna ≤0,3 mm, około 60 × 55 mm;
- Harwin R30-6700694 (tulejka 6 mm), Bossard BN 82428 3 × 12, Essentra 1340107 (podkładka 1 mm), po 6, i kilka zapasowych wkrętów do próby gwintu;
- szybka PC albo PMMA 1–1,5 mm, matowa, i pianka do stosu ekranu ([obudowa R02](../r02/obudowa.md));
- Kingbright WP7113ID, 1 sztuka (D1 do próby widoczności);
- JST XHP-5, XHP-2 i styki SXH-001T-P0.6 do wiązek przymiarki (zaciskarka, jeśli jej nie ma);
- rękawice: grube zimowe i robocze;
- 3–4 kable USB-C o różnych osłonach wtyku;
- płyta 1,5–2 mm na makietę płytki, klej, wiertło Ø3,5 mm, wiertło albo wykrojnik Ø16 i Ø20 mm, wiertło stopniowe, pilniki, wkrętak PZ1.

**Przyrządy i drobne części** (sesje 2–4)
- drugi multimetr z zakresem mA i µA (brak w repozytorium);
- ładowarka USB-PD 20 V do DPS-150, jeśli obecna daje mniej;
- 5 zworek 2,54 mm do płytki testowej (np. BOOMELE C5305) albo z zapasu po L0;
- 2 przewody Dupont żeńskie z gołym końcem, około 10 cm;
- przewód USB bez VBUS albo przejściówka odcinająca VBUS (stan (c) sesji 4);
- suwmiarka, jeśli jej nie ma.

**Do prototypów, nie blokują zamówienia** (warto w tym samym zamówieniu)
- bezpiecznik T1A 5 × 20 mm (Schurter 0001.2504 albo Littelfuse 0477001), zworka Würth 60900213421, 2 × SMBJ33CA (D20), 2 × Nichicon UKL1E101MPD (EXTRAS);
- części z [uruchomienia, „Do kupienia lub przygotowania”](uruchomienie.md#do-kupienia-lub-przygotowania): wtyczki JST z przewodami, tulejki ≥25 mm, antena albo obciążenie 50 Ω, kondensator ≥1000 µF/63 V;
- dwie DevKitC N8R8 v1.1 i dwa Wio SX1262, jeśli prototypy nie biorą modułów z L0 (decyzja 1.2).

Licencja dokumentacji: CC-BY-4.0 według [LICENSE.md](../../LICENSE.md).
