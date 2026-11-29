// SPDX-License-Identifier: MIT
// Układ radiowy stanowiska w programie stacji (main.cpp): sterownik układu, sterownik łącza dla
// measure::Bench, start z konfiguracją P1 i polecenia diagnostyczne zależne od układu (RADIO,
// RESET, CONFIG, VERIFY, FREQ, RSSI, STATE, REG, IDLE; CC1120: CAL; S2-LP: SDN, REGW; SX1262: REGW,
// SLEEP). Wykonania: radio_console_cc1120.cpp (stanowisko A), radio_console_s2lp.cpp (stanowisko B)
// i radio_console_sx1262.cpp (stacja L0, profil LoRa zamiast P1; "tablica P1" niżej to wtedy profil LoRa).
#pragma once

#include <Arduino.h>

#include "measure.h"
#include "radio_link.h"

namespace radiocon {

extern const char* const NAME;     // pole "radio" w INFO: "CC1120", "S2LP" albo "SX1262"
extern const char* const PROFILE;  // pole "profile" w INFO: "P1" albo "LoRa"
extern const int8_t TX_POWER_DBM;
// Pola profilu w INFO, każde z przecinkiem na końcu (P1: carrier_hz, symbol_rate, deviation_hz,
// rx_filter_hz z tablicy rejestrów układu; LoRa: carrier_hz, bw_hz, sf, cr, preamble, sync_word).
void printProfile();

radiolink::Driver& link();
void attach(measure::Bench& bench);  // przed begin(): STOP pomiarów i FOFF po ponownej konfiguracji

void begin();  // piny układu (przed platform::beginBus)
// Reset, identyfikacja i zapis tablicy P1 (CC1120: z kalibracją syntezera).
void start();
bool ok();    // układ odpowiada właściwym numerem części
bool p1Ok();  // tablica P1 zapisana i zweryfikowana (CC1120: także skalibrowany syntezer)
// Kontrola sprawności w pracy (main.cpp co CHECK_MS, gdy łącze nie nadaje): numer części i słowo
// synchronizacji P1, które po resecie albo zaniku zasilania układu wraca do wartości domyślnej.
// Układ, który stracił konfigurację P1, dostaje ją od nowa (true: odbiór trzeba wznowić); układ,
// który nie odpowiada, jest niesprawny do następnej udanej kontroli. Brak ruchu nie jest awarią.
// Stacja L0 (SX1262): cała kontrola pod blokadą operacji radia; czekanie na blokadę ponad limit pętli albo
// nowe przekroczenia platform::radioLockTimeouts() od poprzedniej kontroli to układ niesprawny do następnej
// udanej kontroli (radio_awaria). Kontrola nie przerywa odbioru, chyba że trzeba skonfigurować układ od nowa;
// przy uzbrojonym odbiorze stosu (setRxArmed) układ poza trybem RX też daje true (odbiór wraca).
constexpr uint32_t CHECK_MS = 10000;
bool check();

// Odbiór w tle (plan interfejsu LoRa, L6). Stacja L0: zadanie odbioru na rdzeniu 0 (sx1262_link.h, taskCycle)
// z pierścieniem ramek; układy P1 (stanowiska A i B) go nie mają: startRxTask() nic nie robi, rxStalled()
// zawsze false, rxTaskInfo() puste.
void startRxTask();        // po start(), przed odbiorem stosu
// Lekkie uśpienie (mcu_sleep::Hooks, wołane pod blokadą radia): ramka czeka w pierścieniu na pętlę (bez
// uśpienia) i powrót z uśpienia (sx1262_link.h, LinkDriver::resumed). Układy P1: false i nic.
bool rxPending();
void resumed(uint32_t nowMs);
#if defined(WICI_V2)
// Przetwornica 3,3 V w PWM na czas dźwięku brzęczyka (converter.h, tylko płytka v2): sound przed tone() (ms = 0
// przy noTone), pollSound w każdym obiegu pętli kończy potrzebę po terminie, soundUntilMs to termin dla planu
// czuwania (converter::NEVER bez dźwięku).
void sound(uint32_t nowMs, uint32_t ms);
void pollSound(uint32_t nowMs);
uint32_t soundUntilMs(uint32_t nowMs);
#endif
// Odbiór stosu uzbrojony (rxArmed): pętla ustala go w każdym obiegu przed kontrolą radia (Bench::stackRxArmed
// i stos pracuje; polecenia diagnostyczne, tryb przygotowania i halt go kasują). Steruje tylko alarmem
// i kontrolą trybu; zadanie odbioru obsługuje układ zawsze, gdy sterownik jest w odbiorze.
void setRxArmed(bool armed);
// Zadanie odbioru stoi (rxwatch::Watch): przy uzbrojonym odbiorze, poza nadawaniem, licznik obiegów albo
// ostatnia obsługa układu stoi 10 s. Wołać w każdym obiegu pętli; daje radio_awaria.
bool rxStalled(bool transmitting, uint32_t nowMs);
struct RxTaskInfo {
    bool running = false;       // zadanie pracuje, pollRx czyta pierścień
    bool armed = false;         // rxArmed
    uint32_t loops = 0;         // obiegi zadania (rx_task_loops)
    uint32_t serviceMaxUs = 0;  // najdłuższa obsługa układu pod blokadą (rx_service_max_ms)
    int32_t stackFree = -1;     // zapas stosu zadania w bajtach (RNS: rx_stack_free)
    uint32_t lockMisses = 0;    // transakcje z układem bez blokady (WICI_RADIO_LOCK_CHECK)
    uint32_t modeLost = 0;      // kontrola trybu: układ poza RX przy uzbrojonym odbiorze
};
RxTaskInfo rxTaskInfo();

// Wpis tablicy rejestrów o nazwie name albo nullptr.
template <typename Register>
const Register* findRegister(const Register* table, size_t count, const char* name) {
    for (size_t i = 0; i < count; ++i) if (!strcmp(table[i].name, name)) return &table[i];
    return nullptr;
}
constexpr size_t SYNC_REGISTERS = 4;   // SYNC3..SYNC0, kolejne wpisy tablicy P1

void report();       // raport po otwarciu portu diagnostyki: RADIO, VERIFY, FREQ
void printState();   // stan układu (STATE; także po RX, STOP i IDLE)
// Polecenia układu; false, gdy polecenie nie należy do układu.
bool handle(const char* cmd, char* words[], size_t n);
const char* helpCommands();  // lista do HELP, z przecinkiem na początku

}  // namespace radiocon
