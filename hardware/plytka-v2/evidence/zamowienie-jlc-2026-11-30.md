# Zamówienie prototypów v2 w JLC, 2026-11-30

Zamówienie według [przed-zamowieniem.md, sesja 8](../przed-zamowieniem.md#sesja-8-dzień-zamówienia-w-jlc-115-h). Zamawiał właściciel, ustawienia formularza i podgląd rozmieszczenia sprawdzała krok po kroku sesja Claude Code na zrzutach ekranu.

- Numer zamówienia JLC: W2026113018188149.
- Data zamówienia i opłacenia: 2026-11-30.
- Kwota całego zamówienia (płytki, części, montaż, wysyłka): 420,88 USD.
- Czas wykonania według formularza: płytki 3 dni, montaż 5–6 dni.

## Pliki

Z `main` w commicie 3f23ac69 (PR 206); od tego commita `fabrication/` się nie zmienił.

| Plik | SHA-256 |
|---|---|
| `fabrication/plytka-v2-gerber.zip` | `6adb51f94b15887068798b1a58479950b88bceff9de2b9c5dcdb279c76e63d39` |
| `fabrication/jlc-bom.csv` | `b531723174adcf863a9f80761e0a1bebf5f5340ec40f694e1681935c677f8b2b` |
| `fabrication/jlc-cpl.csv` | `236b6afdd0cdc7e7aa8a02744b450b140af3ca6b978794b879ee49e6e56cb1d9` |

Sumy policzone na plikach z repozytorium; sum plików wgranych do JLC nie zapisano osobno.

## Ustawienia

Z podsumowania zamówienia w formularzu JLC.

- **Płytka:** FR-4 TG135, 4 warstwy, 1,6 mm, 200 × 134,5 mm, 5 sztuk, jeden projekt, pojedyncze płytki. Stackup bez wymagań, miedź zewnętrzna 1 oz, wewnętrzna 0,5 oz. Maska zielona, sitodruk biały (ink-jet). ENIG 1 U", przelotki Plugged, min. przelotka 0,3 mm (0,4/0,45 mm), tolerancja obrysu ±0,2 mm. Remove Mark, test flying probe pełny, Confirm Production File: Yes, IPC Class 2.
- **Montaż:** Standard, obie strony, 2 sztuki. Ramki dodane przez JLC, z uwagą o krótkich krawędziach; Depanel: Yes. Confirm Parts Placement: Yes. Board Cleaning: No, Conformal Coating: No, Bake Components: No, Photo Confirmation: No. Pasta High temp. Flying Probe Test montażu, Function test, Nitrogen: No. Shortage Preference: Require Full Quantity. Czas montażu 5–6 dni.
- **Assembly remark:** tekst z listy sesji 8 (ramki na krótkich krawędziach z powodu J4, mostki z dala od C38, R38, R70, D20 bez montażu, części przewlekane osadzone do płytki).
- **Pytanie JLC (2026-12-01):** JLC odradziło ramki na krótkich krawędziach (ryzyko zakleszczenia płytki w linii montażu) i zaproponowało ramki na długich krawędziach. Odpowiedź: zgoda, z wycięciem w dolnej ramce przy J4, mostkami z dala od J4, R38, R70, C38 i BZ1 oraz prośbą o rysunek panelu do zatwierdzenia. Lista sesji 8 w `przed-zamowieniem.md` ma już tę wersję.

## Podgląd rozmieszczenia

Zrzuty obu stron sprawdzone przed opłaceniem, każda część z biegunowością porównana z położeniem padów w `cad/plytka-v2.kicad_pcb`:

- pin 1 przy znaczniku na sitodruku: U1, U5, U6, U7, Q3, Q13 i pozostałe tranzystory SOT-23, D6 i D11 (SOT-23), J7;
- pasek katody i znacznik JLC po stronie pinu 1 (katody): D2, D5, D7, D8, D9, D10, D12, D13, D14, D15, D16, D17, D21;
- dwukierunkowe, bez biegunowości: D4 (SMBJ33CA), D18, D19 (TPD1E10B09);
- D1: ścięcie (katoda) przy padzie GND; C50 (spód): „+” na padzie VSYS; BZ1: „⊕” na BZ_P;
- zaciski F1A i F1B lustrzane; J4 otworem na zewnątrz krawędzi; L1 i L2 na swoich padach; D20 bez części, jak zamierzono.

Bez rozbieżności.

## Nie zapisano

Stanów magazynowych części z dnia zamówienia nie odczytano do zapisu. Formularz przyjął wszystkie linie przy „Require Full Quantity”.
