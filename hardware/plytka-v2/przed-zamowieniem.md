# Płytka v2: praca przy biurku przed zamówieniem prototypów

Plan na 2026-11-29 dla właściciela: co trzeba zrobić osobiście (pomiary, przymiarka, zakupy, decyzje), zanim zamówienie dwóch prototypów v2 w JLC zostanie zatwierdzone i opłacone. Warunki są w [README, „Blokuje zamówienie prototypów”](README.md#blokuje-zamówienie-prototypów). Ten plan mówi, w jakiej kolejności je wykonać, czym i co zapisać. Wymagań nie przepisuje. Części nazywa po funkcji, z oznaczeniem z płytki w nawiasie (np. „przetwornica 3,3 V (U7)”). Oznaczenia są na sitodruku i na [rysunku montażowym](uruchomienie.md#jak-orientować-płytkę-i-gdzie-mierzyć).

**Razem: 8 sesji przy biurku, około 17–19 h pracy.** Najdłużej blokuje dostawa próbek obudowy (sesje 5 i 6). Jeśli przymiarka wymusi zmianę rozmieszczenia, dochodzi jeszcze nowy przebieg routera i sprawdzenia w repozytorium. Sesje 2–4 (przetwornica i DevKitC) można robić od razu, jeśli płytki testowe przetwornicy są już dostarczone.

**Decyzje właściciela z 2026-11-29:** prototypy zamawia się bez czekania na przymiarkę (sesje 5 i 6 idą równolegle z produkcją, a zmiany rozmieszczenia z przymiarki trafiają do serii); ograniczenie prądu przy pierwszym włączeniu 0,10 A z wejścia ogniw bez modułów, 0,30 A z J2 i po włożeniu modułów (`proby.md` i `uruchomienie.md` ujednolicone); `EFFICIENCY_PERCENT` 80%. Znaki **⚠ ZMIANA PŁYTKI** przy przymiarce dotyczą więc płytek serii, nie prototypów.

**Stan 2026-11-29:** sesje 2 i 3 zrobione, bez zmiany płytki i programu ([sprawność](evidence/przetwornica-sprawnosc-2026-11-29.md): Burst Mode 79–82% w zakresie ogniw; [start L0](evidence/przetwornica-start-2026-11-29.md): 12 startów przy 4,0/7,3/12,8 V bez spadku poniżej około 3,21 V, L0 + 60 mA w Burst Mode około 3,29 V, w PWM około 3,25 V). Prądy wyłączenia i bez obciążenia zmierzone tylko przy 4,0 V. Decyzje właściciela: skrzynka szara (1599KGYBAT), drugiego multimetru nie kupujemy. Otwarte: sesja 4, próbki obudowy (sesje 5 i 6), pliki po zmianie części (sesje 7 i 8, prowadzi je lokalna sesja właściciela).

Znak **⚠ ZMIANA PŁYTKI** oznacza krok, którego wynik może wymusić zmianę v2 przed zamówieniem. Wtedy zamówienie czeka na poprawkę, nowy przebieg `build.sh` i ponowny podgląd JLC (sesja 8).

## Kolejność

| Sesja | Co | Czas | Wymaga | Blokuje |
|---|---|---|---|---|
| 1 | decyzje, zamówienia, zdjęcia | 1 h | — | wszystkie |
| 2 | płytka testowa przetwornicy: pierwsze włączenie i sprawność | 3–3,5 h | drugi multimetr, ładowarka PD ≥20 V | stała sprawności w programie, Z11 |
| 3 | start L0 z płytki testowej przy 4 V, obciążenie jak przy nadawaniu | 2,5 h | sesja 2 (punkty 2.1–2.2) | ⚠ tryb przetwornicy i pojemność na 3,3 V |
| 4 | pobór DevKitC przez pin 3V3 bez USB (PPK2) | 1,5 h | wolna DevKitC, przewód USB bez VBUS | stałe poboru w programie, rezystor R24 na DevKitC |
| 5 | makieta płytki 1:1 i obróbka skrzynki | 3–4 h | próbki obudowy, szablon frontu | sesja 6 |
| 6 | przymiarka i próba przycisków w rękawicach | 3 h | sesja 5 | ⚠ rozmieszczenie |
| 7 | przegląd zmiany trzech części i poprawek po przymiarce | 1–1,5 h | zmiana z drugiej sesji, wyniki 3 i 6 | sesja 8 |
| 8 | dzień zamówienia w JLC | 1–1,5 h | sesja 7 | — |

Sesje 2–4 i 5–6 są od siebie niezależne. Sesja 7 czeka na zmianę części z drugiej sesji (sterownik przycisku zasilania, pamięć FRAM, rezystor dzielnika przetwornicy; nowe ścieżki) i na wyniki z sesji 3 i 6, bo każda poprawka płytki idzie w tym samym przebiegu routera.

## Dowody

- Każda sesja kończy się raportem `hardware/plytka-v2/evidence/<próba>-RRRR-MM-DD.md` według [zasad planu prób](proby.md#zasady): osoba, data, przyrządy z numerami, numer płytki (która z dwóch płytek testowych, który zestaw L0), wersja programu z `INFO`, przebieg, wynik, odchylenia. Obok zrzuty oscyloskopu, eksport PPK2 (jeśli ma rozsądny rozmiar), zdjęcia.
- [README przetwornicy](../przetwornica-3v3/README.md#pomiar) i przekazanie sesji „v2-pomiar-3v3” kierują wyniki przetwornicy do `hardware/r02/checks/`. Ten plan przyjmuje jedno miejsce, `hardware/plytka-v2/evidence/`, a wpis w Z11 [projektu zasilania](../r02/zasilanie.md) odsyła do raportu. Do uzgodnienia z sesją „v2-pomiar-3v3”; odnośnik w README przetwornicy poprawia sesja, która wpisuje wyniki.
- Wyniki wpisuje do repozytorium sesja w repozytorium (stałe w `firmware/src/cells.h`, Z11, `MEASUREMENTS` w [założeniach obudowy](../obudowa/zalozenia.py), [proby.md](proby.md#przed-płytką-v2)). Właściciel tylko mierzy i zapisuje odczyty.
- Każdy odczyt zapisuje się od razu, z jednostką i miejscem pomiaru, także wynik poza kryterium. Brakującej wartości się nie szacuje.

## Przyrządy

Stan z [uruchomienia, „Przyrządy i ich granice”](uruchomienie.md#przyrządy-i-ich-granice) i z przekazania sesji „v2-pomiar-3v3” (2026-11-29):

| Przyrząd | Do czego tu | Granica |
|---|---|---|
| zasilacz FNIRSI DPS-150 | źródło 4,0–12,8 V dla płytki testowej | odczyt prądu ±5 mA, bezużyteczny poniżej około 10 mA; wyjście zawsze niższe od napięcia ładowarki, więc 12,8 V wymaga ładowarki PD 15–20 V |
| Nordic PPK2 | źródło 4,0 V z pomiarem prądu (sesja 2), źródło 3,3 V dla DevKitC (sesja 4), profil prądu startu (sesja 3) | 0,8–5,0 V, do 1 A (dwa przewody USB); masa PPK2 to masa laptopa; bocznik dokłada spadek, więc przebieg napięcia z tego przebiegu się nie liczy; **jako źródło zaniża prąd wejścia LTC3115-1 w Burst Mode o około połowę** (2026-11-29, [sprawność](evidence/przetwornica-sprawnosc-2026-11-29.md)), więc prąd pracy w Burst Mode mierzy się zasilaczem DPS-150 |
| FNIRSI 2D15P, oscyloskop | spadki napięcia 3,3 V przy starcie | dwa kanały ze wspólną masą, 100 MHz przy jednym, 50 MHz przy dwóch; pamięć ustawić na 1M; pomiar bez ładowarki (masa pływająca) |
| FNIRSI 2D15P, multimetr | napięcia, rezystancje, prąd mA tylko przy odłączonych sondach | jeden miernik; jako amperomierz tylko z pustymi wejściami oscyloskopu ([pomiar prądu Wio](../xiao-wici/evidence/prad-wio-2026-11-17.md)) |

**Brakuje:**
- **drugiego multimetru z zakresem mA i µA.** Sprawność przy 6,0, 7,3 i 12,8 V wymaga naraz amperomierza na wejściu (PPK2 mierzy prąd tylko na przewodzie do 5 V, a DPS-150 ma ±5 mA) i woltomierza na polach pomiarowych. Bez niego sesja 2 daje tylko punkty 4,0 V. 2026-11-29 sprawność zmierzono bez niego (prąd z wyświetlacza DPS-150, zgodny z PPK2 w PWM do 0,2 mA); właściciel nie kupuje drugiego multimetru, więc prądy µA przy 6–12,8 V zostają niezmierzone. [Plan prób](proby.md#przyrządy) i tak wymaga dwóch multimetrów, w tym jednego z µA (stan wyłączony przy 6–7,3 V);
- **ładowarki USB-PD 20 V** do DPS-150, jeśli obecna daje mniej (punkty 12,8 V); do 24 i 28,8 V w [uruchomieniu](uruchomienie.md) potrzebne jest zasilanie wejścia 32 V, ale to nie blokuje zamówienia;
- **suwmiarki**, jeśli jej nie ma (sesje 5 i 6).

## Sesja 1: decyzje, zamówienia i zdjęcia (około 1 h)

1.1. **Zakupy:** złożyć zamówienia z [listy zakupów](#lista-zakupów). Najpierw próbki obudowy, bo dostawa jest najdłuższa (Hammond 1599KBAT: DigiKey miał 2026-10-08 2 sztuki na stanie, reszta w fabryce około 4 tygodni, [obudowa R02](../r02/obudowa.md)).
- Zapis: data zamówień, dostawca, termin dostawy, w raporcie sesji 5.
- Decyzja zależna: termin sesji 5 i 6, a więc termin zamówienia płytki.

1.2. **Decyzje właściciela** (raport `evidence/decyzje-przed-zamowieniem-RRRR-MM-DD.md`):
- **makieta płytki do przymiarki:** wydruk 1:1 naklejony na płytę 1,5–2 mm (zalecane, sesja 5) albo osobne zamówienie gołych PCB obecnej wersji (kilka dni i koszt, a obrys i otwory są te same; po zmianie części ścieżki i tak się zmienią);
- **która DevKitC do sesji 4:** zapasowa albo wyjęta z L0 (L0 jest potrzebny w sesji 3); jeśli rezystor R24 na DevKitC ma być odlutowany na próbę, tylko na zapasowej;
- **moduły do prototypów v2:** dwie DevKitC N8R8 v1.1 i dwa moduły radiowe Wio SX1262 z L0 czy nowe (jeśli nowe, dopisać do zakupów);
- **drugi multimetr i ładowarka PD** (sekcja [Przyrządy](#przyrządy));
- **ograniczenie prądu przy pierwszym włączeniu prototypu** ([niżej](#ograniczenie-prądu-przy-pierwszym-włączeniu));
- **oznaczenie zamówienia:** tag plików zamówienia, np. `hw-plytka-v2-r1`, jak `hw-przetwornica-3v3-r1` dla płytki testowej.

1.3. **Zdjęcia i odpowiedzi dla sesji „v2-pomiar-3v3”** (prośba wysłana 2026-11-11, bez odpowiedzi; ponowić), zanim cokolwiek się podłączy:
- zdjęcie L0 od góry: zworki JP1, JP2, JP3 i złącza J11, J12 z czytelnymi napisami (czy zworka zasilania 3,3 V płytki (JP1) jest założona i czy listwa JP3 jest wlutowana);
- zdjęcie płytki testowej przetwornicy z napisem „WICI 3V3” na dole: zaciski wejścia (J1) i wyjścia (J2), zworki JP1–JP5, numer płytki;
- zdjęcie ekranu DPS-150 i tabliczki ładowarki (napięcia PD);
- program na L0: wiersz `INFO` (obraz `l0`, wersja) przez USB, z L0 zasilanym tylko z USB, i czy przy starcie włącza ekran i radio;
- czy są dwa krótkie (do około 10 cm) przewody Dupont żeńskie z gołym końcem do zacisku wyjścia płytki testowej.
- Dowód: zdjęcia w `evidence/`, odpowiedzi w raporcie sesji 2.

### Ograniczenie prądu przy pierwszym włączeniu

Dokumenty podają dwie wartości dla tego samego kroku: zasilacz na wejście ogniw, 6,0 V, prototyp bez modułów.
- [proby.md](proby.md#próby), próba 1: **300 mA**, z uzasadnieniem „prąd włączania około 250 mA”;
- [uruchomienie.md](uruchomienie.md#3a-z-wejścia-ogniw-j1-stacja-wyłączona), część 3a, krok 2: **0,10 A**, za [README przetwornicy](../przetwornica-3v3/README.md#pomiar) (pierwsze włączenie 100–200 mA).

**Propozycja: 0,10 A** przy pierwszym włączeniu z wejścia ogniw, bez modułów (części 3a–3d i 4 uruchomienia, próba 1 do chwili podłączenia 12 V). Uzasadnienie:
- około 250 mA to prąd włączania wejścia 12 V: kondensator łącznika (C32 27 nF) ustala narastanie VSYS przez łącznik 12 V ([Na pierwszych sztukach v2](README.md#na-pierwszych-sztukach-v2), punkt C50). Wejście ogniw nie ma łącznika; ładuje szynę przez rezystor 1 Ω (R40) i diodę (D7), więc tej liczby nie da się przenieść na ogniwa;
- bez modułów płytka pobiera po włączeniu kilka mA. Przy 0,10 A ładowanie około 120 µF szyny do 6 V trwa około 7 ms, więc limit spowalnia tylko ładowanie szyny i niczego nie odcina;
- zwarcie po montażu przy 0,10 A daje najwyżej 0,6 W, a przy 0,30 A trzy razy więcej.

0,30 A zostaje tam, gdzie uruchomienie już je ma: wejście 12 V (część 3e, 12,6 V, prąd włączania przez łącznik) i od włożenia DevKitC (część 5). Po decyzji sesja w repozytorium poprawia próbę 1 w proby.md.

## Sesje 2–4: przetwornica 3,3 V i DevKitC

**Te pomiary prowadzi lokalna sesja właściciela „v2-pomiar-3v3”.** Procedury są w [README przetwornicy, „Pomiar”](../przetwornica-3v3/README.md#pomiar), w [README v2, „Blokuje”](README.md#blokuje-zamówienie-prototypów) i w [proby.md, „Przed płytką v2”](proby.md#przed-płytką-v2). Kroki z jej przekazania (zdjęcia, pierwsze włączenie, podłączenie L0, oscyloskop) zostają tam. Poniżej jest tylko to, co z tych pomiarów musi być gotowe przed zamówieniem: przyrządy, ustawienia, zapis, kryterium i decyzja. Kroki oznaczone **(do uzgodnienia)** nie mają procedury w repozytorium i trzeba je ustalić z tamtą sesją, zanim się je wykona.

## Sesja 2: płytka testowa przetwornicy, pierwsze włączenie i sprawność (3–3,5 h)

Procedura: [README przetwornicy, „Pomiar”](../przetwornica-3v3/README.md#pomiar), punkty 1–3. Dowód: `evidence/przetwornica-sprawnosc-RRRR-MM-DD.md`.

2.1. **Pierwsze włączenie samej płytki testowej** (bez L0), według przekazania sesji „v2-pomiar-3v3”.
- Przed zasilaniem biegunowość zacisków na zdjęciu z 1.3: wejście (J1) ma minus u góry, wyjście (J2) plus u góry, przy napisie „WICI 3V3” na dole. Płytka nie ma ochrony przed odwrotną polaryzacją: zamiana przewodów niszczy przetwornicę.
- DPS-150: 4,0 V, limit 0,2 A; praca (JP4 1–2), Burst Mode (JP5 2–3), bez zworek obciążeń.
- Zaliczone: wyjście około 3,31 V na polu pomiarowym TP3, zasilacz w trybie stałego napięcia (CV). Inaczej STOP.

2.2. **Prąd wyłączenia i bez obciążenia**, README przetwornicy punkty 1 i 2. Przy 4,0 V PPK2 jako źródło; przy 6,0 i 12,8 V drugi multimetr na µA w szereg z DPS-150. Zaliczone: wyłączenie ≤10 µA (karta: typowo 3 µA).

2.3. **Sprawność**, README przetwornicy punkt 3: wejście 4,0 / 6,0 / 7,3 / 12,8 V × Burst Mode 30 i 60 mA, PWM 60 i 150 mA (16 punktów, odczyt po minucie).
- Podłączenie: przy 4,0 V PPK2 jako źródło (napięcie i prąd wejścia), 2D15P kolejno na TP1 i TP3; przy pozostałych napięciach DPS-150 z limitem 0,5 A, drugi multimetr na mA w szereg na wejściu, 2D15P na TP1 i TP3. Bez drugiego multimetru tylko punkty 4,0 V; zapisać to w raporcie.
- Zapis: napięcie wejścia (TP1), prąd wejścia, napięcie wyjścia (TP3), prąd wyjścia (z rezystancji obciążenia zmierzonej przed włączeniem), tryb, sprawność.
- Zaliczone: bez progu.
- Decyzja zależna: `EFFICIENCY_PERCENT` (78%, od 2026-11-29 80% po pomiarze) w `firmware/src/cells.h` i Z11. Przy 74% model energii daje około 47 h, mniej niż W23 (48 h). Niska sprawność nie zmienia płytki przed zamówieniem prototypów; o 48 h rozstrzyga próba 10 na v2.

## Sesja 3: start L0 z płytki testowej przy 4 V (2,5 h)

Pytanie: czy przetwornica 3,3 V (U7) w Burst Mode od startu utrzyma napięcie przy starcie procesora ESP32-S3, ekranu i radia przy 4,0 V na wejściu ([README, „Blokuje”](README.md#blokuje-zamówienie-prototypów), [proby.md](proby.md#przed-płytką-v2), wiersz 2). Na v2 rezystor R63 trzyma linię trybu przetwornicy (PWM_SYNC, GPIO45) nisko do startu programu, więc start zawsze idzie w Burst Mode. Program L0 nie steruje trybem płytki testowej; tryb ustawia zworka JP5, czyli to najgorszy przypadek. Pojemność szyny L0 z płytką testową odpowiada v2, więc wynik przenosi się na v2, jeśli przewody mają do około 10 cm. Ustawienia niżej są z przekazania sesji „v2-pomiar-3v3”. Dowód: `evidence/przetwornica-start-RRRR-MM-DD.md`.

3.1. **Podłączenie.**
- L0 bez USB. Nigdy USB do DevKitC przy zasilaniu z płytki testowej: DevKitC dopuszcza jedno źródło.
- Wyjście płytki testowej (J2, plus) do szyny 3,3 V L0 (JP3.1 albo JP1, według zdjęcia z 1.3), minus do masy L0 (J11.1 albo J12.2). Zworka zasilania 3,3 V płytki L0 (JP1) zostaje założona.
- DPS-150: 4,0 V, **limit 1,0 A** (przy 0,5 A limit wejścia około 2 W sam mógłby wywołać spadek). Praca (JP4 1–2), Burst Mode (JP5 2–3), bez zworek obciążeń. Start: włączenie wyjścia zasilacza.

3.2. **Oscyloskop** (2D15P bez ładowarki, sondy 10X): kanał 1 na 3,3 V L0 przy JP1, DC, 0,5 V/działkę, 3,3 V w środku ekranu; kanał 2 na wejście (TP1). Wyzwalanie Single, zbocze opadające kanału 1 na 3,1 V, potem 3,0 i 2,9 V; 1 ms/działkę, pamięć 1M. Drugie okno 200 ms/działkę na cały start ekranu i radia.
- **(do uzgodnienia)** przebieg ze znacznikiem startu programu: kanał 2 na sygnał ekranu EXTCOMIN (GPIO17, gniazdo J5.10 na L0), który rusza dopiero w programie. Spadek przed jego pierwszym zboczem jest w czasie ładowania programu, po nim w kodzie stacji. Od tego zależy, czy wystarczy program, czy trzeba zmienić płytkę.

3.3. **Seria startów:** 4,0 V, 7,3 V i 12,8 V w Burst Mode, potem 4,0 V w PWM (JP5 1–2) dla porównania; każdy punkt co najmniej 5 razy. Zasilacz ma być w czasie startu w CV, nie w CC.
- Zapis: dla każdego startu najniższe napięcie 3,3 V (najwyższy poziom wyzwalania, który nie wyzwolił, i odczyt kursorem ze zrzutu), czas spadku od narastania, przed czy po EXTCOMIN, napięcie wejścia w chwili spadku, CV czy CC, czy L0 wystartował.
- Zaliczone: co najmniej około 3,0 V we wszystkich startach przy 4,0 V w Burst Mode. Granica bezwzględna: powyżej progu nadzorcy napięcia pamięci FRAM (U3), 2,66–2,74 V.

3.4. **Profil prądu startu** (PPK2 jako amperomierz w przewodzie wyjście → 3,3 V L0): 4,0 V, Burst Mode, 3 starty. Napięć z tego przebiegu się nie ocenia. Zapis: eksport PPK2, czas i wartość prądu powyżej 50 mA (Burst Mode obsługuje typowo poniżej 50 mA i sam nie przechodzi w PWM).

3.5. **(do uzgodnienia) Obciążenie jak przy nadawaniu** (radio około 60 mA przy 13 dBm, zmierzone na L0 2026-11-17):
- sama płytka testowa, 4,0 V: obciążenie 60 mA (JP1 + JP2) w Burst Mode i w PWM; skok obciążenia: JP2 zakładany przy pracującym JP1, wyzwalanie zboczem opadającym na 3,2 V;
- L0 z płytki testowej, 4,0 V, po starcie dołożone JP1 + JP2 (praca L0 plus 60 mA, jak nadawanie na v2), w Burst Mode i w PWM.
- Zapis: średnie i najniższe napięcie 3,3 V, tętnienia (zrzuty).
- Zaliczone: w PWM co najmniej 3,2 V ([T6 „Tor zasilania”](../../docs/spec/odbior.md#próby)). W Burst Mode bez progu (dlatego program włącza PWM na czas nadawania); wynik zapisany.

**⚠ ZMIANA PŁYTKI.** Wynik 3.3 i 3.4 rozstrzyga, według [README](README.md#blokuje-zamówienie-prototypów):
- co najmniej 3,0 V w Burst Mode przy 4,0 V: bez zmian;
- spadek poniżej 3,0 V tylko po EXTCOMIN (w kodzie stacji): płytka bez zmian, program włącza PWM zaraz po starcie, przed ekranem i radiem (`CONVERTER`);
- spadek przed EXTCOMIN (w czasie ładowania programu) albo ciągłe osuwanie, bo start długo bierze ponad 50 mA: **zmiana płytki przed zamówieniem.** Kolejno: większa pojemność na szynie 3,3 V albo rozdzielenie linii trybu przetwornicy i GPIO45 (0 Ω od PWM/SYNC do VCC przetwornicy). Ten drugi wariant daje stały PWM, około 12 mA bez obciążenia, czyli około 60 mW przy 6 V, i spycha pracę na ogniwach wyraźnie poniżej 48 h. GPIO45 wysoki przy resecie odpada (flash 1,8 V). Wariant wybiera sesja w repozytorium na podstawie przebiegów, a właściciel zatwierdza w sesji 7.

## Sesja 4: pobór DevKitC przez pin 3V3 bez USB (1,5 h)

**Decyzja właściciela z 2026-11-29: ten pomiar robi się na zmontowanej v2, nie przed zamówieniem.** Procedura zostaje jako opis pomiaru; na v2 DevKitC jest zasilana z płytki tak samo, przez pin 3V3 bez USB.

Zakres: [proby.md](proby.md#przed-płytką-v2), wiersz 3, i [elektronika, punkt 1](../../docs/spec/elektronika.md#zasilanie-stacji). Przekazanie sesji „v2-pomiar-3v3” ma ten pomiar jako ostatni krok, bez procedury, więc całość jest **(do uzgodnienia)**. Dowód: `evidence/devkitc-pobor-RRRR-MM-DD.md`.

4.1. **Przygotowanie.**
- DevKitC N8R8 v1.1 z decyzji 1.2, poza płytką. Obraz `l0` wgrany wcześniej przez USB (polecenie `NAP` jest tylko w obrazach `l0` i `v2`, a `v2` na gołej DevKitC może sam przejść do wyłączania przez przypadkowy pomiar ogniw).
- PPK2 jako źródło 3,30 V, dwa przewody USB (do 1 A), próbkowanie 100 kS/s. Wyjście PPK2 na pin 3V3 DevKitC (J1.1), masa na GND. USB DevKitC odłączone.

4.2. **Trzy stany**, każdy po 60 s średniej z PPK2:
- (a) reset: pin EN zwarty do GND przewodem. Mierzy obciążenie samej płytki: dioda zasilania, układ USB-UART (CP2102N), prąd wsteczny przez rezystor R24 (0 Ω) do wyjścia regulatora DevKitC (SGM2212);
- (b) praca bez uśpienia: start z PPK2, bez USB (program działa sam);
- (c) lekkie uśpienie: przewód USB **bez VBUS** do natywnego złącza USB, `PREP 1`, `NAP 30000`, zaraz potem odłączyć przewód; średnia z okna uśpienia. Że DevKitC zgłasza się bez VBUS, trzeba sprawdzić na miejscu. Jeśli nie, stan (c) przechodzi do próby 9 na v2.
- Zapis: trzy średnie, zrzuty i eksport PPK2, wersja z `INFO`.
- Zaliczone: bez progu.
- Decyzje zależne: `AWAKE_UA` (dziś 45 mA) i `SLEEP_UA` (dziś 3 mA) w `firmware/src/cells.h`; R24 na DevKitC: gdy stan (a) jest istotny wobec W23 (48 h), R24 się usuwa. Istotność liczy sesja w repozytorium z modelu energii (`software/reference/obliczenia.py`). R24 jest na DevKitC, nie na v2, więc **ten wynik nie zmienia płytki v2.**
- Opcjonalnie, tylko na zapasowej DevKitC i za zgodą z 1.2: stany (a) i (c) z odlutowanym R24.

## Sesja 5: makieta płytki i obróbka skrzynki (3–4 h)

Wymaga próbek z [listy zakupów](#lista-zakupów). Kolejność obróbki: [Montaż w obudowie](README.md#montaż-w-obudowie), punkt 1. Dowód: `evidence/przymiarka-obudowy-RRRR-MM-DD.md` (wspólny z sesją 6).

5.1. **Makieta płytki 1:1** (decyzja 1.2).
- Wydruk obrysu, otworów i obrysów części (warstwy F.Fab, B.Fab, Edge.Cuts) poleceniem z [uruchomienia, „Rysunek montażowy”](uruchomienie.md#jak-orientować-płytkę-i-gdzie-mierzyć), w skali 1:1 (`--scale 1` zamiast `--scale 0`). Obrys, otwory i złącza na krawędzi nie zmieniają się przy wymianie trzech części; po przymiarce i tak sprawdza je sesja 7.
- Sprawdzenie skali suwmiarką: 200,0 × 120,0 mm ±0,3 mm. Inaczej drukować ponownie.
- Naklejenie na płytę 1,5–2 mm, wycięcie obrysu z językiem pod gniazdo USB-C i wycięciem pod gniazdo 12 V (EN3), otwory montażowe H1–H6 Ø3,5 mm, sześć otworów Ø20 mm pod elementy panelu.

5.2. **Obróbka frontu i dolnej ściany** (jedna z dwóch skrzynek; druga zostaje na próbę gwintu i drugą sztukę).
- Szablon wiercenia frontu z położeń `PANEL` w [założeniach obudowy](../obudowa/zalozenia.py) i z [Frontu w wariancie 2](README.md#front-w-wariancie-2-2026-11-09): pięć otworów przycisków PV6, CISZA Ø11,91 mm z noskiem 1,65 × 0,79 mm, dioda alarmu Ø5,5 mm, kratka brzęczyka 7 × Ø1,5 mm, przycisk przygotowania Ø4 mm. Generatora szablonu w repozytorium jeszcze nie ma (`build.py` odmawia bez pomiarów), więc szablon przygotowuje sesja w repozytorium przed tą sesją. **To zależność do zlecenia w sesji 1.**
- Dolna ściana: USB-C 13,2 × 7,2 mm, EN3 Ø15,5 mm ze ścięciem, gniazdo anteny SMA ([obudowa R02](../r02/obudowa.md)).
- Zeszlifowanie słupków (20, 30) i (80, 30) na równo z frontem.
- Zapis: zmierzone średnice i położenia otworów wobec szablonu, wysokość słupków (`hammond_boss_height`, z modelu 4,5 mm) i grubość frontu pod słupkiem (`hammond_front_under_boss`, 2,9 mm).
- Zaliczone: otwory w położeniach szablonu ±0,3 mm, słupki zgodne z modelem ±0,2 mm. Większa różnica słupków: **⚠ ZMIANA PŁYTKI** (wysokości liczone na modelu STEP, [Dopasowanie do obudowy](README.md#dopasowanie-do-obudowy-2026-11-09)).

## Sesja 6: przymiarka i próba przycisków w rękawicach (3 h)

Lista punktów to [README, „Blokuje”](README.md#blokuje-zamówienie-prototypów), pierwszy punkt. Tu w kolejności złożenia. Przy każdym: wymiar albo tak/nie i zdjęcie. Wymiary trafiają do `MEASUREMENTS` w [założeniach obudowy](../obudowa/zalozenia.py) przez sesję w repozytorium.

6.1. **Elementy panelu** (gniazdo 12 V EN3, gniazdo SMA, pięć przycisków PV6, przełącznik CISZA z osłoną GT-4R zawiasem u góry), jak w [Montażu](README.md#montaż-w-obudowie), punkt 2.
- Tuleja przełącznika (do Ø12,24 mm) w otworze Ø12,2 mm płytki osłony: wchodzi czy nie. Nie wchodzi: rozwiercenie płytki osłony (bez zmiany v2), zapisać.
- Dźwignia 18 mm pod osłoną (opis osłony: 17,5 mm): klapka się zamyka, zamknięta spycha dźwignię w dół; puszczona klapka nie przerzuca dźwigni z położenia CISZA.
- Kierunek CISZY miernikiem między końcówkami: klapka zamknięta, przerwa; otwarta i dźwignia do zawiasu, zwarcie ([Front w wariancie 2](README.md#front-w-wariancie-2-2026-11-09)).
- Zaliczone: wszystkie trzy tak. Klapka się nie zamyka: inny przełącznik albo osłona; zmiana panelu, nie płytki (zapisać, decyzja właściciela).

6.2. **Makieta na tulejkach** (nylonowe 6 mm, wkręty 3 × 12 z podkładką 1 mm).
- Otwory H1–H6 trafiają w słupki bez naprężenia; przyciski i CISZA przechodzą przez otwory Ø20 mm z luzem; język pod gniazdo USB-C (J4) przy otworze w ścianie, czoło gniazda według wydruku 0–1 mm od ściany; wycięcie mieści korpus i przewody EN3, oś EN3 około 0,8 mm pod płytką; oś SMA i trasa przewodu do złącza anteny modułu radiowego (u.FL).
- Długość i trasa wiązki od EN3 do złącza 12 V (J2; po lewej stronie wycięcia, obrócone) i kolejność żył według [polaczenia.md](polaczenia.md).
- Zaliczone: wszystko bez naprężenia i kolizji. **⚠ ZMIANA PŁYTKI** przy każdym niedopasowaniu otworu, języka, wycięcia albo położenia złącza: poprawka rozmieszczenia, nowy przebieg routera, sprawdzenia i pliki ([README, „Blokuje”](README.md#blokuje-zamówienie-prototypów)).

6.3. **Gwint słupka** (druga skrzynka): jeden wkręt 3 × 12 z podkładką w jednym słupku, dokręcanie do zerwania. Zapis: moment albo opis (liczba obrotów po oparciu), czy słupek Ø4,75 mm pęka. Zaliczone: słupek nie pęka przed dociśnięciem płytki. Pęka: inne wkręty albo wkładki; **⚠ ZMIANA PŁYTKI** tylko wtedy, gdy zmieni się średnica otworu. To, czy płytka trzyma się po kilku miesiącach, sprawdza się na prototypie, nie przed zamówieniem.

6.4. **Koszyk ogniw BH4AAW na klapce pokrywy**, cienka taśma ≤0,3 mm, na środku, z czterema ogniwami; pokrywa klapką po lewej ([Montaż](README.md#montaż-w-obudowie), punkty 6 i 7).
- Odstęp końcówek przycisków WSTECZ i GÓRA (we froncie, końcówki w linii rzędu) od koszyka z ogniwami: plastelina na końcówkach albo pomiar suwmiarką przez zdjętą pokrywę. Z modelu 1,4–2,7 mm.
- Mocowanie koszyka płasko czy na obrzeżu klapki; pokrywa zamyka się bez docisku.
- Zaliczone: odstęp ≥1 mm, pokrywa się zamyka. Mniej: **⚠ ZMIANA PŁYTKI albo panelu** (rząd przycisków, inne przyciski, [odrzucone warianty](README.md#front-w-wariancie-2-2026-11-09)).

6.5. **Ekran:** stos szybki, panelu i pianki we froncie ([obudowa R02](../r02/obudowa.md)), panel Sharp z L0 bez odklejania albo zapasowy. Zapis: wysokość stosu i długość taśmy ekranu do położenia złącza ekranu (J7) na makiecie. Zaliczone: taśma dochodzi bez ostrego zagięcia. Za krótka: **⚠ ZMIANA PŁYTKI** (położenie J7).

6.6. **Dioda alarmu (D1) i brzęczyk (BZ1).**
- Dioda WP7113ID z zakupów osadzona kołnierzem pod otworem Ø5,5 mm, zasilona przez rezystor z DPS-150: widoczność z kilku metrów w świetle dziennym i przy przyciemnieniu.
- Brzęczyk: L0 ma ten sam brzęczyk (CEM-1203(42)). L0 z USB, polecenie `BUZZ`, front przyłożony kratką nad brzęczyk w odległości jak na v2. Zapis: słyszalność z kilku metrów, ewentualnie odczyt miernika dźwięku w telefonie, z adnotacją.
- Zaliczone: dioda widoczna, sygnał słyszalny w pomieszczeniu. Nie: większa kratka albo otwór (zmiana frontu, nie płytki).

6.7. **Moduł radiowy Wio i złącze anteny:** prawdziwy moduł przyłożony do makiety w miejscu gniazd radia (J8, J9). Według README moduł wisi elementami w dół, J9 po lewej i J8 po prawej patrząc z góry, piny 1 przy y 67,4, u.FL przy pinie 7 J2 modułu ([README, „Blokuje”](README.md#blokuje-zamówienie-prototypów)). Zapis: zdjęcie zestawienia ze schematem pinów Seeed. Zaliczone: pin „3V3” modułu trafia w J9.3, „GND” w J9.2 ([uruchomienie](uruchomienie.md#wio), krok 13), u.FL dostępne przy zamkniętej obudowie. Inaczej **⚠ ZMIANA PŁYTKI** (gniazda albo ich strona).

6.8. **Kable USB-C:** 3–4 kable o różnych osłonach wtyku w otworze ściany przy języku makiety. Zapis: czy osłona przechodzi przez otwór 13,2 × 7,2 mm i czy wtyk dochodzi do położenia gniazda bez oporu o ścianę (gniazda na makiecie nie ma, więc głębokość wejścia mierzy się suwmiarką). Zaliczone: wszystkie kable wchodzą. Nie: większy otwór w ścianie (bez zmiany płytki) albo **⚠ ZMIANA PŁYTKI** (położenie czoła gniazda USB-C).

6.9. **Strzałki „GÓRA”** na pokrywie i ścianie ([Montaż](README.md#montaż-w-obudowie), punkt 7): naklejone; pokrywa obrócona o 180° się nie zamyka (sprawdzić bez dociskania śrub).

6.10. **Przyciski w rękawicach** ([README](README.md#blokuje-zamówienie-prototypów), drugi punkt; [odbiór T8](../../docs/spec/odbior.md#próby): grube rękawice). Front z pięcioma przyciskami PV6, każdy przycisk na miernik (ciągłość).
- Rękawice: grube zimowe i robocze; co najmniej dwie osoby, jeśli się da.
- Przebieg: każdy z czterech przycisków nawigacji po 20 naciśnięć; sekwencja GÓRA, DÓŁ, GÓRA, OK 5 razy; wyłącznik przytrzymany 2 s.
- Zapis: chybione i podwójne naciśnięcia, naciśnięcia sąsiedniego przycisku przy rozstawie 32 mm, uwagi osób.
- Zaliczone: bez naciśnięć sąsiada, chybienia pojedyncze i bez powtórzeń. Inaczej rozstaw albo przyciski: **⚠ ZMIANA PŁYTKI** (otwory Ø20 mm, złącze przycisków J10) i frontu.

## Sesja 7: przegląd zmiany trzech części i poprawek (1–1,5 h)

Druga sesja zmienia na v2 trzy części, których zabrakło w JLC, a płytka będzie przetrasowana od nowa:
- sterownik przycisku zasilania (U6): LTC2955ITS8-2 → LTC2955ITS8-1 z inwerterem (tranzystor BSS138 i rezystor);
- pamięć FRAM (U1): → CY15B104Q-SXI;
- rezystor dzielnika przetwornicy 3,3 V (R62, 432 kΩ): → Viking ARG05FTC4323N.

Właściciel tej zmiany nie robi, tylko ją przegląda. Dowód: komentarz w PR tej zmiany i wpis w raporcie sesji 8.

7.1. **Przegląd zmiany.**
- W PR: opis w README zgodny z [torem zasilania](README.md#tor-zasilania). Włączenie przyciskiem i zboczem z 12 V, wyłączenie przytrzymaniem bez procesora i wyłączenie z programu działają tak samo jak dotąd (według karty wersje `-1` i `-2` różnią się polaryzacją wyjścia, którą odwraca inwerter). `schemat.pdf` przy sterowniku i nowym tranzystorze. Pamięć zgodna z `firmware/src/fram_id.h` (CY15B104Q jest na liście). Rezystor 432 kΩ 1% jak dotąd.
- W `checks/`: ERC 0, DRC 0 poza sitodrukiem, 0 niepołączonych; nowe części w [tools/jlc_models.txt](tools/jlc_models.txt).
- Zaliczone: wszystko tak. Pytania zapisać w PR przed zatwierdzeniem.

7.2. **Poprawki z sesji 3 i 6** (jeśli były): w tym samym przebiegu routera co zmiana części; przegląd jak w 7.1.

7.3. **Zatwierdzenie stanu do zamówienia:** commit z plikami w `fabrication/`, z którego idzie zamówienie, i tag z decyzji 1.2. Zapis: commit, tag, SHA-256 plików `plytka-v2-gerber.zip`, `jlc-bom.csv`, `jlc-cpl.csv`.

## Sesja 8: dzień zamówienia w JLC (1–1,5 h)

Procedura podglądu: [README, „Sprawdzenie w podglądzie JLC”](README.md#sprawdzenie-w-podglądzie-jlc-dla-właściciela). Dowód: `evidence/zamowienie-jlc-RRRR-MM-DD.md` (pliki z sumami, stany, zrzuty, numer zamówienia, kwota).

**Pliki**
- [ ] `fabrication/plytka-v2-gerber.zip`, `fabrication/jlc-bom.csv`, `fabrication/jlc-cpl.csv` z commita z 7.3; SHA-256 zgodne z zapisanymi.
- [ ] Gerbery w podglądzie JLC: 4 warstwy miedzi, obrys z językiem USB-C i wycięciem EN3, sześć otworów Ø20 mm, otwory montażowe Ø3,5 mm.

**Opcje płytki** ([Liczba warstw](README.md#liczba-warstw-4))
- [ ] 4 warstwy, 1,6 mm, stos JLC04161H-7628.
- [ ] **Wykończenie ENIG, nie HASL:** płytki z montażem mają części bez nóżek (łącznik 12 V U5, diody ochronne D18 i D19).
- [ ] **Via Covering: Plugged** (przelotki zatkane tuszem maski, bez dopłaty). Tented formularz przy 4 warstwach wyszarza (stan 2026-11-29). Płytka zakłada przelotki zakryte maską (`tenting` obu stron, Gerbery maski bez otworów nad przelotkami), a zatkanie to spełnia; przy padzie termicznym U7 z sześcioma przelotkami jest nawet lepsze, bo cyna nie ucieka spod układu. Nie wybierać Epoxy ani Copper paste Filled & Capped (dopłata bez potrzeby).
- [ ] Kontrola impedancji: nie (USB Full Speed jej nie potrzebuje). Miedź zewnętrzna 1 oz, wewnętrzna 0,5 oz (domyślne dla stosu). Specify Stackup: JLC04161H-7628, jeśli wybór nie zmienia ceny; inaczej No (płytka nie ma ścieżek z kontrolowaną impedancją, a odstępy wysokiego napięcia liczą się na warstwach zewnętrznych). Min via 0,3 mm (najmniejsza przelotka 0,3/0,6 mm), tolerancja obrysu ±0,2 mm.
- [ ] **Znak JLC: „Remove mark”** (mała dopłata): sitodruk nie ma miejsca na numer zamówienia, więc bez tej opcji JLC drukuje go, gdzie zechce.
- [ ] Maska zielona, test elektryczny flying probe (domyślne); bez złotych styków, otworów kastelowanych i metalizacji krawędzi.
- [ ] **5 PCB, montaż 2 sztuk.**
- [ ] Montaż obu stron: SMD od góry, przewlekane od spodu i od góry (przycisk przygotowania SW6, zworka JP3, dioda alarmu D1, brzęczyk BZ1). Od spodu są tylko części przewlekane, więc szablonu do pasty od spodu nie trzeba (jeśli formularz pyta, odpowiedzieć, że nie).
- [ ] **PCBA: Standard**, nie Economic: Economic nie montuje części przewlekanych ani obu stron.
- [ ] **Ramki technologiczne (edge rails) dodane przez JLC**: płytka nie ma ramek ani znaczników (fiducial), a JLC wymaga ich przy montażu i dodaje je samo. Ramki idą wzdłuż długich krawędzi (y 0 i y 120 mm), bo ramki na krótkich krawędziach grożą zakleszczeniem płytki w linii montażu (odpowiedź JLC z 2026-12-01 do zamówienia z 2026-11-30). Obrys nie jest prostokątem (narożniki 12 × 12 mm, wycięcie EN3, język USB-C do y 124,5 mm), a korpus gniazda USB-C (J4, x 44,7–55,3 mm) sięga y 126,1 mm. Dlatego w uwagach poprosić o wycięcie w dolnej ramce przy J4 (x około 40–60 mm, co najmniej 2 mm luzu od korpusu) i o mostki (mouse bites) z dala od J4, od R38 i R70 (x 120–135 mm, około 1 mm od dolnej krawędzi), od C38 (x 180–200 mm, przy ściętym narożniku) i na górnej krawędzi od brzęczyka BZ1 (x 172–189 mm, 2,7 mm od krawędzi). Formularz sam z siebie dodaje ramki na długich krawędziach (stan 2026-11-29), ale bez wycięcia, więc bez uwagi dolna ramka trafi na J4.
- [ ] **Depanel boards & edge rail before delivery: Yes**: JLC odcina ramki przed wysyłką; zostają tylko resztki mostków do spiłowania (lista „Po dostawie”).
- [ ] **„Confirm Production File” zaznaczone**: przed produkcją JLC przysyła panel z ramkami do zatwierdzenia; sprawdzić położenie ramek i mostków. Tak samo **„Confirm Parts Placement: Yes”**: JLC przysyła rozmieszczenie części po swojej korekcie obrotów do zatwierdzenia.
- [ ] **Assembly remark: Yes**, w polu jeden tekst (zawiera prośbę o ramki z punktu wyżej): „Please add the edge rails on the top and bottom (long) sides. The USB-C connector J4 (x ≈ 44.7–55.3 mm) overhangs the outline: the board tab reaches y = 124.5 mm and the connector body y ≈ 126.1 mm, so please make a cut-out in the bottom rail around J4 (about x = 40–60 mm) with at least 2 mm clearance to the connector body. No mouse bites on the bottom edge near J4 (x = 40–60 mm), R38 and R70 (x = 120–135 mm) or C38 (x = 180–200 mm), and on the top edge near BZ1 (x = 172–189 mm). D20 is intentionally not fitted; solder paste on its pads is acceptable. Please seat all through-hole parts flush with the board.” Ostatnie zdanie dlatego, że dioda alarmu D1 ma najwyżej 0,45 mm zapasu do frontu, gdy siedzi kołnierzem na płytce.
- [ ] **Board Cleaning: No.** Mycie całej płytki (rozpuszczalnik albo suchy lód) trafia w przycisk przygotowania SW6 (Omron B3F-1000, nieuszczelniony) i w otwór dźwiękowy brzęczyka BZ1. Topnik ma znaczenie tylko przy węźle EN sterownika przycisku zasilania, a tę okolicę myje się ręcznie po dostawie (lista „Po dostawie”). Conformal Coating też nie (zawiera mycie).
- [ ] Solder Paste: High temp. (bezołowiowa, domyślna); Shortage Preference: **Require Full Quantity** (przy braku części zamówienie staje, zamiast płytki bez części); Flying Probe Test montażu, Function test, Bake Components, Nitrogen: No; Photo Confirmation według uznania.
- [ ] Pole „Product Description” może pokazywać `jlcpcb_missing_text` (błąd tekstu formularza, stan 2026-11-30). Jeśli przy kasie pojawi się pole opisu towaru do odprawy, wpisać „Printed circuit board assembly”.

**Stany magazynu JLC** (odczyt w dniu zamówienia, zapis stanu każdej części)
- [ ] Mały stan: przetwornica 3,3 V (U7, LTC3115-1; 20 sztuk przy ostatnim odczycie), nadzorca napięcia FRAM (U3, TPS3840PH27DBVRQ1; 39), brzęczyk (BZ1, CEM-1203(42); 58).
- [ ] Nowe części z sesji 7: sterownik przycisku zasilania LTC2955ITS8-1, pamięć CY15B104Q-SXI, rezystor ARG05FTC4323N, tranzystor BSS138 i rezystor inwertera; kondensator C13 CL32A107MQVNNNE (C49066). Dioda D21 i kondensator C47 są w liniach Basic albo już w wykazie.
- [ ] Pozostałe z małym stanem z [Numerów LCSC](README.md#numery-lcsc): przetwornica ekranu (U2), dioda alarmu (D1), cewki przetwornic (L1, L2).
- [ ] Zaliczone: każda linia ma stan na 2 płytki plus naddatek, który doliczy formularz. Brak w dniu zamówienia: zamówienie czeka, a sesja w repozytorium szuka zamiennika (jak przy trzech częściach z sesji 7) albo część trafia do lutowania ręcznego. **⚠ ZMIANA PŁYTKI**, jeśli zamiennik ma inny footprint.

**Lista części w formularzu**
- [ ] Każda linia potwierdzona, żadnej bez części.
- [ ] **Linia zacisków bezpiecznika F1A, F1B zaznaczona ręcznie** (formularz ostrzega o możliwych różnych typach części).
- [ ] Ochrona łącznika (D20) nie jest montowana (nie ma jej w wykazie ani w pliku pozycji; jej pady dostają pastę, co jest zamierzone).

**Podgląd rozmieszczenia, obie strony** (zrzuty strony górnej i dolnej, duże, do sprawdzenia przed opłaceniem)
- [ ] Nowe części: sterownik przycisku zasilania (U6), tranzystor i rezystor inwertera, pamięć FRAM (U1): różowa kropka przy znaczniku pinu 1 na sitodruku; dioda D21 przy R87: pasek po stronie paska na sitodruku.
- [ ] Zaciski bezpiecznika (F1A, F1B): lustrzane odbicia, płytka ogranicznika każdego po stronie zewnętrznej, przy białej kresce (F1A 180°, F1B 0°; po zmianie z 2026-11-11 podglądu tych zacisków jeszcze nie powtórzono).
- [ ] Dioda alarmu (D1): ścięcie obudowy po stronie ścięcia na sitodruku (w bibliotece JLC pad 1 to anoda).
- [ ] Cewka przetwornicy ekranu (L1): końcówki na górnym i dolnym padzie, nie w poprzek (zły obrót zwiera węzeł przetwornicy 5 V z szyną 3,3 V).
- [ ] Reszta tabeli „Na co patrzeć” z README, bo po nowym przebiegu routera położenia części mogły się zmienić.

**Przed opłaceniem**
- [ ] Zrzuty przesłane do sprawdzenia i potwierdzone.
- [ ] Zapisane: numer zamówienia, kwota (montaż około 270 €), termin.
- [ ] Osobno, poza JLC: bezpiecznik T1A, zworka JP3, D20 i dwa kondensatory Nichicon UKL na zapas (EXTRAS w `tools/design.py`), jeśli nie były w zakupach z sesji 1.

**Po dostawie, na pierwszej płytce** (nie blokuje zamówienia, ale wynika z tej płytki)
- [ ] Bezpiecznik włożony w zaciski wchodzi bez siły: rozstaw zacisków 17,8 mm wobec zalecanych 18,8 mm, luz 0,2–0,55 mm na stronę ([Obroty i pozycje](README.md#pliki-produkcyjne)). Wchodzi z siłą: zapisać; footprint 18,8 mm do następnej wersji.
- [ ] Gniazdo USB-C (J4) od spodu: nóżki obudowy przylutowane; bez lutu dolutować ręcznie.
- [ ] Resztki mostków po ramkach spiłowane do obrysu: obrys jest dopasowany do skrzynki Hammond. Mostki są na górnej krawędzi przy x około 25–28, 79–82 i 144–147 mm, na dolnej przy x około 17–22, 69–75, 137–142 i 175–180 mm ([plik produkcyjny](evidence/zamowienie-jlc-2026-11-30.md#panel-i-plik-produkcyjny)); mostek przy x 69–75 mm jest tuż przy złączu koszyka J1.
- [ ] Przed pomiarem prądu w stanie wyłączenia: okolice U6, R86, R87, D21 i Q13 umyte alkoholem izopropylowym. Części przewlekane są lutowane ręcznie albo selektywnie i zostawiają topnik, a węzeł EN (R86 10 MΩ) jest wrażliwy na upływ rzędu 5 MΩ.

## Lista zakupów

Ilości dla przymiarki. Numery i źródła są w [bom.csv](bom.csv) (EXTRAS w `tools/design.py`), [obudowie](../obudowa/README.md#następne-kroki) i [obudowie R02](../r02/obudowa.md).

**Obudowa i panel** (sesje 5 i 6; w repozytorium zalecane, bez decyzji o zakupie)
- Hammond 1599KGYBAT (szara, decyzja 2026-11-29), 2 sztuki (jedna do obróbki, druga na próbę gwintu i drugą sztukę; [obudowa R02](../r02/obudowa.md) zaleca dwie);
- przyciski E-Switch PV6F240SS, 5 sztuk (cztery nawigacji i wyłącznik);
- przełącznik CISZA E-Switch 100SP1T8B13M1QEH i osłona CW Industries GT-4R, po 1;
- gniazdo 12 V Switchcraft EN3, 2-stykowe (EN3P2F16X albo EN3P2FX), i pasujący wtyk;
- gniazdo SMA i przewód u.FL–SMA (krawędziowe czy przepustowe nie jest rozstrzygnięte w [obudowie R02](../r02/obudowa.md); do przymiarki przepustowe z przewodem);
- koszyk ogniw Hammond BH4AAW i taśma dwustronna ≤0,3 mm, około 60 × 55 mm;
- tulejka Harwin R30-6700694 (6 mm), wkręt Bossard BN 82428 3 × 12, podkładka Essentra 1340107 (1 mm), po 6, i kilka zapasowych wkrętów do próby gwintu;
- szybka PC albo PMMA 1–1,5 mm, matowa, i pianka do stosu ekranu ([obudowa R02](../r02/obudowa.md));
- dioda alarmu Kingbright WP7113ID, 1 sztuka;
- obudowy wtyków JST XHP-5, XHP-2 i styki SXH-001T-P0.6 do wiązek przymiarki (zaciskarka, jeśli jej nie ma);
- rękawice: grube zimowe i robocze;
- 3–4 kable USB-C o różnych osłonach wtyku;
- płyta 1,5–2 mm na makietę płytki, klej, wiertło Ø3,5 mm, wiertło albo wykrojnik Ø16 i Ø20 mm, wiertło stopniowe, pilniki, wkrętak PZ1.

**Przyrządy i drobne części** (sesje 2–4)
- drugi multimetr z zakresem mA i µA: nie kupujemy (decyzja 2026-11-29);
- ładowarka USB-PD 20 V do DPS-150, jeśli obecna daje mniej;
- 5 zworek 2,54 mm do płytki testowej (np. BOOMELE C5305) albo z zapasu po L0;
- 2 przewody Dupont żeńskie z gołym końcem, około 10 cm;
- przewód USB bez VBUS albo przejściówka odcinająca VBUS (stan (c) sesji 4);
- suwmiarka, jeśli jej nie ma.

**Do prototypów, nie blokują zamówienia** (warto w tym samym zamówieniu)
- bezpiecznik T1A 5 × 20 mm (Schurter 0001.2504 albo Littelfuse 0477001), zworka Würth 60900213421, 2 × TVS SMBJ33CA (D20), 2 × kondensator Nichicon UKL1E101MPD (EXTRAS);
- części z [uruchomienia, „Do kupienia lub przygotowania”](uruchomienie.md#do-kupienia-lub-przygotowania): wtyczki JST z przewodami, tulejki ≥25 mm, antena albo obciążenie 50 Ω, kondensator ≥1000 µF/63 V;
- dwie DevKitC N8R8 v1.1 i dwa moduły Wio SX1262, jeśli prototypy nie biorą modułów z L0 (decyzja 1.2).

Licencja dokumentacji: CC-BY-4.0 według [LICENSE.md](../../LICENSE.md).
