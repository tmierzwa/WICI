// SPDX-License-Identifier: MIT
// Tryb przetwornicy 3,3 V płytki v2 (U7 LTC3115-1, linia PWM_SYNC, board::CONVERTER_PWM): reguła poziomu linii.
// Burst Mode daje w najgorszym egzemplarzu około 165 mA przy ogniwach 4 V (karta rew. E s. 4 i 15), a PWM bez
// obciążenia bierze około 9 mA, więc PWM jest tylko na czas, gdy któreś źródło potrzebuje więcej prądu:
// - nadawanie radia (wzmacniacz SX1262), od przed SetTx do powrotu do spoczynku;
// - dźwięk brzęczyka BZ1, który przez szynę 5 V panelu (U2 MCP1640) bierze z 3,3 V średnio około 70 mA, razem
//   z pracującym MCU i radiem około 190 mA (przegląd 2026-11-29); alarm słabych ogniw brzmi przy najmniejszym
//   zapasie.
// Źródła nie wyłączają sobie PWM: linia jest wysoka, gdy którekolwiek go potrzebuje, niska (Burst Mode), gdy
// żadne. Tryby PWM i BURST (polecenie CONVERTER, do pomiarów) wymuszają poziom niezależnie od źródeł.
// Dźwięk z czasem trwania gra sam (tone() na ESP32: zadanie z kolejką, kolejny dźwięk i noTone() czekają na koniec
// bieżącego), więc potrzeba brzęczyka ma termin końca: koniec ostatniego dźwięku w kolejce plus SOUND_MARGIN_MS
// na opóźnienie startu zadania. Pin ustawia sterownik SX1262 (sx1262_link.h); tu jest tylko reguła.
// Bez zależności od Arduino; sprawdzany na komputerze (tests/test_firmware_host.py).
#pragma once

#include <stdint.h>

namespace converter {

// AUTO: PWM na czas nadawania i dźwięku; PWM i BURST na stałe.
enum class Mode : uint8_t { AUTO, PWM, BURST };
const char* modeName(Mode mode);
bool parseMode(const char* word, Mode& mode);  // "auto", "pwm", "burst"

constexpr uint32_t NEVER = 0xFFFFFFFFu;
constexpr uint32_t SOUND_MARGIN_MS = 20;

class Supply {
public:
    void setMode(Mode mode) { mode_ = mode; }
    Mode mode() const { return mode_; }
    void transmit(bool on) { transmitting_ = on; }
    // Dźwięk ms (tone z czasem trwania) w chwili now; ms = 0 (noTone) kończy potrzebę razem z bieżącym dźwiękiem.
    void sound(uint32_t now, uint32_t ms);
    // Termin dźwięku minął: koniec potrzeby brzęczyka; true, gdy poziom linii mógł się zmienić.
    bool expire(uint32_t now);
    bool sounding() const { return sounding_; }
    uint32_t untilMs(uint32_t now) const;  // do końca potrzeby brzęczyka, NEVER bez dźwięku
    bool pwm() const { return mode_ == Mode::PWM || (mode_ == Mode::AUTO && (transmitting_ || sounding_)); }

private:
    Mode mode_ = Mode::AUTO;
    bool transmitting_ = false;
    bool sounding_ = false;
    uint32_t soundEndMs_ = 0;  // koniec ostatniego dźwięku w kolejce, bez zapasu
};

}  // namespace converter
