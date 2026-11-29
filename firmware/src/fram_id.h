// SPDX-License-Identifier: MIT
// Rozpoznanie FRAM SPI 4 Mbit po odpowiedzi RDID (0x9F). Oba układy mają ten sam zestaw poleceń
// (WREN, RDSR, READ, WRITE, adres 3-bajtowy, tryb SPI 0), więc sterownik różni się tylko tym.
// Bez zależności od Arduino; sprawdzane na komputerze w tests/test_firmware_host.py.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace fram {

// RDID zwraca 4 bajty (RAMXEED) albo 9 bajtów (Infineon); czyta się 9.
constexpr size_t ID_BYTES = 9;
constexpr uint32_t SIZE = 512UL * 1024;  // 4 Mbit

// EMULATED: no chip, the image is kept in RAM (fram_ram.h); classify never returns it.
enum class Part : uint8_t { UNKNOWN, MB85RS4MT, CY15B104Q, CY15B104QN, EMULATED };

struct Id {
    uint8_t bytes[ID_BYTES];
    uint8_t status;
    Part part;  // UNKNOWN: brak układu albo inna pamięć
};

// RAMXEED/Fujitsu MB85RS4MT: producent 0x04, kod kontynuacji 0x7F, produkt 0x49 0x03
// (MB85RS4MTY: 0x49 0x0B); tablica zgodna z biblioteką Adafruit_FRAM_SPI.
// Infineon (Cypress, dawniej Ramtron) CY15B104Q: sześć kodów kontynuacji 0x7F, producent 0xC2,
// produkt 0x26 0x08 (karta 001-94240 rew. *E, tabela „Device ID”): rodzina 001 i gęstość 00110 (4 Mbit)
// w pierwszym bajcie, podkod 00, wersja 001 i bity zarezerwowane w drugim. Wersja układu
// (bity 5–3) może się zmienić, więc sprawdza się tylko rodzinę, gęstość i podkod.
// Infineon CY15B104QN (EXCELON LP, karta 002-20526, tabele 7 i 19; ten układ jest dziś w sprzedaży,
// także CY15B104QN-50SXI na płytce N1): produkt 0x2C, potem bajt podtypu, wersji, napięcia i
// częstotliwości (0x00, 0x01, 0xA1 dla 3 V). Bit 2 tego bajtu oznacza wersję 1,8 V (CY15V104QN:
// 0x04, 0x05, 0xA5), której szyna 3,3 V by uszkodziła, więc ją się odrzuca.
inline Part classify(const uint8_t id[ID_BYTES]) {
    if (id[0] == 0x04 && id[1] == 0x7F && id[2] == 0x49 && (id[3] == 0x03 || id[3] == 0x0B)) return Part::MB85RS4MT;
    for (size_t i = 0; i < 6; ++i) {
        if (id[i] != 0x7F) return Part::UNKNOWN;
    }
    if (id[6] != 0xC2) return Part::UNKNOWN;
    if (id[7] == 0x26 && (id[8] & 0xC0) == 0) return Part::CY15B104Q;
    if (id[7] == 0x2C && (id[8] & 0x04) == 0) return Part::CY15B104QN;
    return Part::UNKNOWN;
}

inline const char* partName(Part part) {
    switch (part) {
        case Part::MB85RS4MT: return "MB85RS4MT";
        case Part::CY15B104Q: return "CY15B104Q";
        case Part::CY15B104QN: return "CY15B104QN";
        case Part::EMULATED: return "emulated-psram";
        default: return "unknown";
    }
}

}  // namespace fram
