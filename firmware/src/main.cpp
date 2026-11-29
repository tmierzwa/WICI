// SPDX-License-Identifier: MIT
// WICI, stanowiska deweloperskie A i B oraz stacja pilotażowa L0: oprogramowanie stacji ze stosem
// Reticulum (bez LXMF).
// Zakres: USB z dwoma interfejsami CDC (diagnostyka z poleceniami tekstowymi i dane z protokołem
// laptop–stacja "usb":2 nad rejestrem, skrzynką, pierścieniem zdarzeń i konfiguracją w FRAM, usbproto.h),
// identyfikacja radia i FRAM przez SPI, konfiguracja rejestrów profilu P1 z weryfikacją odczytu,
// polecenia pomiarowe TXCW, TXPKT, RXPER, FOFF w trybie przygotowania, dziennik w FRAM (dług
// ciszy, licznik czasu pracy, zdarzenia), generator stacji HMAC-DRBG (drbg.h), łącze P1 (odbiór i składanie
// datagramów, nadawanie z CCA, odroczeniem i długiem ciszy), stos Reticulum (port microReticulum,
// rns_node.h) z interfejsem P1 nad łączem, tożsamością i tablicami w FRAM, warstwa aplikacji nad
// stosem (rejestr zgłoszeń, wysyłka, ponowienia, decyzje odbiorcy, station.h), ekran Sharp
// z EXTCOMIN z licznika MCU i przyciski jako menu stacji (kreator zgłoszenia, WIADOMOŚCI, TEST,
// STAN, USŁUGI, alarmy, pytania poleceń USB), panel płytki N1 (przełącznik CISZA, przycisk
// przygotowania, dioda alarmu, brzęczyk, VTEST). Konfiguracja węzła stanowiska (rola `wezel`):
// poza trybem przygotowania interfejs danych przenosi pakiety Reticulum do komputera stanowiska
// w ramkach KISS (rns_node.h, kiss.h), a ekran pokazuje kontakt z komputerem.
// Wykonania: bench-a (nRF52840-DK + CC1120EM na przewodach), bench-n1 (to samo na płytce N1),
// bench-b (ESP32-S3-DevKitC-1 + X-NUCLEO-S2868A2 z S2-LP na N1), l0 (ESP32-S3-DevKitC-1 + Wio-SX1262
// na N1, profil LoRa: polecenia pomiarowe bez łącza P1, README, "Stacja L0"), xiao (Seeed XIAO ESP32-S3 +
// Wio-SX1262 bez ekranu, przycisków i FRAM: obraz FRAM w PSRAM, README, "Zestaw XIAO"). Zależne od MCU części są
// w platform_*.cpp, zależne od układu radiowego w radio_console_*.cpp i *_link.cpp.
#include <Arduino.h>
#include <SPI.h>
#include <new>
#if defined(ARDUINO_ARCH_NRF52)
#include <Adafruit_TinyUSB.h>
#elif defined(ARDUINO_ARCH_ESP32)
#include <USB.h>
#endif

#include "annunciator.h"
#include "board.h"
#include "cmdargs.h"
#include "console.h"
#include "cells.h"
#include "power.h"
#include "shutdown.h"
#if defined(WICI_RNS_CORE)
#include "core_selftest.h"
#include "identity.h"
#endif
#include "drbg.h"
#include "envelope_counter.h"
#if defined(WICI_FRAM_PSRAM)
#include <esp_cache.h>
#include "fram_ram.h"
#else
#include "fram.h"
#endif
#include "framfs.h"
#include "hexstr.h"
#include "journal.h"
#include "migration_state.h"
#include "migration_crypto.h"
#include "migration_image.h"
#include "migration_package.h"
#include "kiss.h"
#include "jsonprint.h"
#include "measure.h"
#include "p1_registers.h"
#include "p1frame.h"
#include "platform.h"
#include "radio_console.h"
#include "rns_announce.h"
#include "rns_node.h"
#include "sha2.h"
#if !defined(WICI_HEADLESS)
#include "sharp.h"
#endif
#include "standby.h"
#include "station.h"
#include "store.h"
#include "ui.h"
#include "usbproto.h"
#include "wici_gateway.h"
#include "wici_hop_auth.h"
#include "wici_airtime.h"
#include "wici_radio.h"
#include "wici_beacon.h"
#include "beacon_check.h"

#ifndef WICI_FW_VERSION
#define WICI_FW_VERSION "bench-a-dev"
#endif

namespace {

#if defined(WICI_BENCH_A)
constexpr const char* BOARD_NAME = "wires";
#else
constexpr const char* BOARD_NAME = board::NAME;
#endif
#if defined(WICI_XIAO)
constexpr const char* BENCH = "XIAO";
#elif defined(WICI_V2)
constexpr const char* BENCH = "V2";
#elif defined(WICI_L0)
constexpr const char* BENCH = "L0";
#elif defined(WICI_BENCH_B)
constexpr const char* BENCH = "B";
#else
constexpr const char* BENCH = "A";
#endif

#if defined(WICI_FRAM_PSRAM)
// Write-back of the PSRAM cache after every write: a software restart keeps PSRAM, not the cache.
void psramSync(const void* data, size_t count) {
    esp_cache_msync(const_cast<void*>(data), count, ESP_CACHE_MSYNC_FLAG_DIR_C2M | ESP_CACHE_MSYNC_FLAG_UNALIGNED);
}
fram::RamMemory memory(psramSync);
#else
fram::Memory memory(platform::bus(), board::FRAM_CS, board::FRAM_SPI_HZ);
#endif
journal::Journal stationJournal(memory);
migration_state::Barrier migrationBarrier(memory);
migration_package::Exporter migrationExporter(memory);
migration_package::Importer migrationImporter(memory, migrationBarrier);
static_assert(migration_package::SIZE == usbproto::MIGRATION_PACKAGE_BYTES, "USB migration size matches package");
measure::Bench bench(radiocon::link(), board::BTN_OK, board::LED_HEARTBEAT);
#if defined(WICI_HEADLESS)
// No display: the screen model still runs (SCREEN, KEY, questions of USB commands).
#elif defined(WICI_BOARD_N1)
sharp::Display display(platform::bus(), board::DISPLAY_CS, board::DISPLAY_EXTCOMIN, board::DISPLAY_SPI_HZ);
#else
sharp::Display display(platform::bus(), board::DISPLAY_CS, board::DISPLAY_EXTCOMIN);
#endif
// Generator stacji (drbg.h): ziarno ze sprzętowego źródła entropii przy starcie (platform::entropy).
drbg::Drbg generator;
bool entropyHealthy = false;   // odczyt ziarna przeszedł test zdrowia (drbg::healthy); bez tego bez nowej tożsamości
bool entropyTimeout = false;   // źródło entropii nie odpowiedziało w ograniczonym czasie (platform::entropy)
// Stan stosu w INFO (`rns_state`): not_started, unavailable (FRAM, dziennik albo magazyn), entropy_failed (bez
// zdrowego ziarna dla nowej tożsamości), selftest_failed (samotest rdzenia), identity_lost, start_failed,
// running, halted (ZNISZCZ DANE). Wszystkie poza running i halted mają też wpis w dzienniku i dają alarm
// brak_lacznosci; beginStack() w setup() ustawia stan przed pierwszym obiegiem, więc not_started w pracy
// nie występuje.
enum class StackState : uint8_t {
    NOT_STARTED, UNAVAILABLE, ENTROPY_FAILED, SELFTEST_FAILED, IDENTITY_LOST, START_FAILED, RUNNING, HALTED
};
constexpr const char* STACK_STATE_NAMES[] = {"not_started", "unavailable", "entropy_failed", "selftest_failed",
                                             "identity_lost", "start_failed", "running", "halted"};
static_assert(sizeof(STACK_STATE_NAMES) / sizeof(STACK_STATE_NAMES[0]) == static_cast<size_t>(StackState::HALTED) + 1,
              "nazwa każdego stanu stosu");
StackState stackState = StackState::NOT_STARTED;
// Stos sieciowy nie działa, choć powinien (alarm brak_lacznosci, oprogramowanie.md, ekran główny).
bool stackFault() { return stackState != StackState::RUNNING && stackState != StackState::HALTED; }
void stationRandom(uint8_t* out, size_t count) {
    // Ziarno powstaje pierwsze w stationSetup(); odmowa to błąd programu: restart zamiast bajtów spoza generatora.
    if (!generator.generate(out, count)) platform::reboot();
}
#if defined(WICI_L0) || defined(WICI_V2) || defined(WICI_XIAO)
constexpr const char* RADIO_PROFILE = "lora-sf7";  // profil radiowy stacji L0 (`radio.profile` w configure, usb-protocol.md)
#else
constexpr const char* RADIO_PROFILE = "p1";   // profil radiowy stanowisk A i B (`radio.profile` w configure, usb-protocol.md)
#endif
store::Store stationStore(memory, stationJournal, stationRandom, RADIO_PROFILE);
// Drugi interfejs CDC: dane (protokół laptop–stacja); Serial = diagnostyka.
#if defined(ARDUINO_ARCH_NRF52)
Adafruit_USBD_CDC SerialData;
#else
USBCDC SerialData(1);  // interfejs dopisany do deskryptora przed USB.begin() rdzenia
#endif
bool storeOk = false;
bool destroyed = false;   // po ZNISZCZ DANE do restartu: bez zapisu zegara i ustawień ekranu
bool dataWas = false;
ui::Model screenModel;
ui::Lines shown;                 // wiersze wysłane na ekran
bool buttonWas[4] = {};          // stan przycisków po eliminacji drgań (zbocze = naciśnięcie)
bool buttonSample[4] = {};       // ostatnia próbka przycisków
uint32_t buttonPollMs = 0;
constexpr uint32_t BUTTON_POLL_MS = 10;   // odpytywanie przycisków (drgania styków)
constexpr uint32_t SCREEN_POLL_MS = 200;  // odświeżanie ekranu po zmianie treści
constexpr uint32_t APP_POLL_MS = 100;     // przegląd kolejki nadawczej
constexpr uint32_t WDT_TIMEOUT_S = 60;    // watchdog: dłużej niż potwierdzenie przyciskiem (30 s)
char stationName[12];            // WICI-xxxxxx ze skrótu tożsamości (bez stosu: z identyfikatora układu, platform::chipId)

// Pamięć niezerowana przy starcie: po restarcie programowym albo przez watchdog zostaje język
// i ekran, więc stacja wraca tam, gdzie była; po włączeniu zasilania słowa są przypadkowe.
struct Retained {
    uint32_t magic;
    uint32_t check;
    uint8_t lang;
    uint8_t screen;
    uint32_t prepResume;   // PREP_RESUME: restart po configure w trybie przygotowania, tryb wraca po starcie
};
constexpr uint32_t RETAINED_MAGIC = 0x57494349;  // "WICI"
constexpr uint32_t PREP_RESUME = 0x50524550;     // "PREP"
PLATFORM_NOINIT Retained retained;

bool framOk = false;
bool journalOk = false;
uint32_t counterBaseS = 0;   // licznik czasu pracy z dziennika przy starcie (już z przeskokiem 60 s)
uint32_t skipS = 0;          // suma przeskoków restartów S: czas dla obsługi = licznik − S
uint32_t journalResets = 0;  // brak poprawnego rekordu długu przy starcie
constexpr uint32_t CLOCK_WRITE_MS = 60000;  // zapis zegara co 60 s (oprogramowanie.md, "Czas")
char line[1400];  // P1TX przyjmuje do 600 B datagramu zapisanego szesnastkowo
size_t lineLength = 0;

const int16_t buttons[] = {board::BTN_UP, board::BTN_DOWN, board::BTN_OK, board::BTN_BACK};   // -1: no button
const char* const buttonNames[] = {"up", "down", "ok", "back"};
const int16_t leds[] = {board::LED_HEARTBEAT, board::LED_RADIO, board::LED_FRAM, board::LED_USB};

// Diody DK aktywne stanem niskim; -1: płytka bez diody (stanowisko B).
void ledWrite(int16_t pin, bool on);

// Zapis dziennika nie powiódł się: dziennik wyłączony (LED3 gaśnie); zegar, ustawienia, tryb przygotowania.
void journalFailed() {
    journalOk = false;
    ledWrite(board::LED_FRAM, false);
}

void ledWrite(int16_t pin, bool on) {
    if (pin >= 0) digitalWrite(static_cast<uint8_t>(pin), on ? LOW : HIGH);
}

bool pressed(int16_t pin) { return pin >= 0 && digitalRead(static_cast<uint8_t>(pin)) == LOW; }

using cmdargs::boolName;

// Licznik czasu pracy (oprogramowanie.md, "Czas"): z dziennika plus czas od startu z 64-bitowego
// licznika platformy (millis() zawija się po około 49 dniach), więc nie cofa się także po restarcie.
// Czas dla obsługi (rekordy magazynu, `at` zdarzeń) = licznik − S.
uint32_t counterS() { return counterBaseS + static_cast<uint32_t>(platform::uptimeMs() / 1000); }
uint32_t serviceS() { return counterS() - skipS; }
uint32_t startServiceS = 0;  // czas dla obsługi przy tym starcie (kontakt sprzed startu = dolne oszacowanie)
void updateScreen(bool force);
void screenChanged();
void setStationName();
void wipeStack();
void freezeMigration();
// Przeniesienie stacji w toku (bariera w stanie innym niż none): magazyn i dziennik celowo zamknięte.
// Uszkodzona bariera (ready() = false) to nadal awaria pamięci: naprawia ją tylko ZNISZCZ DANE.
bool migrationFrozen() { return migrationBarrier.ready() && !migrationBarrier.permitsTransmit(); }
void restartSoon(const char* why);

// Usługi stacji dla protokołu USB.
struct BenchHost : usbproto::Host {
    bool prep() override { return bench.prep; }
    bool silenceSwitch() override;
    void randomBytes(uint8_t* out, size_t count) override { stationRandom(out, count); }
    void log(const char* text) override { bench.log(text); }
    bool identity(uint8_t key[64], uint8_t lxmf[store::HASH]) override;
    const char* stationName() override;
    const char* version() override { return WICI_FW_VERSION; }
    uint32_t counterS() override { return ::counterS(); }
    bool contactBeforeStart() override { return stationStore.meta().contactS < startServiceS; }
    void power(char* out, size_t size) override;
    void diag(char* out, size_t size) override;
    void migration(char* phase, size_t phaseSize, char* mid, size_t midSize) override {
        const char* name = "corrupt";
        if (migrationBarrier.ready()) {
            switch (migrationBarrier.record().phase) {
                case migration_state::Phase::NONE: name = "none"; break;
                case migration_state::Phase::RECEIVING: name = "receiving"; break;
                case migration_state::Phase::EXPORT: name = "export"; break;
                case migration_state::Phase::IMPORTING: name = "importing"; break;
                case migration_state::Phase::IMPORTED: name = "imported"; break;
                case migration_state::Phase::RETIRED: name = "retired"; break;
                case migration_state::Phase::ABORTED: name = "aborted"; break;
            }
        }
        if (phaseSize) snprintf(phase, phaseSize, "%s", name);
        if (midSize) mid[0] = '\0';
        if (migrationBarrier.ready() && migrationBarrier.record().phase != migration_state::Phase::NONE && midSize >= 33)
            hexstr::encode(migrationBarrier.record().mid, 16, mid);
    }
    void migrationDetails(char* eph, size_t ephSize, char* package, size_t packageSize) override;
    void migrationConfirmation(char* confirm, size_t size) override;
    bool migrationReceiveKey(uint8_t mid[16], uint8_t publicKey[32], uint8_t fingerprint[8]) override;
    bool migrationExport(const uint8_t mid[16], const uint8_t targetKey[32], uint8_t sha[32]) override;
    bool migrationExportRead(uint32_t offset, uint8_t* out, size_t length) override {
        return migrationBarrier.ready() && migrationBarrier.record().phase == migration_state::Phase::EXPORT &&
               migrationExporter.read(offset, out, length);
    }
    bool migrationImportBegin(const uint8_t mid[16], const uint8_t sha[32]) override;
    bool migrationImportPart(uint32_t offset, const uint8_t* data, size_t length, uint32_t& next) override;
    bool migrationImportCommit(uint8_t confirm[32]) override;
    bool migrationRetire(const uint8_t mid[16], const uint8_t imported[32], uint8_t retired[32], const char*& reason) override;
    bool migrationActivate(const uint8_t mid[16], const uint8_t* retired, bool& duplicate,
                           const char*& reason) override;
    bool migrationAbortTarget(const uint8_t mid[16], const uint8_t* eph, uint8_t confirm[32],
                              bool& hasConfirm, bool& duplicate, const char*& reason) override;
    bool migrationAbortSource(const uint8_t mid[16], const uint8_t* confirm, bool& duplicate,
                              const char*& reason) override;
    bool announce() override;
    bool destroy() override;
    void configChanged(bool roleChanged) override;
    void confirmBegin(usbproto::Question question, const char* detail) override;
    usbproto::Confirm confirmPoll() override;
    void confirmEnd() override;
    void showCard(const char* fingerprint) override;
    void showMigrationFingerprint(const char* fingerprint) override {
        screenModel.ask(ui::Question::MIGRATION_TARGET, fingerprint);
        screenChanged();
    }
};
BenchHost host;


// Układ radiowy odpowiada, a tablica P1 jest zapisana i zweryfikowana (wiersz 1 ekranu, LED2, radio_awaria).
bool radioWorks() { return radiocon::ok() && radiocon::p1Ok(); }

// Radio służy stacji: działa i nie jest zajęte trybem EMC. Tryb EMC zatrzymuje nadawanie stosu, więc
// stacja daje radio_awaria (wiersz 1, ekran alarmu): stacja, której po badaniach nie wyłączono trybu,
// nie wyjdzie w teren jako sprawna (firmware/README.md, tryb pracy do badań EMC).
bool radioServes() { return radioWorks() && !bench.emcActive(); }

// Łącze stanowiska pod interfejsem radiowym stosu (P1 albo LoRa w ramkach RNode, Driver::framing):
// datagram z kolejki interfejsu idzie przez Bench (dług ciszy, CCA, odroczenia, ramki); w ciszy
// radiowej kolejka czeka. Radio służy stacji i łącze jest w odbiorze.
bool radioListening() { return radioServes() && bench.receiving(); }

// Alarm radio_awaria (oprogramowanie.md, ekran główny): radio nie służy stacji albo odbiór w tle stoi
// (stacja L0: zadanie odbioru bez postępu przez 10 s przy uzbrojonym odbiorze stosu, radiocon::rxStalled).
// Druga przyczyna, ten sam alarm (R3-43): radio działa, ale datagram do nadania przez JAM_ALARM_MS nie znalazł
// wolnej przerwy (zagłuszanie kanału, Bench::channelJammed); ekran mówi kanal_zagluszony. Także root.
bool rxStalled = false;
bool radioHardwareFault() { return !radioServes() || rxStalled; }
bool channelJammed() { return !radioHardwareFault() && bench.channelJammed(); }
bool radioFault() { return radioHardwareFault() || bench.channelJammed(); }

// Gotowość radiowa (plan interfejsu LoRa, L6): czas od startu do uzbrojenia odbioru stosu, -1 przed nim;
// odbiór startuje przed ekranem. Najdłuższy obieg pętli od startu (loop_max_ms).
int32_t rxReadyMs = -1;
uint32_t loopMaxMs = 0;
const char* linkName() {
    return radiolink::framingName(bench.linkFraming());
}

struct BenchRadio : rnsnode::Radio {
    bool ready() override { return radioListening() && !bench.busy() && (!bench.silence || bench.silenceException); }
    bool transmit(const uint8_t* data, size_t length) override { return bench.linkSend(data, length, true) == nullptr; }
    uint32_t debtMs() override { return bench.debtRemainingMs(); }
    const p1iface::LinkTiming& timing() override {
        return p1iface::timingFor(bench.linkFraming());
    }
};
BenchRadio benchRadio;
bool rnsOk = false;               // stos uruchomiony (FRAM i dziennik działają)
bool wiciActive = false;
wici_airtime::Budget wiciBudget(memory);
wici_hop_auth::Auth wiciHopAuth;
alignas(wici_radio::Shelter) uint8_t wiciShelterSpace[sizeof(wici_radio::Shelter)];
alignas(wici_gateway::Root) uint8_t wiciRootSpace[sizeof(wici_gateway::Root)];
wici_radio::Shelter* wiciShelter = nullptr;
wici_gateway::Root* wiciRoot = nullptr;
kiss::Port wiciUsb;
uint32_t wiciHandle = 0;
uint32_t wiciNextBeaconMs = 0;
uint32_t wiciLastBeaconMs = 0;
uint16_t wiciAdvertisedParent = 0, wiciAdvertisedRank = 0xFFFF;
uint16_t wiciScheduledParent = 0, wiciScheduledRank = 0xFFFF;  // zmiana, dla której BEACON już ma termin
uint8_t wiciBeacons = 0;
bool numberedConfigured() { return storeOk && stationStore.config().network.id != 0; }
bool wiciReady();
struct WiciAir : wici_link::Air {
    // Cisza (poza zgłoszeniem z wyjątku), zajęte radio albo tor radia poza pracą: żadna ramka DATA ani BEACON.
    static bool radioOpen(wici_link::TxClass traffic) {
        const bool exception = traffic == wici_link::TxClass::OWN && bench.silenceException &&
                               wiciShelter && wiciShelter->exceptionTx();
        return !(bench.silence && !exception) && !bench.busy() && radioServes();
    }
    bool accepts(wici_link::TxClass traffic, size_t radioLength) override {
        return radioOpen(traffic) &&
               (traffic == wici_link::TxClass::OWN ||
                wiciBudget.allows(traffic == wici_link::TxClass::BEACON, lora::frameAirMs(radioLength), counterS(),
                                  traffic == wici_link::TxClass::CONTENDED_K2));
    }
    // Every WICI frame leaves through the pairwise tag; unicast without a key for its neighbor is refused.
    bool sendData(const uint8_t* wire, size_t length, wici_link::TxClass traffic) override {
        if (!radioOpen(traffic) || !wire || length < wici_link::HEADER + wici_link::TAG) return false;
        const bool beacon = traffic == wici_link::TxClass::BEACON;
        const auto type = static_cast<wici_link::Type>((wire[0] >> 3) & 7);
        if (type != (beacon ? wici_link::Type::BEACON : wici_link::Type::DATA)) return false;
        uint8_t radio[wici_link::MAX_FRAME];
        const size_t radioLength = wiciHopAuth.seal(wire, length, radio, sizeof(radio));
        // Transit and BEACON airtime is charged durably before the radio may start (K0 is not pooled).
        if (!radioLength || (traffic != wici_link::TxClass::OWN &&
                             !wiciBudget.reserve(beacon, lora::frameAirMs(radioLength), counterS(),
                                                 traffic == wici_link::TxClass::CONTENDED_K2))) return false;
        return bench.linkSend(radio, radioLength, true) == nullptr;
    }
    bool sendHack(const uint8_t* wire, size_t length, uint32_t receivedMs) override {
        uint8_t radio[wici_link::MAX_FRAME];
        const size_t radioLength = wiciHopAuth.seal(wire, length, radio, sizeof(radio));
        return radioLength && bench.linkSendHack(radio, radioLength, receivedMs);
    }
} wiciAir;
rnsannounce::Policy announcePolicy;
// Węzeł stanowiska: stos z interfejsem USB (od startu stosu; zmiana roli działa po restarcie).
// Poza trybem przygotowania interfejs danych przenosi ramki KISS, nie protokół laptop–stacja.
bool nodeRole() { return rnsOk && rnsnode::node(); }
bool kissMode() { return nodeRole() && !bench.prep && (!numberedConfigured() || wiciActive); }
uint32_t rebootAtMs = 0;          // restart po zmianie roli (0 = brak)
bool computerHeard = false;       // pakiet od komputera stanowiska od startu
uint32_t computerAtS = 0;         // czas pracy przy ostatnim pakiecie od komputera
uint32_t computerPackets = 0;

// Przełącznik CISZA na stacji (na stanowisku bez przełącznika: polecenie SILENCE); ma pierwszeństwo
// przed ciszą z panelu (meta) i wyklucza wyjątek dla pojedynczego zgłoszenia.
bool switchSilence = false;
bool silenceAny() { return switchSilence || (storeOk && stationStore.meta().silence); }

// Usługi warstwy aplikacji: pakiety przez stos Reticulum i interfejs P1.
struct BenchServices : station::Services {
    bool silence() override { return silenceAny(); }
    bool silenceSwitch() override { return switchSilence; }
    bool radioReady() override {
        return numberedConfigured() ? wiciActive && wiciShelter && radioListening() :
                                      rnsOk && radioListening() && rnsnode::online();
    }
    bool busy() override { return numberedConfigured() ? wiciShelter && wiciShelter->ownBusy() : rnsnode::queueFull(); }
    uint32_t send(const uint8_t to[store::HASH], const uint8_t* data, size_t length, uint32_t timeoutS) override {
        return rnsnode::send(to, data, length, timeoutS);
    }
    bool sendReady(const uint8_t to[store::HASH]) override { return rnsnode::sendReady(to); }
    // Łącze w ogóle może nieść zgłoszenie; własna ramka w drodze to busy(), nie brak gotowości.
    bool numberedReady(uint16_t network, uint16_t recipient) override {
        return wiciActive && wiciShelter && wiciReady() && radioListening() &&
               stationStore.config().network.id == network &&
               (recipient == stationStore.config().receivers[0].number ||
                recipient == stationStore.config().receivers[1].number) &&
               wiciShelter->routes().parent() != 0;
    }
    uint32_t sendNumbered(uint16_t network, uint16_t recipient, const uint8_t* data,
                          size_t length, uint32_t, bool exception) override {
        if (!numberedReady(network, recipient) || wiciShelter->ownBusy()) return 0;
        ++wiciHandle;
        if (!wiciHandle) ++wiciHandle;
        return wiciShelter->queueOwn(recipient, data, length, wiciHandle, exception) ? wiciHandle : 0;
    }
    void randomBytes(uint8_t* out, size_t count) override { stationRandom(out, count); }
    void log(const char* text) override { bench.log(text); }
    void address(uint8_t out[store::HASH]) override { memcpy(out, rnsnode::address(), store::HASH); }
    void changed() override;
};
BenchServices services;
station::Station app(stationStore, services);
usbproto::Protocol protocol(stationStore, app, host);

// Kolejka wyjściowa (protokół laptop–stacja albo ramki KISS) do portu: tyle, ile przyjmie bufor CDC,
// z wynikiem write() (ESP32 może przyjąć mniej po limicie czasu), więc komputer, który nie czyta, nie
// zatrzymuje pętli stacji, a zapis częściowy zostaje w kolejce. Source: output(length) i consume(n).
template <typename Port, typename Source>
void drain(Port& port, Source& source) {
    int room = port.availableForWrite();
    while (room > 0) {
        size_t n = 0;
        const uint8_t* data = reinterpret_cast<const uint8_t*>(source.output(n));
        if (!n) return;
        if (n > static_cast<size_t>(room)) n = static_cast<size_t>(room);
        const size_t written = port.write(data, n);
        source.consume(written);
        if (written < n) return;
        room -= static_cast<int>(written);
    }
}
struct KissOutput {   // ramki KISS węzła stanowiska jako źródło dla drain()
    const uint8_t* output(size_t& length) { return rnsnode::usbOutput(length); }
    void consume(size_t length) { rnsnode::usbConsume(length); }
} kissOutput;

// Działania ekranu poza magazynem: OGŁOŚ ADRES, ZNISZCZ DANE, rola.
struct ScreenActions : console::Actions {
    bool announce() override { return host.announce(); }
    bool destroy() override { return host.destroy(); }
    bool node() override { return nodeRole(); }
    void log(const char* text) override { bench.log(text); }
};
ScreenActions screenActions;
console::Console screenHost(stationStore, app, screenActions);
bool linkAuto = true;  // LINK 0 zatrzymuje nadawanie z kolejki (próby ręczne P1TX)
// Zmiana danych ekranu: przerysowanie raz na obieg pętli, także po serii zapisów z USB.
bool screenDirty = false;
#if !defined(WICI_HEADLESS)
bool displayPending = false;  // ostatni obieg wysłał wiersze ekranu: mogą czekać następne (pętla czuwania)
#endif
bool storeWork = false;       // porządkowanie magazynu po ZAMKNIJ ZDARZENIE trwa (pętla czuwania)

void screenChanged() {
    screenHost.invalidate();
    screenDirty = true;
}

// Tożsamości odbiorcy z karty w konfiguracji (configure, KLUCZ ZAPASOWY): znane stosowi bez
// ogłoszenia, aktywna jako cel K1 kolejki P1, obie chronione w pełnych tablicach.
void applyReceivers() {
    if (!storeOk) return;
    // Tylko po zmianie konfiguracji albo aktywnej tożsamości: zapamiętanie tożsamości pisze do FRAM.
    static uint32_t appliedSeq = 0;
    static uint8_t appliedReceiver = 0xFF;
    const config::Config& c = stationStore.config();
    if (c.seq == appliedSeq && stationStore.meta().receiver == appliedReceiver && rnsOk) return;
    appliedSeq = c.seq;
    appliedReceiver = stationStore.meta().receiver;
    uint8_t keys[2][64], sa1[2][store::HASH];
    for (size_t i = 0; i < 2; ++i) {
        memcpy(keys[i], c.receivers[i].key, 64);
        memcpy(sa1[i], c.receivers[i].sa1, store::HASH);
    }
    rnsnode::setReceivers(keys, sa1, stationStore.meta().receiver);
}

// Cisza w łączu i stosie: każda cisza blokuje pomiary i P1TX; przy wyjątku łącze przyjmuje tylko
// datagramy od stosu, który przepuszcza wymianę jednego zgłoszenia (rns_node.h).
void applySilence() {
    const store::Silence mode = storeOk ? store::silenceMode(stationStore.meta(), switchSilence) : switchSilence ? store::Silence::FULL : store::Silence::OFF;
    const bool migrationLocked = !migrationBarrier.permitsTransmit();
    bench.silence = mode != store::Silence::OFF || migrationLocked;
    bench.silenceException = mode == store::Silence::EXCEPTION && !migrationLocked;
    rnsnode::setSilence(migrationLocked ? rnsnode::Silence::FULL :
                        mode == store::Silence::EXCEPTION ? rnsnode::Silence::EXCEPTION :
                        bench.silence ? rnsnode::Silence::FULL : rnsnode::Silence::OFF);
    // Datagram przyjęty przed ciszą albo dla innego wyjątku nie wychodzi: przy wyjątku łącze przepuszcza
    // każdy datagram stosu, więc ruch sprzed zmiany (przekazywany, ogłoszenie) odpada tu, nie w łączu.
    static store::Silence lastMode = store::Silence::OFF;
    static uint8_t lastException[store::HASH] = {};
    const uint8_t* exception = stationStore.meta().exception;
    if (mode != store::Silence::OFF && (mode != lastMode || (mode == store::Silence::EXCEPTION && memcmp(exception, lastException, store::HASH)))) {
        bench.dropLinkTx();
        if (wiciShelter) wiciShelter->cancelOwn();
        rnsnode::dropQueue();
    }
    lastMode = mode;
    memcpy(lastException, exception, store::HASH);
}

void restartSoon(const char* why) {
    if (rebootAtMs) return;
    bench.log(why);
    rebootAtMs = millis() + 500;
    if (!rebootAtMs) rebootAtMs = 1;
}

void BenchHost::configChanged(bool roleChanged) {
    // Nowa konfiguracja w bieżącym wejściu w tryb przygotowania (STAN, PRZEKAZANIE ZMIANY).
    const uint8_t* sha = stationStore.configSha();
    // Konfiguracja jest już zatwierdzona; nieudany zapis wyłącza dziennik, więc STAN pokazuje licznik „?”.
    if (journalOk && !stationJournal.notePrep(journal::PREP_CONFIG, static_cast<uint16_t>((sha[0] << 8) | sha[1]))) {
        bench.log("prep log: config not noted");
        journalFailed();
    }
    if (rnsOk) rnsnode::setIfac(stationStore.config().ifac);   // configure może zmienić kod IFAC
    applyReceivers();
    // Zmiana roli: interfejs USB i cel stacji (port "wici.sa1", rdzeń "lxmf.delivery") zmienia dopiero
    // start stosu. WICI-Link (plan sieci, klucze sąsiadów, rodzic, root) też powstaje tylko przy starcie
    // (beginWici), więc stacja numerowana albo po zmianie roli wraca po restarcie (po wysłaniu odpowiedzi
    // na configure). Tryb przygotowania, w którym przyszło configure, wraca po tym restarcie sam
    // (retained.prepResume): laptop może od razu odczytać kartę z numerem stacji.
    if (roleChanged || numberedConfigured() || wiciActive) {
        if (bench.prep) retained.prepResume = PREP_RESUME;
        wiciActive = false;   // stare łącze nie pracuje na nowej konfiguracji do restartu (jak freezeMigration)
        restartSoon(roleChanged ? "role changed: restart" : "configuration changed: restart");
    }
    screenChanged();
}
void BenchServices::changed() {
    applyReceivers();
    applySilence();
    screenChanged();
}

void onDatagram(const uint8_t* data, size_t length, void*) {
    if (rnsOk && !numberedConfigured()) rnsnode::received(data, length);
}
uint32_t wiciRandom(void*);
// Wszystkie trwałe części WICI-Link po ostatnim odczycie FRAM bez niepewnego zapisu.
bool wiciReady() {
    return wiciBudget.ready() && (wiciRoot ? wiciRoot->ready() : wiciShelter && wiciShelter->ready());
}
// Seria BEACON-ów od początku: 1–5 s, potem dwa razy co 120 s (start łącza, otwarcie portu KISS roota).
void wiciBeaconBurst(uint32_t now) {
    wiciNextBeaconMs = now + 1000 + wiciRandom(nullptr) % 4000;
    wiciBeacons = 0;
}
// Root po otwarciu portu KISS albo po powrocie trwałego stanu: seria od nowa, ale nie częściej niż co 60 s.
void wiciRootBurst(uint32_t now) {
    if (wici_beacon::burstAllowed(now, wiciLastBeaconMs, wiciLastBeaconMs != 0)) wiciBeaconBurst(now);
}
void logWiciCleared() {
    const uint16_t cleared = wiciRoot ? wiciRoot->clearedRecords() : wiciShelter ? wiciShelter->clearedRecords() : 0;
    if (!cleared) return;
    char line[64];
    snprintf(line, sizeof(line), "wici: %u damaged ring records cleared", static_cast<unsigned>(cleared));
    bench.log(line);
}
void onWiciRaw(const radiolink::Frame& frame, void*) {
    if (!wiciActive || !wiciReady()) return;  // bez trwałego stanu łącze milczy: bez HACK i przyjęć
    uint8_t bare[wici_link::MAX_FRAME];
    size_t length = 0;
    if (!wiciHopAuth.open(frame.bytes, frame.length, bare, sizeof(bare), length)) return;
    if (wiciShelter) wiciShelter->receive(bare, length, frame.receivedMs,
                                        counterS(), frame.snrQdb);
    else if (wiciRoot) wiciRoot->radio(bare, length, frame.receivedMs);
}
void onWiciDelivery(uint32_t handle, bool acknowledged, void*) { app.receipt(handle, acknowledged); }
bool onWiciAdmit(uint16_t network, uint16_t sender, uint16_t recipient,
                 const uint8_t* sa1, size_t length, void*) {
    return app.receivedEnvelope(network, sender, recipient, sa1, length);
}
bool onWiciActive(uint8_t peer, void*) { return app.activeReceiver(peer); }
// Klucz Ed25519 sąsiada z karty; w pętli, a Shelter kopiuje go do sprawdzenia w tle (beacon_check.h).
const uint8_t* wiciBeaconKey(uint16_t sender, const void* context) {
    const config::Config* c = static_cast<const config::Config*>(context);
    if (!c) return nullptr;
    for (uint8_t i = 0; i < c->priorityKeyCount; ++i)
        if (c->priorityKeys[i].station == sender) return c->priorityKeys[i].ed25519;
    return nullptr;
}
uint32_t wiciClockMs() { return millis(); }
uint32_t wiciRandom(void*) {
    uint32_t value = 0;
    stationRandom(reinterpret_cast<uint8_t*>(&value), sizeof(value));
    return value;
}
void onTxDone(bool ok, void*) {
    if (wiciActive) {
        if (wiciShelter) wiciShelter->onTxDone(ok, millis(), counterS());
        else if (wiciRoot) wiciRoot->onTxDone(ok, millis());
    } else rnsnode::txDone(ok);
}

bool onPacket(const uint8_t* data, size_t length, bool& exception, void*) {
    if (!storeOk) return false;
    const bool resolved = app.received(data, length);
    exception = app.exceptionTraffic();
    return resolved;
}
void onReceipt(uint32_t handle, bool delivered, void*) { app.receipt(handle, delivered); }
// Wiersze stosu w dzienniku zdarzeń: najwyżej 10 na minutę, żeby powtarzający się błąd stosu
// nie wypchnął z pierścienia w FRAM zdarzeń obsługi; pominięte są liczone w następnym oknie.
void onStackLog(const char* text, void*) {
    constexpr uint32_t WINDOW_MS = 60000;
    constexpr uint8_t PER_WINDOW = 10;
    static uint32_t windowMs = 0;
    static uint8_t count = 0;
    static uint32_t suppressed = 0;
    const uint32_t now = millis();
    if (now - windowMs >= WINDOW_MS) {
        if (suppressed) {
            char line[48];
            snprintf(line, sizeof(line), "rns: %lu log lines suppressed", static_cast<unsigned long>(suppressed));
            bench.log(line);
        }
        windowMs = now;
        count = 0;
        suppressed = 0;
    }
    if (count >= PER_WINDOW) { ++suppressed; return; }
    ++count;
    bench.log(text);
}

// ZNISZCZ DANE (menu albo destroy przez USB): stos staje, magazyn, dziennik, tożsamość i tablice
// w FRAM są kasowane (store::Store::destroy); po restarcie nowa tożsamość.
void wipeStack() {
    if (rnsOk) rnsnode::halt();
    rnsOk = false;
    stackState = StackState::HALTED;
    setStationName();
}

// Called only after a durable migration marker is committed. Halt every radio
// producer and detach the journal before the image hash is taken. A restarted
// station follows the same frozen boot path before any store or clock writes.
void freezeMigration() {
    applySilence();
    screenHost.setMigrationFrozen(true);
    bench.dropLinkTx();
    if (wiciShelter) wiciShelter->cancelOwn();
    rnsnode::dropQueue();
    bench.stop();
    wipeStack();
    wiciActive = false;
    bench.attach(nullptr, counterS);
    journalOk = false;
    storeOk = false;
    screenChanged();
}

bool BenchHost::destroy() {
    // Po skasowaniu restart: stan w RAM (próby w drodze, potwierdzone alarmy, stos bez tożsamości)
    // należy do skasowanych rekordów, a nowa tożsamość powstaje przy starcie stosu.
    wipeStack();
    wiciActive = false;   // łącze nie pracuje na kasowanym magazynie do restartu
    bench.emcStop();  // rekord ustawień i tak znika; bez ramek do restartu
    destroyed = true;
    retained.magic = 0;   // język i ekran nie wracają po restarcie (ustawienia ekranu skasowane)
    const bool ok = stationStore.destroy();
    storeOk = ok;
    bench.log(ok ? "data destroyed" : "destroy failed");
    applySilence();
    screenChanged();
    restartSoon("destroy: restart");
    return ok;
}

bool BenchHost::announce() {
    if (!rnsOk || nodeRole()) return false;
    announcePolicy.request();
    return true;
}

// Ogłoszenie adresu, gdy pozwala na nie polityka (rns_announce.h); bez danych aplikacji.
// Węzeł stanowiska nie ma adresu i się nie ogłasza (adres stanowiska ogłasza jego komputer).
void pollAnnounce() {
    if (!rnsOk || !storeOk || nodeRole()) return;
    const uint32_t nowS = counterS();
    if (!announcePolicy.due(nowS, silenceAny(), rnsnode::online(), app.stats().failed)) return;
    if (!rnsnode::announce(nullptr, 0)) { announcePolicy.failed(nowS); return; }
    announcePolicy.counted();
    announcePolicy.done(nowS, app.stats().failed);
}

// Przełącznik CISZA (albo polecenie SILENCE na stanowisku): wpis w dzienniku i zdarzenie `radio`
// w FRAM. Węzeł stanowiska nie ma laptopa ani zdarzeń (stanowisko-osp.md): zmiana zostaje w dzienniku.
void setSwitchSilence(bool on, const char* source) {
    if (switchSilence == on) return;
    switchSilence = on;
    applySilence();
    char text[40];
    snprintf(text, sizeof(text), "silence switch %s%s", on ? "on" : "off", source);
    bench.log(text);
    if (storeOk && !nodeRole()) app.radioEvent(on);
    screenChanged();
}

// Zwraca false, gdy wejście w tryb odmówiono (brak zapisu w dzienniku).
bool applyPrep(bool on, const char* source) {
    if (!on && migrationBarrier.ready() && !migrationBarrier.permitsTransmit()) return false;
    if (!on) {
        bench.stop();  // wyjście z trybu przygotowania przerywa pomiary
        retained.prepResume = 0;   // wyjście w oknie restartu po configure: tryb nie wraca po starcie
    }
    if (bench.prep == on) return true;
    char text[48];
    // Wejście zapisane w dzienniku FRAM, zanim tryb zacznie działać (oprogramowanie.md, "Tryb
    // przygotowania i naklejka serwisowa"); bez zapisu tryb się nie włącza.
    if (on && !(journalOk && stationJournal.enterPrep(counterS()))) {
        if (journalOk) journalFailed();
        snprintf(text, sizeof(text), "preparation mode refused: journal%s", source);
        bench.log(text);
        screenChanged();   // STAN pokazuje licznik „?”
        return false;
    }
    bench.prep = on;
    snprintf(text, sizeof(text), "preparation mode %s%s", on ? "on" : "off", source);
    bench.log(text);
    if (storeOk && !nodeRole()) app.stationEvent(store::PREP, on);
    return true;
}

#if defined(WICI_BOARD_N1)
// Panel płytki N1: przełącznik CISZA, przycisk przygotowania, dioda alarmu i brzęczyk.
// Przełącznik i przycisk działają na zmianę stanu, więc polecenia SILENCE i PREP zostają jako
// zapasowe i obowiązują do następnego przełączenia.
constexpr uint32_t SWITCH_SETTLE_MS = 50;   // przełącznik CISZA: stan stały przez 50 ms
constexpr uint32_t PREP_HOLD_MS = 3000;     // przytrzymanie przycisku przygotowania
bool silenceSwitchLevel = false;
uint32_t silenceSwitchSince = 0;
bool silenceSwitchState = false;
uint32_t prepPressedSince = 0;
bool prepWas = false;
bool prepToggled = false;
bool alarmLedOn = false;
bool ledManual = false;      // LED 5: stan ręczny do następnej zmiany powodu migania
bool ledActive = false;
bool alarmCause = false;     // przyczyna alarmu trwa (także po potwierdzeniu OK)
uint32_t alarmCauseMs = 0;
annunciator::Annunciator annunciation;

bool silenceSwitch() { return digitalRead(board::SW_SILENCE) == LOW; }

// Dźwięk brzęczyka ms (0: koniec dźwięku, noTone). Na v2 przetwornica 3,3 V przechodzi w PWM przed dźwiękiem
// i zostaje w nim do jego końca (converter.h): brzęczyk przez szynę 5 V panelu bierze więcej, niż daje Burst Mode.
void beep(uint32_t ms, uint32_t hz = board::BUZZER_HZ) {
#if defined(WICI_V2)
    radiocon::sound(millis(), ms);
#endif
    if (ms) tone(board::BUZZER, hz, ms);
    else noTone(board::BUZZER);
}

void alarmLed(bool on) {
    alarmLedOn = on;
    digitalWrite(board::LED_ALARM, on ? HIGH : LOW);  // dioda alarmu aktywna stanem wysokim
}

#if defined(WICI_POWER_SENSE)
void beginPower();  // pomiar zasilania, niżej
#endif
#if defined(WICI_POWER_OFF)
void beginShutdown();
#endif

void beginPanel() {
    pinMode(board::LED_ALARM, OUTPUT);
    alarmLed(false);
    pinMode(board::BUZZER, OUTPUT);
    digitalWrite(board::BUZZER, LOW);
    pinMode(board::SW_SILENCE, INPUT);  // podciągnięcia na płytce
    pinMode(board::BTN_PREP, INPUT);
    platform::beginVtest();
#if defined(WICI_POWER_SENSE)
    beginPower();
#endif
#if defined(WICI_POWER_OFF)
    beginShutdown();
#endif
    silenceSwitchLevel = silenceSwitchState = silenceSwitch();
    silenceSwitchSince = millis();
    switchSilence = silenceSwitchState;  // położenie przełącznika przy starcie (przed radiem i stosem)
    bench.silence = switchSilence;
    if (switchSilence) bench.log("silence switch on at start");
    prepWas = pressed(board::BTN_PREP);
    prepToggled = prepWas;  // przycisk trzymany przy starcie nie przełącza trybu
}

void pollPanel(uint32_t now) {
    const bool level = silenceSwitch();
    if (level != silenceSwitchLevel) {
        silenceSwitchLevel = level;
        silenceSwitchSince = now;
    } else if (level != silenceSwitchState && now - silenceSwitchSince >= SWITCH_SETTLE_MS) {
        silenceSwitchState = level;
        setSwitchSilence(level, "");
    }
    const bool prep = pressed(board::BTN_PREP);
    if (prep && !prepWas) prepPressedSince = now;
    if (!prep) prepToggled = false;
    else if (!prepToggled && now - prepPressedSince >= PREP_HOLD_MS) {
        prepToggled = true;
        // Krótki sygnał: tryb przełączony; długi: wejście odmówione (dziennik FRAM nie przyjął zapisu).
        beep(applyPrep(!bench.prep, " (button)") ? 100 : 1500);
    }
    prepWas = prep;
    // Dioda i brzęczyk (annunciator.h); przyczyna alarmu sprawdzana co sekundę jak alarmy ekranu.
    // LED 5 obowiązuje do następnej zmiany powodu migania (alarm, cisza, nieprzeczytane).
    if (now - alarmCauseMs >= 1000) {
        alarmCauseMs = now;
        alarmCause = screenHost.alarmCause();
    }
    annunciator::Inputs in;
    in.alarmScreen = screenModel.screen() == ui::Screen::ALARM;
    in.alarmCause = alarmCause;
    in.silence = silenceAny();
    in.muted = screenModel.muted();
    in.remind = screenHost.remindCells();
    in.unread = storeOk ? static_cast<uint32_t>(stationStore.unread()) : 0;
    const uint32_t ms = annunciation.poll(now, in);
    if (ms) beep(ms);
#if defined(WICI_V2)
    radiocon::pollSound(now);  // koniec PWM przetwornicy po dźwięku
#endif
    if (annunciation.active() != ledActive) {
        ledActive = annunciation.active();
        ledManual = false;
    }
    if (!ledManual && annunciation.led() != alarmLedOn) alarmLed(annunciation.led());
}

#if defined(WICI_POWER_SENSE)
// Pomiar ogniw i 12 V (power.h): DIV_EN wysoki tylko od kroku ENABLE do odczytu, odczyt najwcześniej 20 ms później
// i nie w okresie nadawania; wynik na ekranie (wiersz 3, STAN), w INFO i `status.power`, alarm wymien_ogniwa.
power::Monitor powerMonitor;
// Szacunek godzin pracy z ogniw (cells.h): bilans energii przy każdym pomiarze, stan w FRAM.
cells::Estimator cellEstimator;
bool cellsLoaded = false;
#if defined(WICI_STANDBY)
uint64_t standbySleptMs();  // pętla czuwania, niżej
#endif

// Czasy od poprzedniego pomiaru: praca bez uśpienia, uśpienie (pętla czuwania), nadawanie (sterownik radia).
void updateCells(uint32_t now) {
    static uint64_t lastUptime = 0, lastSlept = 0;
    static uint32_t lastTx = 0;
    static bool first = true;
    const uint64_t uptime = platform::uptimeMs();
#if defined(WICI_STANDBY)
    const uint64_t slept = standbySleptMs();
#else
    const uint64_t slept = 0;
#endif
    const uint32_t tx = radiocon::link().txOnMs();
    uint32_t sleptMs = 0, awakeMs = 0, txMs = 0;
    if (!first) {
        sleptMs = static_cast<uint32_t>(slept - lastSlept);
        const uint64_t total = uptime - lastUptime;
        awakeMs = total > sleptMs ? static_cast<uint32_t>(total - sleptMs) : 0;
        txMs = tx - lastTx;
    }
    first = false;
    lastUptime = uptime;
    lastSlept = slept;
    lastTx = tx;
    if (!cellsLoaded && journalOk) {
        cellsLoaded = true;
        journal::SmallRecord r;
        cells::Saved saved;
        if (stationJournal.loadCells(r)) {
            saved.valid = true;
            saved.usedUwh = r.a;
            saved.lastMv = static_cast<uint16_t>(r.b);
            saved.lastOnCells = r.c != 0;
        }
        cellEstimator.begin(saved);
    }
    const uint32_t before = cellEstimator.freshSets();
    const bool save = cellEstimator.update(awakeMs, sleptMs, txMs, powerMonitor.lastCellsMv(), powerMonitor.cellsMv(),
                                           powerMonitor.source() == power::Source::CELLS);
    if (cellEstimator.freshSets() != before) bench.log("cells: new set detected (voltage step), energy counter reset");
    if (save && journalOk && !destroyed) {
        const cells::Saved st = cellEstimator.saved();
        if (!stationJournal.writeCells(st.usedUwh, st.lastMv, st.lastOnCells)) bench.log("cells: FRAM write failed");
    }
    (void)now;
}

void beginPower() {
    pinMode(board::BATTERY_DIV_EN, OUTPUT);
    digitalWrite(board::BATTERY_DIV_EN, LOW);
}

void pollPower(uint32_t now) {
    switch (powerMonitor.poll(now, radiocon::link().sinceTxMs(now))) {
        case power::Step::ENABLE: digitalWrite(board::BATTERY_DIV_EN, HIGH); break;
        case power::Step::DISABLE: digitalWrite(board::BATTERY_DIV_EN, LOW); break;
        case power::Step::READ: {
            const bool replace = powerMonitor.replaceCells(), first = !powerMonitor.measured();
            const power::Alarm alarmBefore = powerMonitor.alarm();
            const power::Source source = powerMonitor.source();
            powerMonitor.sample(now, platform::pinMilliVolts(board::BATTERY_ADC), platform::pinMilliVolts(board::VTEST));
            digitalWrite(board::BATTERY_DIV_EN, LOW);
            updateCells(now);
            char line[96];
            if (first || source != powerMonitor.source()) {
                snprintf(line, sizeof(line), "power source %s: 12v %u mV, cells %u mV", power::sourceName(powerMonitor.source()),
                         powerMonitor.mainsMv(), powerMonitor.lastCellsMv());
                bench.log(line);
            }
            if (replace != powerMonitor.replaceCells()) {
                snprintf(line, sizeof(line), "cells %s: mean %u mV", powerMonitor.replaceCells() ? "low (wymien_ogniwa)" : "replaced",
                         powerMonitor.cellsMv());
                bench.log(line);
            }
            // Zdarzenie `power` dla laptopa (usb-protocol.md): zmiana źródła albo alarmu energii. Pierwszy pomiar daje
            // zdarzenie tylko wtedy, gdy różni się od stanu przyjętego przed nim (12 V bez alarmu).
            if (powerMonitor.alarm() != alarmBefore) {
                snprintf(line, sizeof(line), "power alarm %s: 12v %u mV", power::alarmName(powerMonitor.alarm()), powerMonitor.mainsMv());
                bench.log(line);
            }
            if ((source != powerMonitor.source() || alarmBefore != powerMonitor.alarm()) && storeOk && !nodeRole() &&
                !app.powerEvent(powerMonitor.source() == power::Source::CELLS, static_cast<uint8_t>(powerMonitor.alarm()),
                                powerMonitor.cellsMv(), powerMonitor.mainsMv()))
                bench.log("power event: store write failed");
            break;
        }
        case power::Step::NONE: break;
    }
    screenHost.setPowerAlarms(powerMonitor.replaceCells(), powerMonitor.mainsLow(), powerMonitor.mainsHigh());
}

// POWER: stan pomiaru zasilania (power.h) do sprawdzenia ADC przy stole.
void printPower() {
    const power::Monitor& m = powerMonitor;
    const cells::Estimator& e = cellEstimator;
    Serial.printf("{\"source\":\"%s\",\"mv_aa\":%u,\"mv_aa_last\":%u,\"mv_12v\":%u,\"samples\":%u,\"aborted\":%lu,"
                  "\"alarm\":\"%s\",\"shutdown\":%s,\"next_ms\":%lu,",
                  power::sourceName(m.source()), m.cellsMv(), m.lastCellsMv(), m.mainsMv(), m.samples(),
                  static_cast<unsigned long>(m.aborted()), power::alarmName(m.alarm()), boolName(m.shutdown()),
                  static_cast<unsigned long>(m.untilMs(millis())));
    // Szacunek godzin (cells.h): hours 0 bez średniego poboru z pracy z ogniw.
    Serial.printf("\"hours\":%lu,\"used_mwh\":%lu,\"capacity_mwh\":%lu,\"avg_mw\":%lu,\"new_sets\":%lu}\n",
                  static_cast<unsigned long>(e.hours(m.replaceCells())), static_cast<unsigned long>(e.usedUwh() / 1000),
                  static_cast<unsigned long>(cells::CAPACITY_UWH / 1000), static_cast<unsigned long>(e.averageUw() / 1000),
                  static_cast<unsigned long>(e.freshSets()));
}
#endif

#if defined(WICI_POWER_OFF)
#if !defined(WICI_POWER_SENSE)
#error "WICI_POWER_OFF wymaga WICI_POWER_SENSE (wyłączenie przy wyczerpanych ogniwach)"
#endif
// Wyłączanie (shutdown.h): INT 2 s albo wyczerpane ogniwa. Stacja zatrzymuje stos i radio, zapisuje tablice stosu
// i zegar dziennika, pokazuje mozna_wyjac i ściąga KILL; przy nieudanym KILL zostaje wyłączona programowo.
shutdown::Sequence powerOff;

void beginShutdown() {
    pinMode(board::POWER_KILL, OUTPUT);
    digitalWrite(board::POWER_KILL, LOW);   // R72 trzyma Q11 wyłączony do tej chwili
    pinMode(board::POWER_INT, INPUT);       // R47 10 kΩ do 3,3 V
}

ui::PowerOff powerOffScreen() {
    switch (powerOff.phase()) {
        case shutdown::Phase::RUN: return ui::PowerOff::NONE;
        case shutdown::Phase::SAVING: return ui::PowerOff::SAVING;
        case shutdown::Phase::FAILED: return ui::PowerOff::FAILED;
        default: return ui::PowerOff::REMOVABLE;
    }
}

// Zapis przed odcięciem: pętla już nie woła stosu, magazynu ani radia, więc żaden zapis nie jest w toku.
void stopForShutdown() {
    if (rnsOk) {
        rnsnode::persist();   // tablice stosu w FRAM jak przed restartem
        rnsnode::halt();      // stos staje, interfejs nie nadaje
    }
    if (journalOk && !destroyed && !stationJournal.writeClock(counterS())) journalFailed();
    platform::RadioLock lock(measure::RADIO_LOCK_WAIT_MS);
    radiocon::setRxArmed(false);
    radiocon::link().idle();   // koniec odbioru i nadawania
}

// Wołane na początku obiegu pętli; true: stacja się wyłącza i obieg kończy się tu (tylko ekran i KILL).
bool pollShutdown(uint32_t now) {
    const shutdown::Phase before = powerOff.phase();
    const bool changed = powerOff.poll(now, digitalRead(board::POWER_INT) == LOW, powerMonitor.shutdown());
    if (!powerOff.active()) return false;
    if (changed) {
        if (before == shutdown::Phase::RUN) {
            char line[64];
            snprintf(line, sizeof(line), "shutdown: %s, cells %u mV", shutdown::reasonName(powerOff.reason()), powerMonitor.cellsMv());
            bench.log(line);
            screenChanged();
            updateScreen(true);   // wylaczanie na ekranie przed zapisem
            stopForShutdown();
            powerOff.saved(millis());
        }
        digitalWrite(board::POWER_KILL, powerOff.kill() ? HIGH : LOW);
        if (powerOff.failedLog()) {
            bench.log("shutdown: KILL had no effect, station stays off in software, KILL retried");
            powerOff.logged();
        }
        screenChanged();
    }
    if (screenDirty) {
        screenDirty = false;
        updateScreen(false);
    }
#if !defined(WICI_HEADLESS)
    displayPending = display.refresh() > 0;
    display.maintain(now);
#endif
    return true;
}
#endif

#endif

bool BenchHost::silenceSwitch() { return switchSilence; }

static_assert(static_cast<int>(usbproto::Question::SILENCE_EXCEPTION) == static_cast<int>(ui::Question::SILENCE_EXCEPTION), "pytania USB i ekranu");
static_assert(static_cast<int>(usbproto::Question::MIGRATION_ABORT) == static_cast<int>(ui::Question::MIGRATION_ABORT),
              "migration questions match the screen model");
void BenchHost::confirmBegin(usbproto::Question question, const char* detail) {
    screenModel.ask(static_cast<ui::Question>(question), detail);
    screenChanged();
}
usbproto::Confirm BenchHost::confirmPoll() {
    const ui::Answer a = screenModel.answer();
    return a == ui::Answer::WAITING ? usbproto::Confirm::WAITING : a == ui::Answer::YES ? usbproto::Confirm::YES : usbproto::Confirm::NO;
}
void BenchHost::confirmEnd() {
    screenModel.dismiss();
    screenChanged();
}
void BenchHost::showCard(const char* fingerprint) {
    screenModel.ask(ui::Question::CARD, fingerprint);   // OK albo WSTECZ zamyka
    screenChanged();
}

#if defined(WICI_POWER_SENSE)
// Pomiar płytki v2 (power.h): mv_aa to filtrowana średnia ogniw, mv_12v ostatni pomiar wejścia 12 V; przed
// pierwszym pomiarem zera i źródło 12v.
void BenchHost::power(char* out, size_t size) {
    snprintf(out, size, "\"source\":\"%s\",\"mv_aa\":%u,\"mv_12v\":%u,\"alarm\":\"%s\"", power::sourceName(powerMonitor.source()),
             powerMonitor.cellsMv(), powerMonitor.mainsMv(), power::alarmName(powerMonitor.alarm()));
}
#else
// Stanowisko jest zasilane z USB i nie mierzy napięć: źródło "12v", napięcia 0, bez alarmu energii.
void BenchHost::power(char* out, size_t size) { snprintf(out, size, "\"source\":\"12v\",\"mv_aa\":0,\"mv_12v\":0,\"alarm\":\"none\""); }
#endif

void BenchHost::diag(char* out, size_t size) {
    const station::Stats& a = app.stats();
    snprintf(out, size, "\"rejected\":%lu,\"k2_dropped\":%lu,\"long_deferrals\":%lu,\"watchdog_restart\":%s,\"bulletins_skipped\":%lu",
             static_cast<unsigned long>(a.rejected), static_cast<unsigned long>(rnsnode::status().k2Dropped),
             static_cast<unsigned long>(bench.link().longDeferrals), boolName(platform::resetByWatchdog()),
             static_cast<unsigned long>(a.bulletinsSkipped));
}

bool BenchHost::identity(uint8_t key[64], uint8_t lxmf[store::HASH]) {
    if (!rnsOk || nodeRole() || !rnsnode::publicKey(key)) return false;
    sha2::destinationHash(key, config::LXMF_NAME, lxmf);
    return true;
}

template <size_t N>
bool nonzero(const uint8_t (&bytes)[N]) {
    uint8_t any = 0;
    for (uint8_t byte : bytes) any |= byte;
    return any != 0;
}

// The target's "aborted" confirmation for the source's ephemeral key.
bool signAborted(const uint8_t privateKey[32], const uint8_t eph[32], const uint8_t mid[16], uint8_t confirm[32]) {
    uint8_t confirmKey[32], packageKey[32];
    if (!migration_crypto::derive(privateKey, eph, mid, confirmKey, packageKey)) return false;
    sha2::wipe(packageKey, sizeof(packageKey));
    const bool signedOk = migration_crypto::confirmation(confirmKey, "aborted", mid, nullptr, confirm);
    sha2::wipe(confirmKey, sizeof(confirmKey));
    return signedOk;
}

void BenchHost::migrationDetails(char* eph, size_t ephSize, char* package, size_t packageSize) {
    if (ephSize) eph[0] = '\0';
    if (packageSize) package[0] = '\0';
    if (!migrationBarrier.ready()) return;
    const migration_state::Record& record = migrationBarrier.record();
    if ((record.phase == migration_state::Phase::EXPORT || record.phase == migration_state::Phase::RETIRED) && ephSize >= 65) {
        uint8_t publicKey[32];
        if (migration_crypto::publicKey(record.privateKey, publicKey)) hexstr::encode(publicKey, 32, eph);
    }
    if (record.phase == migration_state::Phase::EXPORT || record.phase == migration_state::Phase::IMPORTING ||
        record.phase == migration_state::Phase::IMPORTED || record.phase == migration_state::Phase::RETIRED) {
        if (nonzero(record.packageHash) && packageSize >= 65) hexstr::encode(record.packageHash, 32, package);
    }
}

void BenchHost::migrationConfirmation(char* confirm, size_t size) {
    if (size) confirm[0] = '\0';
    if (!migrationBarrier.ready() || size < 65) return;
    const migration_state::Record& record = migrationBarrier.record();
    if (record.phase == migration_state::Phase::NONE && record.flags == 2) {
        if (nonzero(record.packageHash)) hexstr::encode(record.packageHash, 32, confirm);
        return;
    }
    const char* kind = record.phase == migration_state::Phase::IMPORTED ? "imported" :
                       record.phase == migration_state::Phase::RETIRED ? "retired" : nullptr;
    if (!kind) return;
    uint8_t confirmKey[32], packageKey[32], result[32];
    if (!migration_crypto::derive(record.privateKey, record.peerPublic, record.mid, confirmKey, packageKey)) return;
    sha2::wipe(packageKey, sizeof(packageKey));
    if (migration_crypto::confirmation(confirmKey, kind, record.mid, record.packageHash, result))
        hexstr::encode(result, sizeof(result), confirm);
    sha2::wipe(result, sizeof(result));
    sha2::wipe(confirmKey, sizeof(confirmKey));
}

bool BenchHost::migrationReceiveKey(uint8_t mid[16], uint8_t publicKey[32], uint8_t fingerprint[8]) {
    if (!migrationBarrier.ready()) return false;
    migration_state::Record record = migrationBarrier.record();
    if (record.phase == migration_state::Phase::NONE) {
        // A fresh unconfigured identity is disposable; the imported identity
        // replaces it. Any configured station or retained application data is refused.
        if (!storeOk || stationStore.configured() || stationStore.requestCount() ||
            stationStore.messageCount() || !entropyHealthy || bench.debtRemainingMs() != 0) return false;
        record.phase = migration_state::Phase::RECEIVING;
        record.flags = counterS();  // target clock before the source image overwrites the journal
        stationRandom(record.mid, sizeof(record.mid));
        stationRandom(record.privateKey, sizeof(record.privateKey));
        if (!migrationBarrier.save(record)) return false;
        freezeMigration();
    } else if (record.phase != migration_state::Phase::RECEIVING &&
               record.phase != migration_state::Phase::IMPORTING &&
               record.phase != migration_state::Phase::IMPORTED) return false;
    if (!migration_crypto::publicKey(record.privateKey, publicKey)) return false;
    memcpy(mid, record.mid, sizeof(record.mid));
    sha2::Hash digest;
    digest.update(mid, 16);
    digest.update(publicKey, 32);
    uint8_t full[32];
    digest.finish(full);
    memcpy(fingerprint, full, 8);
    sha2::wipe(full, sizeof(full));
    return true;
}

bool BenchHost::migrationExport(const uint8_t mid[16], const uint8_t targetKey[32], uint8_t sha[32]) {
    if (!migrationBarrier.ready()) return false;
    migration_state::Record record = migrationBarrier.record();
    if (record.phase == migration_state::Phase::NONE) {
        uint8_t identity[64];
        if (!storeOk || !stationStore.configured() || !stationStore.station() ||
            !bench.prep || !entropyHealthy || !rnsOk || !rnsnode::publicKey(identity)) return false;
        sha2::Hash hash;
        hash.update(identity, sizeof(identity));
        uint8_t full[32];
        hash.finish(full);
        memcpy(record.identityDigest, full, sizeof(record.identityDigest));
        sha2::wipe(full, sizeof(full));
        record.phase = migration_state::Phase::EXPORT;
        record.snapshotSize = migration_image::SIZE;
        memcpy(record.mid, mid, sizeof(record.mid));
        memcpy(record.peerPublic, targetKey, sizeof(record.peerPublic));
        stationRandom(record.privateKey, sizeof(record.privateKey));
        uint8_t confirmKey[32], packageKey[32];
        const bool peerValid = migration_crypto::derive(record.privateKey, targetKey, mid, confirmKey, packageKey);
        sha2::wipe(confirmKey, sizeof(confirmKey));
        sha2::wipe(packageKey, sizeof(packageKey));
        if (!peerValid) return false;
        if (!migrationBarrier.save(record)) return false;
        freezeMigration();
    } else if (record.phase != migration_state::Phase::EXPORT ||
               memcmp(record.mid, mid, sizeof(record.mid)) ||
               memcmp(record.peerPublic, targetKey, sizeof(record.peerPublic))) return false;
    if (!nonzero(record.packageHash)) {
        if (!migration_image::digest(memory, record.packageHash) || !migrationBarrier.save(record)) return false;
    }
    if (!migrationExporter.begin(record) || !migrationExporter.digest(sha)) return false;
    return true;
}

bool BenchHost::migrationImportBegin(const uint8_t mid[16], const uint8_t sha[32]) {
    if (!migrationBarrier.ready()) return false;
    migration_state::Record record = migrationBarrier.record();
    if (memcmp(record.mid, mid, sizeof(record.mid))) return false;
    if (record.phase == migration_state::Phase::RECEIVING) {
        record.phase = migration_state::Phase::IMPORTING;
        record.snapshotSize = migration_image::SIZE;
        if (!migrationBarrier.save(record)) return false;
    } else if (record.phase != migration_state::Phase::IMPORTING) return false;
    return migrationImporter.begin(mid, sha);
}

bool BenchHost::migrationImportPart(uint32_t offset, const uint8_t* data, size_t length, uint32_t& next) {
    if (!migrationImporter.feed(offset, data, length)) return false;
    next = migrationImporter.next();
    return true;
}

bool BenchHost::migrationImportCommit(uint8_t confirm[32]) {
    if (!migrationImporter.finish() || !migrationBarrier.ready()) return false;
    const migration_state::Record& current = migrationBarrier.record();
    if (current.phase != migration_state::Phase::IMPORTING || current.importedBytes != migration_image::SIZE) return false;
    uint8_t actual[32], privateIdentity[framfs::KEY_BYTES], publicIdentity[64];
    if (!migration_image::digest(memory, actual) || memcmp(actual, current.packageHash, sizeof(actual)) ||
        !framfs::loadKey(memory, privateIdentity)) return false;
#if defined(WICI_RNS_CORE)
    rnscore::publicKey(privateIdentity, publicIdentity);
#else
    sha2::wipe(privateIdentity, sizeof(privateIdentity));
    return false;  // legacy port images cannot publish a migrated identity
#endif
    sha2::wipe(privateIdentity, sizeof(privateIdentity));
    sha2::digest(publicIdentity, sizeof(publicIdentity), actual);
    if (memcmp(actual, current.identityDigest, sizeof(current.identityDigest))) return false;
    journal::Journal importedJournal(memory);
    if (!importedJournal.begin() || importedJournal.formatState() != journal::FormatState::READY ||
        !(importedJournal.formatFlags() & journal::FORMAT_IDENTITY)) return false;
    uint8_t confirmKey[32], packageKey[32];
    if (!migration_crypto::derive(current.privateKey, current.peerPublic, current.mid, confirmKey, packageKey)) return false;
    sha2::wipe(packageKey, sizeof(packageKey));
    const bool signedOk = migration_crypto::confirmation(confirmKey, "imported", current.mid, current.packageHash, confirm);
    sha2::wipe(confirmKey, sizeof(confirmKey));
    if (!signedOk || !migration_image::clearLocalCaches(memory)) return false;
    migration_state::Record done = current;
    done.phase = migration_state::Phase::IMPORTED;
    return migrationBarrier.save(done);
}

bool BenchHost::migrationRetire(const uint8_t mid[16], const uint8_t imported[32], uint8_t retired[32], const char*& reason) {
    reason = "migration";
    if (!migrationBarrier.ready()) return false;
    migration_state::Record record = migrationBarrier.record();
    if (memcmp(record.mid, mid, sizeof(record.mid)) ||
        (record.phase != migration_state::Phase::EXPORT && record.phase != migration_state::Phase::RETIRED)) return false;
    uint8_t confirmKey[32], packageKey[32];
    if (!migration_crypto::derive(record.privateKey, record.peerPublic, record.mid, confirmKey, packageKey)) return false;
    sha2::wipe(packageKey, sizeof(packageKey));
    const bool valid = migration_crypto::verifyConfirmation(confirmKey, "imported", record.mid, record.packageHash, imported);
    if (!valid) { sha2::wipe(confirmKey, sizeof(confirmKey)); reason = "signature"; return false; }
    const bool signedOk = migration_crypto::confirmation(confirmKey, "retired", record.mid, record.packageHash, retired);
    sha2::wipe(confirmKey, sizeof(confirmKey));
    if (!signedOk) return false;
    if (record.phase == migration_state::Phase::EXPORT) {
        record.phase = migration_state::Phase::RETIRED;
        if (!migrationBarrier.save(record)) { reason = "memory"; return false; }
    }
    migrationExporter.clear();
    // This is safe to retry after a power cut: the RETIRED marker was committed
    // before the first byte of identity or application data is erased.
    const bool erased = stationStore.destroy(true);
    if (!erased) reason = "memory";
    return erased;
}

bool BenchHost::migrationActivate(const uint8_t mid[16], const uint8_t* retired, bool& duplicate,
                                  const char*& reason) {
    reason = "migration";
    duplicate = false;
    if (!migrationBarrier.ready()) return false;
    migration_state::Record record = migrationBarrier.record();
    if (memcmp(record.mid, mid, sizeof(record.mid))) return false;
    if (record.phase == migration_state::Phase::NONE) {
        if (record.flags != 1) return false;
        duplicate = true; return true;
    }
    if (record.phase != migration_state::Phase::IMPORTED) return false;
    uint8_t confirmKey[32], packageKey[32];
    if (!retired || !migration_crypto::derive(record.privateKey, record.peerPublic, record.mid, confirmKey, packageKey)) return false;
    sha2::wipe(packageKey, sizeof(packageKey));
    const bool valid = migration_crypto::verifyConfirmation(confirmKey, "retired", record.mid, record.packageHash, retired);
    sha2::wipe(confirmKey, sizeof(confirmKey));
    if (!valid) { reason = "signature"; return false; }
    if (!stationJournal.begin() || !stationJournal.adoptClock(record.flags)) { reason = "memory"; return false; }
    migration_state::Record done = {};
    done.phase = migration_state::Phase::NONE;
    memcpy(done.mid, mid, sizeof(done.mid));
    done.flags = 1;  // last completed activation, for a repeated USB request
    if (!migrationBarrier.save(done)) { reason = "memory"; return false; }
    restartSoon("migration activated: restart");
    return true;
}

bool BenchHost::migrationAbortTarget(const uint8_t mid[16], const uint8_t* eph, uint8_t confirm[32],
                                    bool& hasConfirm, bool& duplicate, const char*& reason) {
    reason = "migration";
    hasConfirm = duplicate = false;
    if (!migrationBarrier.ready()) return false;
    const migration_state::Record record = migrationBarrier.record();
    if (memcmp(record.mid, mid, sizeof(record.mid))) return false;
    if (record.phase == migration_state::Phase::NONE || record.phase == migration_state::Phase::ABORTED) {
        // ABORTED with an identity digest is the source's recovery marker.
        if (record.phase == migration_state::Phase::NONE ? record.flags != 2 : nonzero(record.identityDigest)) return false;
        duplicate = true;
        memcpy(confirm, record.packageHash, 32);
        hasConfirm = nonzero(record.packageHash);
        // An earlier abort without eph kept the transfer key: a source that had
        // already exported can still get its "aborted" confirmation.
        if (!hasConfirm && eph && nonzero(record.privateKey)) {
            if (!signAborted(record.privateKey, eph, mid, confirm)) { reason = "signature"; return false; }
            hasConfirm = true;
        }
        if (record.phase == migration_state::Phase::NONE) return true;
    } else {
        if (record.phase != migration_state::Phase::RECEIVING && record.phase != migration_state::Phase::IMPORTING &&
            record.phase != migration_state::Phase::IMPORTED) return false;
        if (!eph && record.phase != migration_state::Phase::RECEIVING) return false;
        if (eph) {
            if (nonzero(record.peerPublic) && memcmp(record.peerPublic, eph, 32)) { reason = "signature"; return false; }
            if (!signAborted(record.privateKey, eph, mid, confirm)) { reason = "signature"; return false; }
            hasConfirm = true;
        }
        if (!migration_image::eraseTarget(memory)) { reason = "memory"; return false; }
        migration_state::Record aborted = {};
        aborted.phase = migration_state::Phase::ABORTED;
        memcpy(aborted.mid, mid, sizeof(aborted.mid));
        // The next receive_key replaces a kept transfer key with a fresh one.
        if (hasConfirm) memcpy(aborted.packageHash, confirm, sizeof(aborted.packageHash));
        else memcpy(aborted.privateKey, record.privateKey, sizeof(aborted.privateKey));
        if (!migrationBarrier.save(aborted)) { reason = "memory"; return false; }
    }
    migration_state::Record done = migrationBarrier.record();
    done.phase = migration_state::Phase::NONE;
    done.flags = 2;  // last target abort; retained HMAC makes reply idempotent
    if (!migrationBarrier.save(done)) { reason = "memory"; return false; }
    restartSoon("migration target aborted: restart");
    return true;
}

bool BenchHost::migrationAbortSource(const uint8_t mid[16], const uint8_t* confirm, bool& duplicate,
                                     const char*& reason) {
    reason = "migration";
    duplicate = false;
    if (!migrationBarrier.ready()) return false;
    migration_state::Record record = migrationBarrier.record();
    if (memcmp(record.mid, mid, sizeof(record.mid))) return false;
    if (record.phase == migration_state::Phase::NONE) {
        if (record.flags != 3) return false;
        duplicate = true; return true;
    }
    if (record.phase != migration_state::Phase::EXPORT && record.phase != migration_state::Phase::ABORTED) return false;
    if (!nonzero(record.privateKey)) return false;
    uint8_t confirmKey[32], packageKey[32];
    if (!confirm || !migration_crypto::derive(record.privateKey, record.peerPublic, mid, confirmKey, packageKey)) return false;
    sha2::wipe(packageKey, sizeof(packageKey));
    const bool valid = migration_crypto::verifyConfirmation(confirmKey, "aborted", mid, record.packageHash, confirm);
    sha2::wipe(confirmKey, sizeof(confirmKey));
    if (!valid) { reason = "signature"; return false; }
    if (record.phase == migration_state::Phase::EXPORT) {
        record.phase = migration_state::Phase::ABORTED;
        if (!migrationBarrier.save(record)) { reason = "memory"; return false; }
    }
    migrationExporter.clear();
    migration_state::Record done = {};
    done.phase = migration_state::Phase::NONE;
    done.flags = 3;  // last source abort
    memcpy(done.mid, mid, sizeof(done.mid));
    if (!migrationBarrier.save(done)) { reason = "memory"; return false; }
    restartSoon("migration source aborted: restart");
    return true;
}

const char* langName(ui::Lang lang) { return lang == ui::Lang::PL ? "PL" : lang == ui::Lang::UK ? "UK" : "EN"; }

void retain() {
    retained.lang = static_cast<uint8_t>(screenModel.language());
    retained.screen = static_cast<uint8_t>(screenModel.screen());
    retained.magic = RETAINED_MAGIC;
    retained.check = ~RETAINED_MAGIC;
}

// Stan stacji dla ekranu: wartości ze stanowiska (bez pomiaru napięcia) i z magazynu.
ui::Status screenStatus() {
    ui::Status s;
    const measure::LinkCounters& c = bench.link();
    const uint32_t nowS = serviceS();
    s.prep = bench.prep;
    s.silence = silenceAny();
    s.radioOk = !radioFault();
    s.channelJammed = channelJammed();
    s.stackOk = !stackFault();
    // Przeniesienie w toku: magazyn celowo zamknięty (freezeMigration, start z barierą), nie awaria pamięci.
    s.storeOk = stationStore.ok() || migrationFrozen();
    // Kontakt z odbiorcą: znany od ostatniej przyjętej wiadomości; bez niej dolne oszacowanie z czasu pracy.
    const store::Meta& m = stationStore.meta();
    s.contactKnown = storeOk && m.contactKnown && m.contactS >= startServiceS;
    s.contactS = storeOk && m.contactKnown ? nowS - m.contactS : nowS;
#if defined(WICI_POWER_SENSE)
    s.mains12 = powerMonitor.source() == power::Source::MAINS12;
    s.millivolts = powerMonitor.mainsMv();
    s.cellsMeasured = powerMonitor.measured();
    s.cellMillivolts = powerMonitor.cellsMv();
    s.replaceCells = powerMonitor.replaceCells();
    s.cellHoursKnown = cellEstimator.known();
    s.cellHours = cellEstimator.hours(s.replaceCells);
    s.mainsLow = powerMonitor.mainsLow();
    s.mainsHigh = powerMonitor.mainsHigh();
#else
    s.mains12 = true;
    s.millivolts = 0;                // stanowisko nie mierzy napięcia (INFO: mv = 0)
#endif
#if defined(WICI_POWER_OFF)
    s.powerOff = powerOffScreen();
#endif
    uint32_t oldest = 0;
    s.queued = storeOk ? static_cast<uint32_t>(stationStore.unsent(oldest)) : 0;
    s.queueAgeS = s.queued && nowS > oldest ? nowS - oldest : 0;
    s.newMessages = storeOk ? static_cast<uint32_t>(stationStore.unread()) : 0;
    s.rxOk = c.rxOk;
    s.rxBad = c.rxBad;
    s.txDatagrams = c.txDatagrams;
    s.txDrop = c.txDrop;
    s.deferrals = c.deferrals;
    s.debtMs = bench.debtRemainingMs();
    int32_t foffHz = 0;
    s.foffValid = radiocon::ok() && c.rxOk > 0 && radiocon::link().frequencyErrorHz(foffHz);
    s.foffHz = foffHz;
    s.version = WICI_FW_VERSION;
    s.name = stationName;
    s.prepKnown = journalOk && !stationJournal.prepCorrupt();
    s.prepEntries = stationJournal.prepEntries();
    // Licznik czasu pracy cofa się tylko po ZNISZCZ DANE: wtedy czas od wejścia jest nieznany.
    s.prepAgeKnown = s.prepEntries && counterS() >= stationJournal.prepAtS();
    s.prepAgeS = s.prepAgeKnown ? counterS() - stationJournal.prepAtS() : 0;
    s.prepConfig = stationJournal.prepChanges() & journal::PREP_CONFIG;
    s.prepConfigSha = stationJournal.prepConfigSha();
    const rnsnode::UsbStatus usb = rnsnode::usbStatus();
    s.computerHeard = computerHeard;
    s.computerS = computerHeard && counterS() > computerAtS ? counterS() - computerAtS : 0;
    s.usbIn = usb.counters.fromComputer;
    s.usbOut = usb.counters.toComputer;
    s.usbDrop = usb.counters.rxDropped + usb.counters.rxTooLarge + usb.counters.txDropped;
    return s;
}

// Rysuje tylko zmienione wiersze w buforze ekranu.
void updateScreen(bool force) {
    ui::Lines lines;
    screenModel.render(screenStatus(), lines);
#if !defined(WICI_HEADLESS)
    for (size_t i = 0; i < ui::LINES; ++i) {
        if (force || strcmp(lines.text[i], shown.text[i]) || lines.inverted[i] != shown.inverted[i]) {
            display.drawLine(static_cast<uint8_t>(i), lines.text[i], lines.inverted[i]);
        }
    }
#else
    (void)force;
#endif
    shown = lines;
    // Wysyła je pętla po 9 wierszy pikseli na obieg (display.refresh() w stationLoop).
}

void printScreen() {
    Serial.printf("{\"screen\":\"%s\",\"lang\":\"%s\",\"lines\":[", ui::screenName(screenModel.screen()), langName(screenModel.language()));
    for (size_t i = 0; i < ui::LINES; ++i) {
        Serial.print('"');
        jsonprint::text(Serial, shown.text[i]);
        Serial.printf("\"%s", i + 1 < ui::LINES ? "," : "");
    }
    Serial.print("],\"inverted\":[");
    for (size_t i = 0; i < ui::LINES; ++i) Serial.printf("%s%s", boolName(shown.inverted[i]), i + 1 < ui::LINES ? "," : "");
#if defined(WICI_HEADLESS)
    Serial.print("]}\n");
}
#else
    Serial.printf("],\"refreshes\":%lu}\n", static_cast<unsigned long>(display.refreshes()));
}

void printDisplay() {
    Serial.printf("{\"extcomin\":\"%s\",\"extcomin_ok\":%s,\"counter\":%lu,\"level\":%s,\"software_vcom\":%s,\"refreshes\":%lu,"
                  "\"cs\":%u,\"extcomin_pin\":%u,\"spi_hz\":%lu}\n",
                  platform::EXTCOMIN_SOURCE, boolName(display.extcominOk()), static_cast<unsigned long>(display.extcominCounter()),
                  boolName(display.extcominLevel()), boolName(display.softwareVcom()), static_cast<unsigned long>(display.refreshes()), board::DISPLAY_CS,
                  board::DISPLAY_EXTCOMIN, static_cast<unsigned long>(display.spiHz()));
}
#endif

const char* BenchHost::stationName() { return ::stationName; }

// Rekord ustawień w FRAM: a = język + 1, b = znaczniki (SETTINGS_FLAGS odróżnia je od numeru
// ekranu zapisywanego tam przez wcześniejsze wersje).
constexpr uint32_t SETTINGS_FLAGS = 0x100;
constexpr uint32_t SETTINGS_MUTED = 0x001;
constexpr uint32_t SETTINGS_OBJECT_SHIFT = 4;   // bity 4–6: obiekt wybrany z listy adresów
constexpr uint32_t SETTINGS_OBJECT_MASK = 0x070;

// Język i ekran w pamięci niezerowanej po każdej zmianie (restart programowy, watchdog); w FRAM
// język i wyciszenie przy ich zmianie (po włączeniu zasilania stacja zaczyna od wyboru języka z podpowiedzią).
void persistScreen() {
    if (!screenModel.takeChange() || destroyed) return;
    retain();
    const uint32_t lang = static_cast<uint32_t>(screenModel.language()) + 1;
    const uint32_t flags = SETTINGS_FLAGS | (screenModel.muted() ? SETTINGS_MUTED : 0) |
                           ((static_cast<uint32_t>(stationStore.selectedAddress()) << SETTINGS_OBJECT_SHIFT) & SETTINGS_OBJECT_MASK);
    const journal::SmallRecord& saved = stationJournal.settings();
    if (journalOk && (saved.a != lang || saved.b != flags) && !stationJournal.writeSettings(lang, flags)) journalFailed();
}

// Nazwa wyświetlana: 6 cyfr szesnastkowych skrótu tożsamości (oprogramowanie.md, "Tryby kryzysowe");
// bez stosu (brak FRAM, po ZNISZCZ DANE do restartu) z identyfikatora układu.
void setStationName() {
    if (rnsOk) {
        const uint8_t* h = rnsnode::identityHash();
        snprintf(stationName, sizeof(stationName), "WICI-%02X%02X%02X", h[0], h[1], h[2]);
    } else {
        uint32_t id[2];
        platform::chipId(id);
        snprintf(stationName, sizeof(stationName), "WICI-%06lX", static_cast<unsigned long>(id[0] & 0xFFFFFF));
    }
}

// Po włączeniu zasilania: wybór języka; po restarcie programowym: język i ekran sprzed restartu.
void beginScreen() {
    setStationName();
    const journal::SmallRecord& saved = stationJournal.settings();
    const ui::Lang savedLang = journalOk && saved.a >= 1 && saved.a <= ui_texts::LANGS ? static_cast<ui::Lang>(saved.a - 1) : ui::Lang::PL;
    if (retained.magic == RETAINED_MAGIC && retained.check == ~RETAINED_MAGIC && retained.lang < ui_texts::LANGS) {
        screenModel.restore(static_cast<ui::Lang>(retained.lang), static_cast<ui::Screen>(retained.screen));
        bench.log("screen restored after restart");
    } else {
        screenModel.start(savedLang);
        if (storeOk && !nodeRole()) app.powerOn();   // bez RTC: czas wyłączenia nieznany (oprogramowanie.md, "Czas")
    }
    // Wyciszenie dźwięku przetrwa także zanik zasilania (rekord ustawień w FRAM).
    screenModel.setMuted(journalOk && (saved.b & SETTINGS_FLAGS) && (saved.b & SETTINGS_MUTED));
    // Obiekt z listy adresów wybrany przed restartem albo wyłączeniem (po włączeniu kursor listy).
    if (journalOk && (saved.b & SETTINGS_FLAGS)) stationStore.selectAddress((saved.b & SETTINGS_OBJECT_MASK) >> SETTINGS_OBJECT_SHIFT);
    retain();
    updateScreen(true);
}

void pollButtons(uint32_t now) {
    if (now - buttonPollMs < BUTTON_POLL_MS) return;
    buttonPollMs = now;
    // Przeniesienie w toku (bariera w stanie przejściowym) zamraża panel poza pytaniem polecenia USB. Uszkodzona
    // albo nieczytelna bariera go nie zamraża: magazyn wtedy nie startuje, więc ekran ma tylko alarmy
    // i ZNISZCZ DANE, jedyną naprawę (oprogramowanie.md, „Pamięć FRAM”).
    const bool panel = !migrationBarrier.ready() || migrationBarrier.permitsTransmit() ||
                       screenModel.screen() == ui::Screen::CONFIRM;
    // Zmiana stanu dopiero po dwóch jednakowych próbkach (eliminacja drgań styków, około 20 ms).
    for (size_t i = 0; i < 4; ++i) {
        const bool is = pressed(buttons[i]);
        if (is == buttonSample[i] && is != buttonWas[i]) {
            if (is && panel)
                screenModel.down(static_cast<ui::Button>(i), now);
            else screenModel.up(static_cast<ui::Button>(i), now);
            buttonWas[i] = is;
        }
        buttonSample[i] = is;
    }
}

void syncButtons() {
    for (size_t i = 0; i < 4; ++i) buttonWas[i] = buttonSample[i] = pressed(buttons[i]);  // po poleceniu blokującym (CONDUCTED, PREP)
}

// Liczba z polecenia nasycona do `cap`, żeby rzutowanie ani mnożenie nie zawinęło wartości
// (np. TXPKT 1 260 dałoby długość 4); wartości ponad limit odrzuca potem kontrola zakresu.
// false, gdy tekst nie jest liczbą dziesiętną bez znaku.
bool parseArg(const char* text, uint32_t cap, uint32_t& out) {
    if (*text < '0' || *text > '9') return false;
    char* end = nullptr;
    const unsigned long value = strtoul(text, &end, 10);
    if (*end) return false;
    out = value > cap ? cap : static_cast<uint32_t>(value);
    return true;
}

void printError(const char* text) { Serial.printf("{\"error\":\"%s\"}\n", text); }

#if defined(WICI_MCU_SLEEP)
// Ramka w pierścieniu zadania odbioru wstrzymuje uśpienie, a po wybudzeniu sterownik radia liczy próbki od nowa
// (bez tego ramka odebrana w uśpieniu szłaby do rx_late); NAP i pętla czuwania.
const mcu_sleep::Hooks sleepHooks = {radiocon::rxPending, radiocon::resumed};
#if defined(WICI_STANDBY)
void printStandby();  // pętla czuwania, niżej
#endif

// NAP <ms>: jedno lekkie uśpienie MCU (platform::sleep) do pomiaru prądu w czuwaniu, tylko w trybie
// przygotowania i bez serii radiowej; zawsze z zegarem, bo EXTCOMIN ekranu (MCPWM) w uśpieniu stoi. W zwykłej
// pracy śpi pętla czuwania (standby.h, tylko v2), która w trybie przygotowania nie usypia. Budzi zegar po <ms> albo linia z board::SLEEP_WAKE (przycisk, CISZA, DIO1,
// na v2 też wyłącznik i laptop). Przed uśpieniem odpowiedź {"nap_ms":...} i opróżnienie portów USB; po
// wybudzeniu {"slept_ms":...,"cause":...,"line":...}. W uśpieniu MCU nie obsługuje USB, więc laptop może
// zgłosić błąd portu albo połączyć go od nowa; odpowiedź po wybudzeniu idzie wtedy w nowe połączenie.
void napCommand(const char* arg) {
    uint32_t ms = 0;
    if (!cmdargs::parseUint(arg, 1, 30000, ms)) { printError("NAP <1..30000 ms>"); return; }
    if (!bench.prep) { printError("preparation mode off: PREP 1"); return; }
    if (bench.busy()) { printError("busy: STOP first"); return; }
    Serial.printf("{\"nap_ms\":%lu}\n", static_cast<unsigned long>(ms));
    Serial.flush();
    SerialData.flush();
    const mcu_sleep::Result r = platform::sleep(ms, &sleepHooks);
    const char* line = r.line >= 0 ? board::SLEEP_WAKE[r.line].name : nullptr;
    Serial.printf("{\"slept_ms\":%lu,\"cause\":\"%s\",\"line\":%s%s%s}\n", static_cast<unsigned long>(r.sleptMs),
                  mcu_sleep::causeName(r.cause), line ? "\"" : "", line ? line : "null", line ? "\"" : "");
}
#endif

void printFram() {
    const fram::Id id = memory.identify();
    framOk = id.part != fram::Part::UNKNOWN;
    ledWrite(board::LED_FRAM, framOk && journalOk);  // jak przy starcie: FRAM i działający dziennik
    char hex[2 * fram::ID_BYTES + 1];
    for (size_t i = 0; i < fram::ID_BYTES; ++i) snprintf(hex + 2 * i, 3, "%02X", id.bytes[i]);
    Serial.printf("{\"fram\":\"%s\",\"id\":\"%s\",\"status\":\"0x%02X\",\"ok\":%s,\"volatile\":%s,",
                  fram::partName(id.part), hex, id.status, boolName(framOk), boolName(memory.VOLATILE));
#if defined(WICI_FRAM_PSRAM)
    // kept: the PSRAM image survived from before this start (software restart); false after power-on.
    Serial.printf("\"kept\":%s}\n", boolName(memory.kept()));
#else
    Serial.printf("\"spi_hz\":%lu}\n", static_cast<unsigned long>(board::FRAM_SPI_HZ));
#endif
}

void printInfo() {
    // Pola jak w INFO ze specyfikacji radia; napięcie jest zerowe, bo stanowisko go nie mierzy (v2 mierzy, power.h).
    // uptime_s to zegar z dziennika FRAM (ciągły między restartami), boot_s czas od startu.
    // Wiersz w częściach poniżej 256 znaków (Print::printf rdzenia nRF52, zob. printRns).
    const measure::LinkCounters& c = bench.link();
#if defined(WICI_POWER_SENSE)
    // v2: źródło i jego napięcie z pomiaru (power.h): AA ze średnią ogniw, 12V z pomiarem wejścia.
    const bool cells = powerMonitor.source() == power::Source::CELLS;
    const char* src = cells ? "AA" : "12V";
    const unsigned mv = cells ? powerMonitor.cellsMv() : powerMonitor.mainsMv();
#else
    const char* src = "USB";
    const unsigned mv = 0;
#endif
    Serial.printf("{\"contract\":2,\"profile\":\"%s\",\"radio\":\"%s\",\"mcu\":\"%s\",\"fw\":\"%s\","
                  "\"src\":\"%s\",\"mv\":%u,\"tx_wait_ms\":%lu,\"rx_ok\":%lu,\"rx_bad\":%lu,\"tx_drop\":%lu,\"restarts\":%lu,",
                  radiocon::PROFILE, radiocon::NAME, platform::MCU, WICI_FW_VERSION, src, mv, static_cast<unsigned long>(bench.debtRemainingMs()),
                  static_cast<unsigned long>(c.rxOk), static_cast<unsigned long>(c.rxBad), static_cast<unsigned long>(c.txDrop),
                  static_cast<unsigned long>(stationJournal.starts()));
    // channel_jammed: alarm zagłuszania kanału (R3-43); stanowisko pokazuje go przy roocie (R3-44).
    Serial.printf("\"bench\":\"%s\",\"prep\":%s,\"silence\":%s,\"radio_ok\":%s,\"channel_jammed\":%s,\"p1_ok\":%s,\"fram_ok\":%s,\"fram_volatile\":%s,"
                  "\"journal_ok\":%s,\"journal_resets\":%lu,",
                  BENCH, boolName(bench.prep),
                  boolName(silenceAny()), boolName(radiocon::ok()), boolName(channelJammed()), boolName(radiocon::p1Ok()), boolName(framOk),
                  boolName(memory.VOLATILE), boolName(journalOk), static_cast<unsigned long>(journalResets));
    radiocon::printProfile();
    Serial.printf("\"tx_power_dbm\":%d,\"uptime_s\":%lu,\"service_s\":%lu,\"boot_s\":%lu,\"screen\":\"%s\",\"lang\":\"%s\","
                  "\"name\":\"%s\",\"reset_reason\":\"0x%08lX\",",
                  radiocon::TX_POWER_DBM, static_cast<unsigned long>(counterS()), static_cast<unsigned long>(serviceS()),
                  static_cast<unsigned long>(platform::uptimeMs() / 1000), ui::screenName(screenModel.screen()), langName(screenModel.language()),
                  stationName, static_cast<unsigned long>(platform::resetReason()));
    Serial.printf("\"rns_state\":\"%s\",\"entropy_ok\":%s,", STACK_STATE_NAMES[static_cast<size_t>(stackState)], boolName(entropyHealthy));
    // Łącze stosu, odbiór w tle i pętla (plan interfejsu LoRa, L6); bez zadania odbioru liczniki zadania są zerowe.
    const radiocon::RxTaskInfo rx = radiocon::rxTaskInfo();
    Serial.printf("\"link\":\"%s\",\"rx_task\":%s,\"rx_armed\":%s,\"rx_ready_ms\":%ld,\"loop_max_ms\":%lu,\"rx_task_loops\":%lu,"
                  "\"rx_service_max_ms\":%lu,\"rx_stalled\":%s,\"rx_mode_lost\":%lu,\"lock_timeouts\":%lu,\"lock_misses\":%lu,",
                  linkName(), boolName(rx.running), boolName(rx.armed), static_cast<long>(rxReadyMs), static_cast<unsigned long>(loopMaxMs),
                  static_cast<unsigned long>(rx.loops), static_cast<unsigned long>((rx.serviceMaxUs + 999) / 1000), boolName(rxStalled),
                  static_cast<unsigned long>(rx.modeLost), static_cast<unsigned long>(platform::radioLockTimeouts()),
                  static_cast<unsigned long>(rx.lockMisses));
    Serial.printf("\"store_ok\":%s,\"register\":%u,\"inbox\":%u,\"head\":%lu,",
                  boolName(storeOk), static_cast<unsigned>(storeOk ? stationStore.requestCount() : 0),
                  static_cast<unsigned>(storeOk ? stationStore.messageCount() : 0), static_cast<unsigned long>(storeOk ? stationStore.head() : 0));
    char usb[rnsnode::USB_JSON_SIZE];
    rnsnode::usbJson(usb, sizeof(usb));
    Serial.print(usb);   // pola węzła stanowiska (interfejs Reticulum przez USB)
    Serial.printf(",\"computer_s\":%ld,", computerHeard ? static_cast<long>(counterS() - computerAtS) : -1L);
    Serial.printf("\"usb_data\":%s,\"usb_in\":%lu,\"usb_out\":%lu,\"usb_rejected\":%lu,\"usb_boot\":\"%s\",\"wdt_s\":%lu,"
                  "\"board\":\"%s\"}\n",
                  boolName(protocol.isConnected()), static_cast<unsigned long>(protocol.stats().linesIn),
                  static_cast<unsigned long>(protocol.stats().linesOut),
                  static_cast<unsigned long>(protocol.stats().rejected), protocol.bootId(), static_cast<unsigned long>(WDT_TIMEOUT_S), BOARD_NAME);
}

// Wejścia w tryb przygotowania (JOURNAL): licznik, licznik czasu przy wejściu, zmiany.
void printPrepLog(char* out, size_t size) {
    snprintf(out, size, "\"prep_entries\":%lu,\"prep_at_s\":%lu,\"prep_changes\":%lu,\"prep_config_sha\":\"%04X\","
             "\"prep_restarted\":%s,\"prep_corrupt\":%s",
             static_cast<unsigned long>(stationJournal.prepEntries()), static_cast<unsigned long>(stationJournal.prepAtS()),
             static_cast<unsigned long>(stationJournal.prepChanges()), static_cast<unsigned>(stationJournal.prepConfigSha()),
             boolName(stationJournal.prepRestarted()), boolName(stationJournal.prepCorrupt()));
}

void printJournal() {
    const journal::SmallRecord& d = stationJournal.debt();
    const journal::SmallRecord& k = stationJournal.clock();
    // Trzy części poniżej 256 znaków (zob. printRns).
    Serial.printf("{\"journal_ok\":%s,\"debt_seq\":%lu,\"debt_ms\":%lu,\"debt_written_at_s\":%lu,\"debt_records\":%lu,",
                  boolName(journalOk), static_cast<unsigned long>(d.seq), static_cast<unsigned long>(d.a),
                  static_cast<unsigned long>(d.b), static_cast<unsigned long>(stationJournal.debtValid()));
    Serial.printf("\"tx_wait_ms\":%lu,\"clock_seq\":%lu,\"uptime_s\":%lu,\"skip_s\":%lu,\"restarts\":%lu,\"event_seq\":%lu,"
                  "\"max_debt_ms\":%lu,\"journal_resets\":%lu,",
                  static_cast<unsigned long>(bench.debtRemainingMs()), static_cast<unsigned long>(k.seq),
                  static_cast<unsigned long>(counterS()), static_cast<unsigned long>(skipS), static_cast<unsigned long>(stationJournal.starts()),
                  static_cast<unsigned long>(stationJournal.eventSeq()), static_cast<unsigned long>(bench.maxDebtMs()),
                  static_cast<unsigned long>(journalResets));
    char prepLog[200];
    printPrepLog(prepLog, sizeof(prepLog));
    Serial.printf("%s}\n", prepLog);
}

// Start dziennika: licznik czasu pracy z przeskokiem 60 s zapisany przed pierwszą ramką i pierwszym
// rekordem, dług do odczekania albo nowy dziennik z największym długiem.
void beginJournal() {
    journalOk = framOk && stationJournal.begin() && stationJournal.startClock();
    if (!journalOk) return;
    counterBaseS = stationJournal.counterAtStart();
    skipS = stationJournal.skipS();
    startServiceS = serviceS();
    bench.attach(&stationJournal, counterS);
    uint32_t debtMs = stationJournal.debt().a;
    if (stationJournal.debtFresh()) {
        // radio.md, "Dostęp do kanału": bez poprawnego rekordu odczekać największy możliwy dług,
        // założyć nowy dziennik i zliczyć zdarzenie w diagnostyce.
        debtMs = bench.maxDebtMs();  // 12 x najdłuższa seria łącza układu
        journalResets = 1;
        stationJournal.writeDebt(debtMs, counterS());
        bench.log("debt journal missing: new journal, max debt");
    }
    bench.restoreDebt(debtMs);
    char text[48];
    snprintf(text, sizeof(text), "start %lu, debt %lu ms", static_cast<unsigned long>(stationJournal.starts()), static_cast<unsigned long>(debtMs));
    bench.log(text);
    // Tryb pracy do badań EMC wraca po restarcie bez trybu przygotowania (measure.h).
    if (stationJournal.emc()) bench.emcResume(stationJournal.emc());
}

void printButtons() {
    Serial.print("{\"buttons\":{");
    for (size_t i = 0; i < 4; ++i) {
        Serial.printf("\"%s\":%s%s", buttonNames[i], boolName(pressed(buttons[i])), i < 3 ? "," : "");
    }
#if defined(WICI_BOARD_N1)
    // Stan linii panelu N1 (krok A3 uruchomienia): true = zwarte do masy.
    Serial.printf("},\"silence_switch\":%s,\"prep_button\":%s,\"silence\":%s,\"prep\":%s,\"alarm_led\":%s}\n",
                  boolName(silenceSwitch()), boolName(pressed(board::BTN_PREP)), boolName(silenceAny()),
                  boolName(bench.prep), boolName(alarmLedOn));
#else
    Serial.println("}}");
#endif
}

void printHelp() {
    Serial.print("{\"commands\":[\"HELP\",\"INFO\"");
    Serial.print(radiocon::helpCommands());
    Serial.print(",\"PREP <0|1>\",\"SILENCE <0|1>\",\"TXCW <s> [CONDUCTED]\",\"TXPKT <n> <len> [<ms>] [ZEROS|ONES] [CONDUCTED]\","
                 "\"RX [<len>]\",\"RXPER\",\"FOFF [<hz>]\",\"P1RX\",\"P1TX <hex>\",\"P1\",\"EMC [<s> <len>|0]\",\"STOP\",\"LOG [<n>]\",\"JOURNAL\",\"BENCH\","
                 "\"FRAM\",\"BTN\","
#if !defined(WICI_BENCH_B) && !defined(WICI_L0) && !defined(WICI_V2)
                 "\"LED <1-4> <0|1>\","  // stanowisko B, L0 i v2 (DevKitC) nie mają diod stanu
#endif
                 "\"SCREEN\",\"KEY <UP|DOWN|OK|BACK> [ms]\",\"REQ <n> [<text bytes>]\","
#if !defined(WICI_HEADLESS)
                 "\"DISPLAY\",\"VCOM <0|1>\","
#endif
                 "\"REBOOT\",\"STORE\",\"USB <json>\",\"APP\",\"LINK <0|1>\",\"RNS\",\"ANNOUNCE\",\"HACK [0]\""
#if defined(WICI_BOARD_N1)
                 ",\"LED 5 <0|1>\",\"BUZZ [<ms>] [<hz>]\",\"VTEST\",\"DISPLAY <hz>\""
#endif
#if defined(WICI_MCU_SLEEP)
                 ",\"NAP <ms>\""
#endif
#if defined(WICI_STANDBY)
                 ",\"STANDBY\""
#endif
#if defined(WICI_POWER_SENSE)
                 ",\"POWER\""
#endif
#if defined(WICI_RNS_CORE)
                 ",\"RNS SELFTEST\""
#endif
    );
    Serial.print(platform::helpCommands());
    Serial.println("]}");
}

// Argumenty po poleceniu (najwięcej MAX_ARGS słów: TXPKT ma pięć); zwraca liczbę słów albo
// MAX_ARGS + 1, gdy słów jest więcej.
constexpr size_t MAX_ARGS = 5;
size_t splitArgs(char* text, char* words[]) {
    size_t n = 0;
    for (char* word = strtok(text, " "); word; word = strtok(nullptr, " ")) {
        if (n == MAX_ARGS) return MAX_ARGS + 1;
        words[n++] = word;
    }
    return n;
}

bool lastIsConducted(char* words[], size_t& n) {
    if (n && !strcmp(words[n - 1], "CONDUCTED")) { --n; return true; }
    return false;
}

void printApp() {
    const station::Stats& s = app.stats();
    // Części poniżej 256 znaków (zob. printRns).
    Serial.printf("{\"link\":%s,\"in_flight\":%u,\"sent\":%lu,\"delivered\":%lu,\"failed\":%lu,\"received\":%lu,\"rejected\":%lu,",
                  boolName(linkAuto), static_cast<unsigned>(app.inFlight()), static_cast<unsigned long>(s.sent),
                  static_cast<unsigned long>(s.delivered), static_cast<unsigned long>(s.failed), static_cast<unsigned long>(s.received),
                  static_cast<unsigned long>(s.rejected));
    uint32_t oldest = 0;
    const size_t unsent = stationStore.unsent(oldest), items = screenHost.itemCount();   // poza printf: kolejność wywołań
    Serial.printf("\"skipped\":%lu,\"bulletins_skipped\":%lu,\"inbox_full\":%lu,\"evicted\":%lu,\"intents\":%u,\"unsent\":%u,"
                  "\"next\":%d,\"test_paused\":%s,\"items\":%u}\n",
                  static_cast<unsigned long>(s.skipped), static_cast<unsigned long>(s.bulletinsSkipped),
                  static_cast<unsigned long>(s.inboxFull), static_cast<unsigned long>(s.evicted),
                  static_cast<unsigned>(stationStore.activeIntents()), static_cast<unsigned>(unsent), app.nextToSend(),
                  boolName(app.testPaused()), static_cast<unsigned>(items));
}

#if defined(WICI_RNS_CORE)
uint32_t selftestMicros() { return static_cast<uint32_t>(micros()); }

// RNS SELFTEST: wszystkie próby samotestu rdzenia z czasem w µs, wiersz JSON na próbę i wynik
// (README, „Samotest rdzenia na płytce”). Trwa kilka sekund; pętla stacji w tym czasie stoi.
void printSelftest() {
    coreselftest::Result results[coreselftest::COUNT];
    const bool ok = coreselftest::run(results, coreselftest::COUNT, selftestMicros);
    for (const coreselftest::Result& r : results) {
        Serial.printf("{\"selftest\":\"%s\",\"ok\":%s,\"us\":%lu}\n", r.name, boolName(r.ok), static_cast<unsigned long>(r.us));
    }
    Serial.printf("{\"selftest_ok\":%s,\"entropy_ok\":%s,\"version\":\"%s\"}\n", boolName(ok), boolName(entropyHealthy),
                  WICI_FW_VERSION);
}
#endif

// Stan stosu Reticulum: tablice, pula pamięci, system plików FRAM, liczniki interfejsu P1.
void printRns() {
    const rnsnode::Status s = rnsnode::status();
    char address[2 * store::HASH + 1], identity[2 * store::HASH + 1], iface[rnsnode::INTERFACE_JSON_SIZE];
    hexstr::encode(rnsnode::address(), store::HASH, address);
    hexstr::encode(rnsnode::identityHash(), store::HASH, identity);
    rnsnode::interfaceJson(iface, sizeof(iface));
    // Wiersz ma ponad 256 znaków, a Print::printf rdzenia Adafruit nRF52 formatuje do bufora 256 B
    // (dłuższy wynik wypisuje ze śmieciami): części poniżej 256 znaków i opis interfejsu przez print.
    Serial.printf("{\"rns\":%s,\"online\":%s,\"address\":\"%s\",\"identity\":\"%s\",\"identity_new\":%s,\"identity_lost\":%s,\"paths\":%u,",
                  boolName(rnsOk), boolName(s.online), address, identity, boolName(s.identityNew), boolName(s.identityLost),
                  static_cast<unsigned>(s.paths));
    Serial.printf("\"hashes\":%u,\"announce_table\":%u,\"receipts\":%u,\"pool\":%u,\"pool_used\":%u,\"pool_peak\":%u,"
                  "\"fs_files\":%u,\"fs_used\":%u,\"fs_capacity\":%u,",
                  static_cast<unsigned>(s.packetHashes), static_cast<unsigned>(s.announceTable), static_cast<unsigned>(s.receiptsPending),
                  static_cast<unsigned>(s.poolSize), static_cast<unsigned>(s.poolUsed), static_cast<unsigned>(s.poolPeak),
                  static_cast<unsigned>(s.fsFiles), static_cast<unsigned>(s.fsUsedBytes), static_cast<unsigned>(s.fsCapacityBytes));
    Serial.printf("\"sent\":%lu,\"received\":%lu,\"unproven\":%lu,\"delivered\":%lu,\"timed_out\":%lu,\"announces_seen\":%lu,",
                  static_cast<unsigned long>(s.packetsSent), static_cast<unsigned long>(s.packetsReceived),
                  static_cast<unsigned long>(s.packetsUnproven), static_cast<unsigned long>(s.delivered),
                  static_cast<unsigned long>(s.timedOut), static_cast<unsigned long>(s.announcesSeen));
    Serial.printf("\"announced\":%lu,\"announce_next_s\":%ld,\"wait_ms\":%lu,\"bitrate\":%lu,",
                  static_cast<unsigned long>(announcePolicy.count()),
                  announcePolicy.scheduled() ? static_cast<long>(announcePolicy.nextS() - counterS()) : -1L,
                  static_cast<unsigned long>(s.queueWaitMs), static_cast<unsigned long>(s.bitrate));
    Serial.print(iface);
    char usb[rnsnode::USB_JSON_SIZE];
    rnsnode::usbJson(usb, sizeof(usb));
    Serial.print(",");
    Serial.print(usb);
    // Zapas stosu zadania odbioru (stacja L0; -1 bez zadania) i wolna sterta ESP32-S3 (-1 na nRF52840).
    Serial.printf(",\"computer_s\":%ld,\"rx_stack_free\":%ld,\"heap_size\":%ld,\"heap_free\":%ld,\"heap_min\":%ld}\n",
                  computerHeard ? static_cast<long>(counterS() - computerAtS) : -1L, static_cast<long>(radiocon::rxTaskInfo().stackFree),
                  static_cast<long>(platform::heapSize()), static_cast<long>(platform::heapFree()), static_cast<long>(platform::heapMinFree()));
}

void printStore() {
    const config::Config& c = stationStore.config();
    const store::Meta& m = stationStore.meta();
    const store::Diagnostics& d = stationStore.diagnostics();
    char epoch[2 * store::EPOCH + 1];
    hexstr::encode(m.epoch, store::EPOCH, epoch);
    // Części poniżej 256 znaków (zob. printRns); adres z laptopa z sekwencjami ucieczki.
    Serial.printf("{\"store_ok\":%s,\"configured\":%s,\"config_seq\":%lu,\"role\":\"%s\",\"identity_saved\":%s,", boolName(storeOk),
                  boolName(stationStore.configured()), static_cast<unsigned long>(c.seq),
                  c.role == config::Role::NODE ? "wezel" : "stacja", boolName(stationStore.identitySaved()));
    jsonprint::field(Serial, "address", stationStore.address());   // obiekt wybrany na ekranie
    Serial.printf(",\"addresses\":%u,\"selected\":%u,\"receiver\":\"%s\",\"phrases\":%u,\"stations\":%u,",
                  static_cast<unsigned>(stationStore.addressCount()), static_cast<unsigned>(stationStore.selectedAddress()),
                  m.receiver == config::BACKUP ? "backup" : "main", c.phraseCount, c.stations);
    Serial.printf("\"epoch\":\"%s\",\"head\":%lu,\"min\":%lu,\"tomb_floor\":%lu,\"register\":%u,\"inbox\":%u,\"unread\":%u,",
                  epoch, static_cast<unsigned long>(stationStore.head()), static_cast<unsigned long>(stationStore.minEvent()),
                  static_cast<unsigned long>(m.tombFloor), static_cast<unsigned>(stationStore.requestCount()),
                  static_cast<unsigned>(stationStore.messageCount()), static_cast<unsigned>(stationStore.unread()));
    Serial.printf("\"corrupt_slots\":%lu,\"replayed\":%lu,\"scrubbed\":%lu,\"config_corrupt\":%s,"
                  "\"usb_synced\":%s,\"usb_stored\":%lu,\"usb_overflow\":%lu,\"usb_resends\":%lu}\n",
                  static_cast<unsigned long>(d.corruptSlots), static_cast<unsigned long>(d.replayed), static_cast<unsigned long>(d.scrubbed),
                  boolName(d.configCorrupt), boolName(protocol.synced()), static_cast<unsigned long>(protocol.stats().stored),
                  static_cast<unsigned long>(protocol.stats().overflow), static_cast<unsigned long>(protocol.stats().resends));
}

// REGISTER: stan każdego wpisu rejestru stacji z indeksu w RAM, jeden wiersz JSON na wpis (bez odczytu
// FRAM i bez zmian), potem wiersz z liczbą wpisów. W próbach przy stole sprawdza doręczenie decyzji
// do każdego zgłoszenia bez wnioskowania z liczników APP.
void printRegister() {
    static const char* const STAGES[] = {"saved", "sending", "delivered", "received", "cancelled"};
    size_t count = 0;
    for (size_t slot = 0; storeOk && slot < store::REGISTER_SLOTS; ++slot) {
        const store::RequestIndex& r = stationStore.request(slot);
        if (!r.used()) continue;
        ++count;
        const uint8_t stage = static_cast<uint8_t>(r.stage);
        Serial.printf("{\"slot\":%u,\"number\":\"%04u\",\"id\":\"%08lx\",\"type\":%u,\"revision\":%u,\"stage\":\"%s\","
                      "\"decision\":%u,\"decision_revision\":%u,\"attempts\":%u,\"sent_once\":%s,\"read\":%s}\n",
                      static_cast<unsigned>(slot), static_cast<unsigned>(r.number()), static_cast<unsigned long>(r.idPrefix),
                      static_cast<unsigned>(r.type), static_cast<unsigned>(r.rMax), stage < 5 ? STAGES[stage] : "?",
                      static_cast<unsigned>(r.decision), static_cast<unsigned>(r.decisionRev), static_cast<unsigned>(r.attempts),
                      boolName(r.flags & store::SENT_ONCE), boolName(r.flags & store::READ_MAX));
    }
    Serial.printf("{\"register\":%u,\"store_ok\":%s}\n", static_cast<unsigned>(count), boolName(storeOk));
}

// REQ <n> [<text bytes>]: n REQUEST messages through the button path (station::Station::create: the same
// SA1 encoding, register and queue as the wizard) with category 0, 1 person, urgency 0 and the selected
// address, for bench trials (W10: 50 requests in a few seconds, also on a board without buttons). Like KEY
// it stands in for the buttons; sa1_bytes is the SA1 length of the last request.
void requestCommand(char* words[], size_t n) {
    uint32_t count = 0;
    int32_t textBytes = -1;
    if (!cmdargs::parseRequest(words, n, sa1::TEXT_MAX, count, textBytes)) { printError("REQ <1-100> [<0-96 text bytes>]"); return; }
    if (!storeOk) { printError("store not ready"); return; }
    Serial.print("{\"numbers\":[");
    uint32_t created = 0;
    uint16_t number = 0;
    station::Result result = station::Result::STORED;
    while (created < count && result == station::Result::STORED) {
        char text[sa1::TEXT_MAX + 1];
        cmdargs::requestText(created + 1, textBytes, text, sizeof(text));
        result = app.create(0, 1, 0, text, number);
        if (result == station::Result::STORED) Serial.printf("%s%u", created++ ? "," : "", number);
    }
    size_t sa1Bytes = 0;
    store::Request r;
    for (size_t slot = 0; created && slot < store::REGISTER_SLOTS; ++slot) {
        if (stationStore.request(slot).used() && stationStore.request(slot).number() == number && stationStore.readRequest(slot, r))
            sa1Bytes = r.sa1Length;
    }
    Serial.printf("],\"created\":%lu,\"sa1_bytes\":%u", static_cast<unsigned long>(created), static_cast<unsigned>(sa1Bytes));
    if (result != station::Result::STORED) Serial.printf(",\"error\":\"%s\"", station::resultName(result));
    Serial.print("}\n");
    screenChanged();
}

void handle(char* cmd) {
    // USB <wiersz JSON>: wiersz protokołu danych podany przez port diagnostyki (próby z jednym portem);
    // treść zostaje w oryginalnej wielkości liter.
    if (!strncasecmp(cmd, "USB ", 4)) {
        if (!storeOk) { printError("store not ready"); return; }
        if (!protocol.acceptsInput()) { printError("usb output busy"); return; }
        protocol.handleLine(cmd + 4, millis());
        return;
    }
    for (char* p = cmd; *p; ++p) *p = static_cast<char>(toupper(static_cast<unsigned char>(*p)));
    char* arg = strchr(cmd, ' ');
    if (arg) *arg++ = '\0';
    char* words[MAX_ARGS];
    const size_t n = arg ? splitArgs(arg, words) : 0;
    if (n > MAX_ARGS) { printError("too many arguments"); return; }
    if (!strcmp(cmd, "INFO")) printInfo();
    else if (radiocon::handle(cmd, words, n)) return;
    else if (platform::handle(cmd, words, n)) return;
    else if (!strcmp(cmd, "PREP") && n == 1) {
        // Na stacji tryb przygotowania włącza przycisk pod naklejką serwisową; na stanowisku
        // zastępuje go polecenie potwierdzone przyciskiem OK w ciągu 30 s.
        bool on = false;
        if (!cmdargs::parseFlag(words[0], on)) printError("PREP <0|1>");
        else if (on && !bench.prep && !bench.confirm()) {
            bench.log("PREP not confirmed");
            printError("PREP not confirmed by OK");
        } else {
            applyPrep(on, "");
            Serial.printf("{\"prep\":%s}\n", boolName(bench.prep));
        }
    } else if (!strcmp(cmd, "SILENCE") && n == 1) {
        bool on = false;  // jak przełącznik CISZA (na płytce N1 do następnego przełączenia)
        if (!cmdargs::parseFlag(words[0], on)) { printError("SILENCE <0|1>"); return; }
        setSwitchSilence(on, " (command)");
        // until_restart: polecenie zastępuje przełącznik tylko w RAM; po restarcie decyduje przełącznik CISZA.
        Serial.printf("{\"silence\":%s,\"switch\":%s,\"until_restart\":true}\n", boolName(silenceAny()), boolName(switchSilence));
    } else if (!strcmp(cmd, "TXCW")) {
        size_t count = n;
        const bool conducted = lastIsConducted(words, count);
        uint32_t seconds = 0;
        if (count != 1 || !parseArg(words[0], 1000, seconds)) printError("TXCW <s> [CONDUCTED]");
        else {
            const char* error = bench.txcw(seconds, conducted);
            if (error) printError(error);
        }
    } else if (!strcmp(cmd, "TXPKT")) {
        size_t count = n;
        const bool conducted = lastIsConducted(words, count);
        testframe::Fill fill = testframe::Fill::PN9;  // ZEROS / ONES: wypełnienie ramek wzorcowych
        if (count && !strcmp(words[count - 1], "ZEROS")) { fill = testframe::Fill::ZEROS; --count; }
        else if (count && !strcmp(words[count - 1], "ONES")) { fill = testframe::Fill::ONES; --count; }
        uint32_t frames = 0, length = 0, interval = 0;
        if (count < 2 || count > 3 || !parseArg(words[0], 0xFFFF, frames) || !parseArg(words[1], 0xFF, length) ||
            (count == 3 && !parseArg(words[2], 3600000, interval))) {
            printError("TXPKT <n> <len> [<ms>] [ZEROS|ONES] [CONDUCTED]");
        } else {
            const char* error = bench.txpkt(static_cast<uint16_t>(frames), static_cast<uint8_t>(length), interval, conducted, fill);
            if (error) printError(error);
        }
    } else if (!strcmp(cmd, "RX") && n <= 1) {
        uint32_t value = p1::MAX_PACKET_BYTES;
        if (n && !parseArg(words[0], 0xFF, value)) { printError("RX [<len>]"); return; }
        const uint8_t length = static_cast<uint8_t>(value);
        const char* error = bench.rxStart(length);
        if (error) printError(error);
        else Serial.printf("{\"rx\":true,\"len\":%u}\n", length);
        radiocon::printState();
    } else if (!strcmp(cmd, "RXPER")) bench.rxper();
    else if (!strcmp(cmd, "P1RX")) {
        const char* error = bench.p1rxStart();
        if (error) printError(error);
        else Serial.println("{\"p1rx\":true}");
    } else if (!strcmp(cmd, "P1TX") && n == 1) {
        // Datagram szesnastkowo (1..600 B); identyfikator losuje stacja.
        static uint8_t data[p1frame::MAX_DATAGRAM];
        const size_t hexLength = strlen(words[0]);
        if (hexLength % 2 || hexLength < 2 || hexLength > 2 * p1frame::MAX_DATAGRAM) { printError("P1TX <hex of 1..600 B>"); return; }
        for (size_t i = 0; i < hexLength / 2; ++i) {
            const char pair[3] = {words[0][2 * i], words[0][2 * i + 1], '\0'};
            uint32_t value = 0;
            if (!isxdigit(static_cast<unsigned char>(pair[0])) || !cmdargs::parseUint(pair, 0, 0xFF, value, 16)) {
                printError("P1TX: not hex");
                return;
            }
            data[i] = static_cast<uint8_t>(value);
        }
        const char* error = bench.p1send(data, hexLength / 2);
        if (error) printError(error);
        else Serial.printf("{\"p1tx\":\"queued\",\"len\":%u,\"fragments\":%u}\n", static_cast<unsigned>(hexLength / 2),
                           p1frame::fragmentCount(hexLength / 2));
    } else if (!strcmp(cmd, "P1")) bench.printLink();
    else if (!strcmp(cmd, "FOFF")) {
        if (n == 1) {
            int32_t hz = 0;
            if (!cmdargs::parseInt(words[0], -2000000, 2000000, hz)) { printError("FOFF [<hz>]"); return; }
            const char* error = bench.foff(hz);
            if (error) { printError(error); return; }
        }
        bench.printFoff();
    } else if (!strcmp(cmd, "EMC")) {
        // EMC: stan; EMC 0: koniec (rekord w dzienniku skasowany); EMC <s> <len>: start w trybie przygotowania.
        if (n == 1) {
            uint32_t zero = 1;
            if (!cmdargs::parseUint(words[0], 0, 0, zero)) { printError("EMC [<s> <len>|0]"); return; }
            const char* error = bench.emcStop();   // rekord został w dzienniku: tryb wróci po restarcie
            if (error) { printError(error); return; }
        } else if (n == 2) {
            uint32_t seconds = 0, length = 0;
            if (!cmdargs::parseUint(words[0], 1, measure::EMC_PERIOD_MAX_S, seconds) || !cmdargs::parseUint(words[1], 0, 255, length)) {
                printError("EMC [<s> <len>|0]");
                return;
            }
            const char* error = bench.emcStart(seconds, static_cast<uint8_t>(length));
            if (error) { printError(error); return; }
        } else if (n) { printError("EMC [<s> <len>|0]"); return; }
        bench.printEmc();
    } else if (!strcmp(cmd, "STOP")) {
        const char* emcError = bench.emcStop();  // STOP kończy też tryb EMC
        bench.stop();
        if (emcError) Serial.printf("{\"stop\":true,\"emc_error\":\"%s\"}\n", emcError);
        else Serial.println("{\"stop\":true}");
        radiocon::printState();
    } else if (!strcmp(cmd, "LOG")) {
        uint32_t count = 16;
        if (n && !cmdargs::parseUint(words[0], 1, 64, count)) { printError("LOG [<1-64>]"); return; }
        bench.printLog(count);
    } else if (!strcmp(cmd, "JOURNAL")) printJournal();
    else if (!strcmp(cmd, "BENCH")) bench.printStatus();
    else if (!strcmp(cmd, "FRAM")) printFram();
    else if (!strcmp(cmd, "BTN")) printButtons();
    else if (!strcmp(cmd, "LED") && n == 2) {
        uint32_t index = 0;
        bool on = false;
        const bool valid = cmdargs::parseUint(words[0], 1, 5, index) && cmdargs::parseFlag(words[1], on);
#if defined(WICI_BOARD_N1)
        if (valid && index == 5) {  // dioda alarmu N1; obowiązuje do następnej zmiany powodu migania
            ledManual = true;
            alarmLed(on);
            Serial.printf("{\"led\":5,\"on\":%s}\n", boolName(alarmLedOn));
            return;
        }
#endif
        if (valid && index <= 4 && leds[index - 1] >= 0) {
            ledWrite(leds[index - 1], on);
            Serial.printf("{\"led\":%lu,\"on\":%s}\n", static_cast<unsigned long>(index), boolName(on));
        } else printError(leds[0] >= 0 ? "LED <1-4> <0|1>" : "LED 5 <0|1>");
    } else if (!strcmp(cmd, "SCREEN")) printScreen();
    else if (!strcmp(cmd, "KEY") && (n == 1 || n == 2)) {
        // Przycisk z portu USB (do prób bez dotykania płytki); drugi argument to czas przytrzymania [ms];
        // odpowiedź jak SCREEN po odświeżeniu.
        const char* const names[] = {"UP", "DOWN", "OK", "BACK"};
        size_t index = 0;
        while (index < 4 && strcmp(words[0], names[index])) ++index;
        if (index == 4) { printError("KEY <UP|DOWN|OK|BACK> [ms]"); return; }
        const uint32_t now = millis();
        uint32_t held = 0;
        if (n == 2 && !cmdargs::parseUint(words[1], 0, 60000, held)) { printError("KEY <UP|DOWN|OK|BACK> [<0-60000 ms>]"); return; }
        screenModel.down(static_cast<ui::Button>(index), now - held);
        if (held) screenModel.tick(now);
        screenModel.up(static_cast<ui::Button>(index), now);
        persistScreen();
        updateScreen(false);
        printScreen();
    }
#if defined(WICI_BOARD_N1)
    else if (!strcmp(cmd, "DISPLAY") && n == 1) {
        // Zegar SPI ekranu do prób z analizatorem na J11; do restartu. Odpowiedź po pełnym przerysowaniu.
        uint32_t hz = 0;
        if (!cmdargs::parseUint(words[0], 125000, sharp::SPI_HZ, hz)) { printError("DISPLAY <125000..2000000>"); return; }
        display.spiHz(hz);
        updateScreen(true);
        // Kawałki po 9 wierszy z przerwą: magistrala wolna dla zadania odbioru między nimi.
        while (display.refresh()) delay(1);
        printDisplay();
    } else if (!strcmp(cmd, "BUZZ") && n <= 2) {
        uint32_t ms = 500, hz = board::BUZZER_HZ;
        if ((n >= 1 && !cmdargs::parseUint(words[0], 0, 5000, ms)) || (n == 2 && !cmdargs::parseUint(words[1], 100, 10000, hz))) {
            printError("BUZZ [<0..5000 ms>] [<100..10000 Hz>]");
            return;
        }
        beep(ms, hz);
        Serial.printf("{\"buzz_ms\":%lu,\"hz\":%lu}\n", static_cast<unsigned long>(ms), static_cast<unsigned long>(hz));
    } else if (!strcmp(cmd, "VTEST")) platform::printVtest();
#endif
#if defined(WICI_MCU_SLEEP)
    else if (!strcmp(cmd, "NAP") && n == 1) napCommand(words[0]);
#endif
#if defined(WICI_STANDBY)
    else if (!strcmp(cmd, "STANDBY") && n == 0) printStandby();
#endif
#if defined(WICI_POWER_SENSE)
    else if (!strcmp(cmd, "POWER") && n == 0) printPower();
#endif
    else if (!strcmp(cmd, "REQ")) requestCommand(words, n);
#if !defined(WICI_HEADLESS)
    else if (!strcmp(cmd, "DISPLAY")) printDisplay();
#endif
    else if (!strcmp(cmd, "CHANNEL")) {
        // Ustawienie pomiarowe przy zagłuszaniu (kandydaci z rozdziału 6 specyfikacji): ponowny CAD przed HACK
        // i dłuższe odroczenia; tylko RAM, po restarcie wyłączone. Bez argumentów: stan.
        uint32_t cadRetry = 0, longDefer = 0;
        if (n == 2 && cmdargs::parseUint(words[0], 0, 1, cadRetry) && cmdargs::parseUint(words[1], 0, 1, longDefer))
            bench.setChannelTrial(cadRetry, longDefer);
        else if (n) { printError("CHANNEL [<cad 0|1> <odroczenia 0|1>]"); return; }
        Serial.printf("{\"hack_cad_retry\":%s,\"max_deferrals\":%u}\n", boolName(bench.hackCadRetry()),
                      static_cast<unsigned>(bench.maxDeferrals()));
    }
    else if (!strcmp(cmd, "HACK")) {
        uint32_t zero = 1;
        if (n > 1 || (n == 1 && !cmdargs::parseUint(words[0], 0, 0, zero))) { printError("HACK [0]"); return; }
        if (n) {
            bench.resetHackStats();
            if (wiciShelter) wiciShelter->resetBeaconStats();
            wiciHopAuth.resetStats();
        }
        // Sprawdzanie podpisów BEACON-ów poza torem HACK: pola tylko na stacji WICI-Link z rodzicem (ESP32-S3;
        // na nRF52840 wiersz zostaje poniżej 256 znaków, zob. printRns).
        // Kolejka przekaźnika: odmowy DATA bez wolnego gniazda (bez HACK) w górę i w dół, nowe koperty przyjęte
        // do gniazda K1 sąsiada i do miejsc K2, zajęte gniazda i z nich gniazda K1.
        // Ramki do tej stacji odrzucone przed łączem (każda rola): nadawca bez klucza w priority_keys, zły tag pary.
        char beacon[384] = "";
        const wici_hop_auth::Stats& h = wiciHopAuth.stats();
        int used = snprintf(beacon, sizeof(beacon), ",\"hop_no_key\":%lu,\"hop_tag_bad\":%lu",
                            static_cast<unsigned long>(h.noKey), static_cast<unsigned long>(h.tagBad));
        const wici_radio::BeaconStats b = wiciShelter ? wiciShelter->beaconStats() : wici_radio::BeaconStats();
        if (wiciShelter && used > 0 && static_cast<size_t>(used) < sizeof(beacon)) {
            const wici_hop::QueueStats& q = wiciShelter->queueStats();
            snprintf(beacon + used, sizeof(beacon) - used, ",\"beacon_checks\":%lu,\"beacon_check_ms_last\":%lu,\"beacon_check_ms_max\":%lu,"
                     "\"beacon_dropped\":%lu,\"beacon_stack_free\":%ld,\"proofs_dropped\":%u,"
                     "\"queue_full_up\":%lu,\"queue_full_down\":%lu,\"queue_k1_admitted\":%lu,"
                     "\"queue_k2_admitted\":%lu,\"queue_pending\":%u,\"queue_k1_pending\":%u",
                     static_cast<unsigned long>(b.checks), static_cast<unsigned long>(b.lastMs),
                     static_cast<unsigned long>(b.maxMs), static_cast<unsigned long>(b.dropped),
                     static_cast<long>(beaconcheck::stackFree()), static_cast<unsigned>(wiciShelter->proofsDropped()),
                     static_cast<unsigned long>(q.fullUp), static_cast<unsigned long>(q.fullDown),
                     static_cast<unsigned long>(q.admittedK1), static_cast<unsigned long>(q.admittedK2),
                     static_cast<unsigned>(wiciShelter->queuePending()),
                     static_cast<unsigned>(wiciShelter->queuePendingK1()));
        }
        bench.printHack(beacon);
    }
    else if (!strcmp(cmd, "STORE")) printStore();
    else if (!strcmp(cmd, "REGISTER") && n == 0) printRegister();
    else if (!strcmp(cmd, "APP")) printApp();
    else if (!strcmp(cmd, "LINK") && n == 1) {
        if (!cmdargs::parseFlag(words[0], linkAuto)) printError("LINK <0|1>");
        else printApp();
    }
#if defined(WICI_RNS_CORE)
    else if (!strcmp(cmd, "RNS") && n == 1 && !strcmp(words[0], "SELFTEST")) printSelftest();
#endif
    else if (!strcmp(cmd, "RNS")) printRns();
    else if (!strcmp(cmd, "ANNOUNCE")) {
        // Ogłoszenie na polecenie: wychodzi przy najbliższym obiegu, poza ciszą radiową i z kodem IFAC.
        if (!host.announce()) printError("rns not running");
        else printRns();
    }
#if !defined(WICI_HEADLESS)
    else if (!strcmp(cmd, "VCOM") && n == 1) {
        bool on = false;
        if (!cmdargs::parseFlag(words[0], on)) { printError("VCOM <0|1>"); return; }
#if defined(WICI_BOARD_N1)
        // EXTMODE panelu na N1 jest na stałe w stanie wysokim: bit VCOM nic by nie zmienił.
        printError("VCOM: EXTMODE tied high on N1");
#else
        display.softwareVcom(on);  // przewody: tylko przy pinie EMD (EXTMODE) w stanie niskim
        printDisplay();
#endif
    }
#endif
    else if (!strcmp(cmd, "REBOOT")) {
        // Restart programowy: pamięć niezerowana zostaje, więc ekran i język wracają (jak po watchdogu).
        if (rnsOk) rnsnode::persist();   // tablice stosu w FRAM przed restartem
        Serial.println("{\"reboot\":true}");
        Serial.flush();
        delay(20);
        platform::reboot();
    } else if (!strcmp(cmd, "HELP") || !*cmd) printHelp();
    else {
        // Słowo polecenia ma do 1399 znaków (bufor wiersza): przez print, nie przez Print::printf (zob. printRns).
        Serial.print("{\"error\":\"unknown\",");
        jsonprint::field(Serial, "cmd", cmd);
        Serial.print("}\n");
    }
}

void pollSerial() {
    static bool overflow = false;  // wiersz dłuższy niż bufor: odrzucony w całości, nie wykonany ucięty
    while (Serial.available()) {
        const char c = static_cast<char>(Serial.read());
        if (c == '\n' || c == '\r') {
            line[lineLength] = '\0';
            if (overflow) printError("line too long");
            else if (lineLength) { handle(line); syncButtons(); }
            lineLength = 0;
            overflow = false;
        } else if (lineLength < sizeof(line) - 1) {
            line[lineLength++] = c;
        } else {
            overflow = true;
        }
    }
}

// Stos Reticulum: tożsamość i tablice w FRAM, zegar stosu z licznika czasu pracy; kod IFAC
// z konfiguracji (bez niego interfejs P1 nie nadaje). Tożsamość: znacznik w rekordzie formatu
// FRAM; brak klucza przy znaczniku zostawia stację bez stosu (blad_pamieci). Ogłoszenie startowe po 0–120 s.
void beginStack() {
    // Wpis o źródle entropii przy każdym starcie z niezdrowym odczytem: także ze stacją z tożsamością
    // i bez FRAM.
    if (!entropyHealthy) bench.log(entropyTimeout ? "entropy source not responding" : "entropy source failed health test");
    if (!migrationBarrier.permitsTransmit()) {
        stackState = migrationBarrier.ready() ? StackState::HALTED : StackState::UNAVAILABLE;
        applySilence();
        bench.log("rns not started: migration barrier active or unavailable");
        return;
    }
    if (!framOk || !journalOk || !storeOk) {
        stackState = StackState::UNAVAILABLE;
        bench.log("rns not started: FRAM, journal or store unavailable");
        return;
    }
    rnsnode::Hooks hooks;
    hooks.packet = onPacket;
    hooks.receipt = onReceipt;
    hooks.log = onStackLog;
    const config::Config& c = stationStore.config();
    applyReceivers();   // przed startem: porządkowanie tablic przy starcie nie usuwa wpisów odbiorcy
    rnsnode::setNode(c.role == config::Role::NODE && stationStore.configured());
    applySilence();
    // Klucz tożsamości powstaje z generatora stacji: bez zdrowego ziarna nowej tożsamości nie tworzymy
    // (zapisana tożsamość nie zależy od ziarna). Klucz bez znacznika po zaniku zasilania też czeka.
    if (!entropyHealthy && !stationStore.identitySaved()) {
        stackState = StackState::ENTROPY_FAILED;
        bench.log("rns not started: no healthy seed for a new identity");
        return;
    }
#if defined(WICI_RNS_CORE)
    // Samotest kryptografii rdzenia przed tożsamością (core_selftest.h): przy niezgodności stos nie startuje.
    // Czas samotestu w dzienniku (tools/board_selftest.py go odczytuje): o tyle później startują stos i radio.
    coreselftest::Result results[coreselftest::QUICK];
    const uint64_t selftestStartMs = platform::uptimeMs();
    if (!coreselftest::run(results, coreselftest::QUICK, selftestMicros)) {
        stackState = StackState::SELFTEST_FAILED;
        for (const coreselftest::Result& r : results) {
            if (r.ok) continue;
            char text[64];
            snprintf(text, sizeof(text), "rns not started: core selftest %s failed", r.name);
            bench.log(text);
        }
        return;
    }
    char selftestText[48];
    snprintf(selftestText, sizeof(selftestText), "core selftest ok %lu ms",
             static_cast<unsigned long>(platform::uptimeMs() - selftestStartMs));
    bench.log(selftestText);
#endif
    uint8_t seed[32];
    stationRandom(seed, sizeof(seed));
    rnsOk = rnsnode::begin(memory, benchRadio, c.ifac, static_cast<uint64_t>(counterS()) * 1000, stationStore.identitySaved(), seed, hooks);
    sha2::wipe(seed, sizeof(seed));
    if (!rnsOk) {
        const bool lost = rnsnode::status().identityLost;
        stackState = lost ? StackState::IDENTITY_LOST : StackState::START_FAILED;
        bench.log(lost ? "rns not started: identity lost (destroy data)" : "rns start failed");
        return;
    }
    stackState = StackState::RUNNING;
    // Znacznik także po starcie z kluczem bez znacznika (zanik zasilania między zapisem klucza a znacznikiem).
    // Przed znacznikiem rekordy początkowe liczników kopert: przy zapisanej tożsamości pusty obszar
    // liczników jest utratą danych i Counter::begin go odrzuca (envelope_counter.h).
    if (!stationStore.identitySaved() && !envelope::startCounters(memory)) bench.log("envelope counters not started");
    else if (!stationStore.setIdentitySaved()) bench.log("identity flag not saved");
    uint32_t random = 0;
    stationRandom(reinterpret_cast<uint8_t*>(&random), sizeof(random));
    announcePolicy.begin(counterS(), random);
    bench.log(rnsnode::node() ? "rns started as receiving station node" : rnsnode::status().identityNew ? "rns started, new identity" : "rns started");
}

void beginWici() {
    if (!numberedConfigured()) return;
    if (!rnsOk || bench.linkFraming() != radiolink::Framing::RNODE) {
        stackState = StackState::START_FAILED;
        bench.log("wici link unavailable: identity or SX1262 radio");
        return;
    }
    const config::Config& c = stationStore.config();
    if (!wiciBudget.begin(c.network.id, c.network.station)) {
        stackState = StackState::START_FAILED;
        bench.log("wici airtime ledger unavailable");
        return;
    }
    uint8_t privateKey[framfs::KEY_BYTES] = {};
    if (!framfs::loadKey(memory, privateKey)) {
        stackState = StackState::IDENTITY_LOST;
        bench.log("wici identity unavailable");
        return;
    }
    const char* failure = nullptr;
    if (!wiciHopAuth.begin(c.network.id, c.network.station, privateKey, c.priorityKeys, c.priorityKeyCount)) {
        failure = "wici neighbor authentication unavailable";
    } else if (c.role == config::Role::NODE) {
        wiciRoot = new (wiciRootSpace) wici_gateway::Root(memory, wiciUsb, wiciAir,
                            c.network.id, c.network.station, c.ifac, privateKey,
                            c.priorityKeys, c.priorityKeyCount, c.behind, c.behindCount);
        // The root epoch is the durable start count.
        if (!wiciRoot->begin(static_cast<uint16_t>(stationJournal.starts()))) failure = "wici root binding failed";
    } else {
        const uint16_t receivers[2] = {c.receivers[0].number, c.receivers[1].number};
        uint8_t publicKeys[2][32];
        memcpy(publicKeys[0], c.receivers[0].key, 32);
        memcpy(publicKeys[1], c.receivers[1].key, 32);
        const uint8_t* rootEd25519 = nullptr;
        bool plannedKey = false, backupKey = !c.network.backupParent;
        for (uint8_t i = 0; i < c.priorityKeyCount; ++i) {
            if (c.priorityKeys[i].station == c.network.root) rootEd25519 = c.priorityKeys[i].ed25519;
            plannedKey |= c.priorityKeys[i].station == c.network.parent;
            backupKey |= c.priorityKeys[i].station == c.network.backupParent;
        }
        if (!rootEd25519 || !plannedKey || !backupKey) {
            failure = "wici neighbor signing key missing from station card";
        } else if (beaconcheck::REQUIRED && !beaconcheck::worker()) {
            failure = "wici beacon check task unavailable";
        } else {
            wiciShelter = new (wiciShelterSpace) wici_radio::Shelter(memory,
                         {c.network.id, c.network.station, c.network.root,
                          c.network.parent, c.network.backupParent}, c.network.ttl, receivers, c.ifac,
                         privateKey, publicKeys, onWiciAdmit, nullptr,
                         wiciAir, wiciRandom, nullptr, c.behind, c.behindCount, rootEd25519,
                         wiciBeaconKey, &c, c.priorityKeys, c.priorityKeyCount);
            wiciShelter->setActiveReceiver(onWiciActive);
            if (!wiciShelter->begin()) failure = "wici station durable state unavailable";
            else {
                wiciShelter->onDelivery(onWiciDelivery, nullptr);
                // Podpisy BEACON-ów sprawdza zadanie na drugim rdzeniu (wymagane w obrazach z radiem WICI-Link,
                // wyżej); w obrazach bez zadania (symulator, testy) Shelter sprawdza na miejscu.
                wiciShelter->useBeaconCheck(beaconcheck::worker(), wiciClockMs);
            }
        }
    }
    sha2::wipe(privateKey, sizeof(privateKey));
    if (failure) {
        stackState = StackState::START_FAILED;
        bench.log(failure);
        return;
    }
    bench.onRawFrame(onWiciRaw, nullptr);
    if (!bench.setRawLora(true)) {
        stackState = StackState::START_FAILED;
        bench.log("wici raw radio mode unavailable");
        return;
    }
    wiciActive = true;
    wiciBeaconBurst(millis());
    wiciLastBeaconMs = 0;
    wiciAdvertisedParent = wiciScheduledParent = 0;
    wiciAdvertisedRank = wiciScheduledRank = 0xFFFF;
    bench.log(wiciRoot ? "wici root ready" : "wici station ready");
    logWiciCleared();
}

// Niepewny zapis FRAM wyłącza moduł WICI-Link (ready() == false). Łącze milczy (bez BEACON, HACK
// i przyjęć, root odmawia ramek z laptopa), a moduł co 10 s czyta FRAM od nowa (begin()). Utrata
// i powrót dają po jednym wpisie w dzienniku; bez restartu, więc bez pętli restartów.
void pollWiciRecovery(uint32_t now) {
    constexpr uint32_t RETRY_MS = 10000;
    static bool down = false;
    static uint32_t retryMs = 0;
    static StackState before = StackState::RUNNING;   // stan stosu sprzed utraty, przywracany po powrocie
    if (wiciReady()) {
        if (down) {
            down = false;
            stackState = before;
            bench.log("wici durable state recovered");
            logWiciCleared();
            // Stacje wracają do rodzica z planu po nowym BEACON-ie; root nie czeka na zwykły termin.
            if (wiciRoot && wiciUsb.open()) wiciRootBurst(now);
        }
        return;
    }
    if (!down) {
        down = true;
        retryMs = now;
        before = stackState;
        stackState = StackState::START_FAILED;   // alarm brak_lacznosci
        bench.log("wici durable state uncertain: link silent, FRAM re-read every 10 s");
        if (wiciShelter) wiciShelter->cancelOwn();   // warstwa aplikacji dostaje Failed i ponawia
        return;
    }
    if (now - retryMs < RETRY_MS) return;
    retryMs = now;
    const config::Config& c = stationStore.config();
    if (!wiciBudget.ready()) wiciBudget.begin(c.network.id, c.network.station);
    if (wiciRoot && !wiciRoot->ready()) wiciRoot->begin(static_cast<uint16_t>(stationJournal.starts()));
    if (wiciShelter && !wiciShelter->ready()) {
        wiciShelter->cancelOwn();
        wiciShelter->begin();
    }
}

// Ziarno generatora stacji: 48 B entropii ze źródła sprzętowego i identyfikator układu jako nonce
// (na ESP32-S3 przed konfiguracją ADC pomiaru VTEST, platform.h).
// Odczyt bez testu zdrowia (drbg::healthy) jest powtarzany do trzech razy; generator dostaje ziarno także
// po trzeciej odmowie (identyfikatory zgłoszeń, opóźnienia), ale stos nie tworzy wtedy tożsamości (beginStack).
void seedGenerator() {
    uint8_t entropy[drbg::SEED_ENTROPY];
    uint32_t id[2];
    for (int attempt = 0; attempt < 3 && !entropyHealthy; ++attempt) {
        const bool answered = platform::entropy(entropy, sizeof(entropy));
        entropyTimeout = entropyTimeout || !answered;
        entropyHealthy = answered && drbg::healthy(entropy, sizeof(entropy));
    }
    platform::chipId(id);
    generator.seed(entropy, sizeof(entropy), reinterpret_cast<const uint8_t*>(id), sizeof(id));
    sha2::wipe(entropy, sizeof(entropy));
}

}  // namespace

// Bajty losowe łącza P1 (odroczenia, identyfikatory datagramów) z generatora stacji.
void measure::randomBytes(uint8_t* out, size_t count) { stationRandom(out, count); }

void stationSetup() {
    seedGenerator();
#if !defined(WICI_HEADLESS)
    pinMode(board::DISPLAY_CS, OUTPUT);  // CS ekranu aktywny stanem wysokim: najpierw w stan niski
    digitalWrite(board::DISPLAY_CS, LOW);
#endif
#if defined(WICI_BOARD_N1)
    pinMode(board::DISPLAY_DISP, OUTPUT);  // ekran wyłączony do wyczyszczenia jego pamięci
    digitalWrite(board::DISPLAY_DISP, LOW);
#endif
    for (int16_t pin : leds) {
        if (pin >= 0) pinMode(static_cast<uint8_t>(pin), OUTPUT);
        ledWrite(pin, false);
    }
#if defined(WICI_BOARD_N1)
    for (int16_t pin : buttons) pinMode(static_cast<uint8_t>(pin), INPUT);  // podciągnięcia na płytce
    beginPanel();
#else
    for (int16_t pin : buttons) {
        if (pin >= 0) pinMode(static_cast<uint8_t>(pin), INPUT_PULLUP);
    }
#endif
#if defined(WICI_STANDBY)
    pinMode(board::USB_LAPTOP, INPUT);  // R75 do 3,3 V; pętla czuwania czyta linię przed pierwszym uśpieniem
#endif
    radiocon::attach(bench);
    radiocon::begin();  // CS radia w stan nieaktywny
#if defined(WICI_FRAM_PSRAM)
    // First large PSRAM allocation of every start, so a software restart gets the same block back.
    memory.begin(static_cast<uint8_t*>(ps_malloc(fram::RamMemory::BLOCK)));
#else
    memory.begin();
#endif
    platform::beginBus();
    // Dwa interfejsy CDC ACM z deskryptorami IAD (radio.md, "USB do laptopa"): diagnostyka i dane.
#if defined(ARDUINO_ARCH_NRF52)
    Serial.setStringDescriptor("WICI diagnostyka");
    SerialData.setStringDescriptor("WICI dane");
    Serial.begin(115200);
    SerialData.begin(115200);
    if (TinyUSBDevice.mounted()) {  // host zdążył wyliczyć urządzenie z jednym interfejsem
        TinyUSBDevice.detach();
        delay(10);
        TinyUSBDevice.attach();
    }
#else
    // ESP32-S3: USB-OTG z TinyUSB; rdzeń uruchamia Serial (interfejs 0) i USB przed setup(), a oba
    // interfejsy są w deskryptorze od startu. Nazwy interfejsów ustala rdzeń ("TinyUSB CDC", "TinyUSB CDC2").
    SerialData.begin(115200);
#endif
    delay(50);
    radiocon::start();  // LED2 świeci dopiero po zapisanym i (CC1120) skalibrowanym P1
    radiocon::startRxTask();  // stacja L0: odbiór w tle od tej chwili; dalej pętla dotyka układu pod blokadą
    framOk = memory.identify().part != fram::Part::UNKNOWN;
    // The marker must be read before the journal clock, debt, event log or
    // Store::begin() can write to a frozen export/import snapshot.
    const bool migrationKnown = framOk && migrationBarrier.begin();
    const bool normalBoot = migrationKnown && migrationBarrier.permitsTransmit();
    if (migrationKnown && !normalBoot) bench.prep = true;  // resume frozen transfer without a journal write
    if (normalBoot) beginJournal();
    else if (framOk) (void)stationJournal.begin();  // read-only, for explicit ZNISZCZ DANE recovery
    ledWrite(board::LED_FRAM, framOk && journalOk);  // LED3 świeci dopiero z działającym dziennikiem
    if (normalBoot && journalOk) {
        stationStore.now(serviceS());
        const store::Begin begun = stationStore.begin();
        storeOk = begun == store::Begin::OK || begun == store::Begin::NEW;
        // ZNISZCZ DANE przerwane i dokończone w begin() skasowało zegar: licznik czasu od nowa.
        if (stationJournal.counterAtStart() < counterBaseS && stationJournal.startClock()) {
            counterBaseS = stationJournal.counterAtStart();
            skipS = stationJournal.skipS();
            startServiceS = serviceS();
            stationStore.now(serviceS());
        }
        char text[40];
        snprintf(text, sizeof(text), "store: %s", store::beginName(begun));
        bench.log(text);
    }
    if (framOk && !migrationKnown) bench.log("migration barrier corrupt or unavailable");
#if defined(WICI_FRAM_PSRAM)
    if (framOk && !memory.kept()) bench.log("FRAM image in PSRAM cleared: new station after power-on");
#endif
    applySilence();
    protocol.begin();
    beginStack();
    beginWici();
    if (storeOk && !nodeRole()) app.stationEvent(store::RESTART, stationJournal.starts());
    // Restart po configure w trybie przygotowania: tryb wraca (wpis w dzienniku jak przy wejściu).
    // Po włączeniu zasilania pamięć RTC ma przypadkowe słowa, więc wymagany jest też znacznik retained.
    const bool resumePrep = retained.prepResume == PREP_RESUME && retained.magic == RETAINED_MAGIC &&
                            retained.check == ~RETAINED_MAGIC;
    retained.prepResume = 0;
    if (resumePrep && normalBoot) applyPrep(true, " after configure restart");
    bench.onDatagram(onDatagram, nullptr);
    bench.onTxDone(onTxDone, nullptr);
    // Łącze stosu w odbiorze od startu, przed ekranem (radio niezależne od ekranu, gotowość ≤60 s).
    if (radioWorks() && !bench.linkRxStart() && rnsOk) rxReadyMs = static_cast<int32_t>(platform::uptimeMs());
#if !defined(WICI_HEADLESS)
    const bool extcominOk = display.begin();  // CLEAR czyści pamięć ekranu
#if defined(WICI_BOARD_N1)
    // Bez EXTCOMIN z licznika panel dostałby składową stałą (EXTMODE na stałe wysoki): zostaje wyłączony.
    if (extcominOk) digitalWrite(board::DISPLAY_DISP, HIGH);
    else bench.log("display off: EXTCOMIN timer failed");
#else
    if (!extcominOk) bench.log("EXTCOMIN timer failed");
#endif
#endif
    // Bez magazynu ekran nie ma kreatora ani wiadomości, ale alarmy i ZNISZCZ DANE działają. Przeniesienie
    // w toku zamyka magazyn celowo: ekran trybu przygotowania bez alarmu blad_pamieci (usb-protocol.md).
    screenHost.setMigrationFrozen(migrationFrozen());
    if (storeOk) screenModel.attach(&screenHost);
    else screenModel.attachAlarms(&screenHost);
    beginScreen();
    syncButtons();
    if (platform::resetByWatchdog()) bench.log("restart by watchdog");
    platform::beginWatchdog(WDT_TIMEOUT_S);
}

// Czas obiegu pętli do loop_max_ms (INFO).
struct PassTimer {
    uint32_t startMs = millis();
    ~PassTimer() {
        const uint32_t ms = millis() - startMs;
        if (ms > loopMaxMs) loopMaxMs = ms;
    }
};

// HACK albo sprawdzony BEACON bieżącego rodzica przyspiesza jedną wiadomość po nieudanych próbach
// (station::Station::parentHeard); kilka zdarzeń w jednym przeglądzie to jedno przyspieszenie.
void pollParentContact() {
    static uint32_t hacks = 0, beacons = 0;
    if (!wiciShelter) return;
    if (wiciShelter->parentHacks() != hacks) {
        hacks = wiciShelter->parentHacks();
        app.parentHeard(true);
    }
    if (wiciShelter->parentBeacons() != beacons) {
        beacons = wiciShelter->parentBeacons();
        app.parentHeard(false);
    }
}

void stationLoop() {
    PassTimer passTimer;
    static uint32_t lastBeat = 0;
    static bool beat = false;
    static bool reported = false;
    static bool radioLed = false;
    const uint32_t now = millis();
    platform::feedWatchdog();
    platform::uptimeMs();  // licznik 64-bitowy liczy przejścia przez zero przy każdym obiegu
    bench.debtRemainingMs();   // odczekany dług gaśnie, zanim millis() przejdzie przez 2^31 ms
#if defined(WICI_POWER_OFF)
    if (pollShutdown(now)) return;
#endif
    if (now - lastBeat >= 500) {
        lastBeat = now;
        beat = !beat;
        ledWrite(board::LED_HEARTBEAT, beat);
    }
    // rxArmed: odbiór stosu uzbrojony; polecenia diagnostyczne, tryb przygotowania, EMC i halt (rnsOk) go kasują.
    const bool armed = rnsOk && bench.stackRxArmed();
    radiocon::setRxArmed(armed);
    if (armed && rxReadyMs < 0) rxReadyMs = static_cast<int32_t>(platform::uptimeMs());
    // LED2: radio gotowe; zapis przy zmianie, więc LED 2 z portu obowiązuje do następnej zmiany.
    static uint32_t radioCheckMs = 0;
    if (now - radioCheckMs >= radiocon::CHECK_MS && !bench.transmitting()) {
        radioCheckMs = now;
        // Kontrola i ponowne uzbrojenie odbioru pod jedną blokadą radia (zadanie odbioru pomija wtedy obiegi).
        platform::RadioLock lock(measure::RADIO_LOCK_WAIT_MS);
        if (radiocon::check()) {
            bench.log("radio check: receive re-armed (reconfigured or left RX)");
            bench.linkRxStart();  // odbiór stosu wraca od razu po rekonfiguracji (P1 i LoRa)
        }
    }
    rxStalled = radiocon::rxStalled(bench.transmitting(), now);
    if (wiciRoot) bench.probeChannel(now);   // R3-46: root sprawdza kanał także bez ruchu (alarm zagłuszania)
    const bool radio = radioWorks();
    if (radio != radioLed) {
        radioLed = radio;
        ledWrite(board::LED_RADIO, radio);
    }
    screenHost.setRadioFault(radioFault(), channelJammed());     // alarm radio_awaria (oprogramowanie.md, ekran główny); także tryb EMC i zadanie odbioru
    screenHost.setStackFault(stackFault());     // alarm brak_lacznosci
    const bool usb = Serial;  // CDC otwarty przez hosta
    ledWrite(board::LED_USB, usb);
    if (usb && !reported) {  // jednorazowy raport po otwarciu portu
        reported = true;
        printInfo();
        radiocon::report();
        printFram();
        printJournal();
    }
    if (!usb) reported = false;
    static uint32_t lastClock = 0;
    if (journalOk && !destroyed && now - lastClock >= CLOCK_WRITE_MS) {
        lastClock = now;
        if (!stationJournal.writeClock(counterS())) journalFailed();
    }
    bench.p1Ready = radio;
    // Także przy układzie uznanym za niesprawny w trakcie nośnej albo serii (np. polecenie RADIO):
    // koniec TXCW i TXPKT po czasie nie może czekać na odpowiedź układu.
    if (radiocon::ok() || bench.transmitting()) bench.poll();
    if (rnsOk && !numberedConfigured()) {
        rnsnode::loop(now);
        pollAnnounce();
    }
    // WICI-Link durable timestamps use the monotonic counter: serviceS() can step back after a restart.
    if (wiciActive) pollWiciRecovery(now);
    if (wiciActive && wiciShelter && wiciReady()) wiciShelter->poll(now, counterS());
    // Pierwszy BEACON po zmianie rodzica lub rangi: najwcześniej 60 s po poprzednim, z losowym 0–4 s, żeby
    // rodzeństwo, które usłyszało ten sam BEACON rodzica, nie nadawało razem. Zmianą rangi jest dopiero
    // przesunięcie o co najmniej RANK_STEP (wici_beacon::rankMoved). Bez rangi (brak świeżego BEACON-u
    // rodzica) stacja nie nadaje BEACON-ów.
    if (wiciActive && wiciShelter) {
        const uint16_t parent = wiciShelter->routes().parent(), rank = wiciShelter->routes().rank(counterS());
        if (rank != 0xFFFF &&
            (parent != wiciAdvertisedParent || wici_beacon::rankMoved(rank, wiciAdvertisedRank)) &&
            (parent != wiciScheduledParent || wici_beacon::rankMoved(rank, wiciScheduledRank))) {
            wiciScheduledParent = parent;
            wiciScheduledRank = rank;
            const uint32_t earliest = wici_beacon::jittered(now, wiciLastBeaconMs, wiciLastBeaconMs != 0,
                                                            wiciRandom(nullptr));
            if (static_cast<int32_t>(wiciNextBeaconMs - earliest) > 0) wiciNextBeaconMs = earliest;
        }
    }
    if (wiciActive && linkAuto && !bench.silence && !bench.transmitting() &&
        static_cast<int32_t>(now - wiciNextBeaconMs) >= 0) {
        // Root bez otwartego portu KISS i moduł bez trwałego stanu odmawiają BEACON-u (Root::beacon, Shelter::beacon).
        const bool accepted = wiciReady() &&
                              (wiciRoot ? wiciRoot->beacon() : wiciShelter && wiciShelter->beacon(counterS()));
        if (accepted) {
            wiciLastBeaconMs = now;
            if (wiciShelter) {
                wiciAdvertisedParent = wiciScheduledParent = wiciShelter->routes().parent();
                wiciAdvertisedRank = wiciScheduledRank = wiciShelter->routes().rank(counterS());
            }
            ++wiciBeacons;
            const uint32_t jitter = wiciRandom(nullptr);
            wiciNextBeaconMs = now + (wiciBeacons < 3 ? 120000u + jitter % 4001u :
                                                       1440000u + jitter % 720001u);
        } else {
            // Odmowa (brak rangi, cisza, zajęte radio, limit ogłoszeń, port roota zamknięty): bez podpisu
            // i bez numeru seq (Air::accepts). Ponowienie za 5 s z tym samym losowym przesunięciem, żeby
            // rodzeństwo nie zsynchronizowało się na ponowieniach.
            wiciNextBeaconMs = wici_beacon::jittered(now + 5000u, wiciLastBeaconMs, wiciLastBeaconMs != 0,
                                                     wiciRandom(nullptr));
        }
    }
    static uint32_t lastApp = 0;
    if (storeOk && now - lastApp >= APP_POLL_MS) {  // przegląd rejestru co 100 ms, nie w każdym obiegu
        lastApp = now;
        stationStore.now(serviceS());
        storeWork = stationStore.maintain();   // gniazda starej epoki po ZAMKNIJ ZDARZENIE (jedna transakcja na obieg)
        if (linkAuto && radiocon::ok() && !nodeRole()) {
            pollParentContact();
            app.poll();
        }
    }
    pollSerial();
    pollButtons(now);
#if defined(WICI_BOARD_N1)
    pollPanel(now);
#endif
#if defined(WICI_POWER_SENSE)
    pollPower(now);
#endif
    screenModel.tick(now);
    persistScreen();
    static uint32_t lastScreen = 0;
    if (screenDirty || now - lastScreen >= SCREEN_POLL_MS) {
        screenDirty = false;
        lastScreen = now;
        updateScreen(false);
    }
#if !defined(WICI_HEADLESS)
    displayPending = display.refresh() > 0;  // dalsze kawałki po 9 wierszy (sharp::LINES_PER_REFRESH), jeden na obieg
    display.maintain(now);
#endif
    // Interfejs danych: otwarcie portu wysyła sync, zamknięcie odrzuca niepełny wiersz. Bez magazynu
    // protokół też odpowiada (zapis kończy się odmową "memory"), żeby laptop nie czekał bez odpowiedzi.
    // Węzeł stanowiska poza trybem przygotowania: ramki KISS do komputera stanowiska zamiast protokołu.
    static bool kissWas = false;
    const bool dataOpen = SerialData;
    const bool kiss = kissMode();
    if (dataOpen != dataWas || kiss != kissWas) {
        if (kissWas) {
            if (wiciRoot) wiciRoot->setUsbOpen(false);
            else rnsnode::usbOpen(false);
        }
        else if (dataWas) protocol.disconnected();
        if (kiss) {
            if (wiciRoot) {
                wiciRoot->setUsbOpen(dataOpen);
                if (dataOpen) wiciRootBurst(now);   // root BEACON-uje tylko z otwartym portem (może dać HACK)
            }
            else rnsnode::usbOpen(dataOpen);
        }
        else if (dataOpen) protocol.connected(now);
        dataWas = dataOpen;
        kissWas = kiss;
    }
    if (dataOpen) {
        if (kiss) {
            char chunk[64];
            while (SerialData.available()) {
                size_t n = 0;
                while (n < sizeof(chunk) && SerialData.available()) chunk[n++] = static_cast<char>(SerialData.read());
                if (wiciRoot) wiciUsb.feed(reinterpret_cast<const uint8_t*>(chunk), n, now);
                else rnsnode::usbFeed(reinterpret_cast<const uint8_t*>(chunk), n, now);
            }
            if (wiciRoot) {
                const uint8_t* frame = nullptr;
                size_t length = 0;
                uint8_t command = kiss::CMD_DATA;
                while (wiciUsb.peek(frame, length, command)) {
                    wiciRoot->host(frame, length, now, counterS(), command);
                    wiciUsb.pop();
                }
                drain(SerialData, wiciUsb);
            } else drain(SerialData, kissOutput);
        } else {
            // Bajt po bajcie, dopóki odpowiedź zmieści się w kolejce: koniec wiersza może dać do dwóch wierszy.
            while (protocol.acceptsInput() && SerialData.available()) {
                const char c = static_cast<char>(SerialData.read());
                protocol.feed(&c, 1, now);
            }
        }
    }
    if (!kiss) protocol.poll(now);   // także bez portu: limit potwierdzenia przyciskiem i transferu
    // Odpowiedzi na interfejs danych; bez otwartego portu danych albo przy ramkach KISS na diagnostykę
    // (polecenie USB z portu diagnostyki).
    if (dataOpen && !kiss) drain(SerialData, protocol);
    else drain(Serial, protocol);
    if (nodeRole()) {
        const uint32_t packets = wiciRoot ? wiciUsb.counters().fromComputer :
                                             rnsnode::usbStatus().counters.fromComputer;
        if (packets != computerPackets) {
            computerPackets = packets;
            computerHeard = true;
            computerAtS = counterS();
        }
    }
    if (rebootAtMs && static_cast<int32_t>(now - rebootAtMs) >= 0) {
        rnsnode::persist();   // tablice stosu w FRAM przed restartem
        Serial.flush();
        SerialData.flush();
        platform::reboot();
    }
}

#if defined(WICI_STANDBY)
// Pętla czuwania (docs/spec/oprogramowanie.md, „Czuwanie”; reguły w standby.h): po każdym obiegu pętli stacji
// zamiast delay(1) lekkie uśpienie do najbliższego terminu albo zdarzenia. Terminy modułów stosu, WICI-Link
// i aplikacji są w sekundach i nie mają osobnego odczytu: obsługuje je obieg po każdym wybudzeniu, a uśpienie
// trwa najwyżej MAX_SLEEP_MS (1 s) i najwyżej do zmiany EXTCOMIN (0,5 s). Własne terminy w planie: łącze
// radiowe (dług, odroczenie), dioda i sygnał alarmu, BEACON, okno 10 s VBUS. Krótkie terminy po zdarzeniu
// (HACK, przekazanie, składanie ramek) pokrywa praca RADIO_HOLD_MS po ramce albo nadaniu.
namespace {  // ta sama przestrzeń bez nazwy co wyżej (deklaracja printStandby)
standby::Usb standbyUsb;
standby::Vcom standbyVcom;
standby::Hold radioHold;
standby::Hold inputHold;
standby::Counters standbyCounters;
#if defined(WICI_POWER_SENSE)
uint64_t standbySleptMs() { return standbyCounters.sleptMs; }
#endif
standby::Reason standbyReason = standby::Reason::WORK;
bool usbOnBus = true;         // rdzeń podłącza USB przed setup()
uint32_t radioEvents = 0;     // ramki odebrane i nadane (LinkCounters) przy ostatnim obiegu
bool vcomFailed = false;      // sterownik odmówił wymuszenia EXTCOMIN: bez uśpienia przy włączonym ekranie

bool panelHeld() {
    for (int16_t pin : buttons)
        if (pressed(pin)) return true;
    return pressed(board::BTN_PREP);  // przytrzymanie 3 s przełącza tryb przygotowania
}

void standbyAttach(bool on) {
    if (on == usbOnBus) return;
    usbOnBus = on;
    platform::usbAttach(on);
}

// Bez wymuszenia zatrzaśnięty EXTCOMIN dawałby panelowi składową stałą, więc po odmowie sterownika stacja
// z włączonym ekranem nie śpi (powód SCREEN), a pin wraca do licznika.
void standbyForceVcom() {
    if (display.forceExtcomin(standbyVcom.level() ? 1 : 0)) return;
    vcomFailed = true;
    standbyVcom.release();
    display.forceExtcomin(-1);
    bench.log("standby: EXTCOMIN force failed, no sleep");
}

void printStandby() {
    const standby::Counters& c = standbyCounters;
    Serial.printf("{\"standby\":\"%s\",\"usb\":\"%s\",\"vbus\":%s,\"mounted\":%s,\"vcom\":\"%s\",\"sleeps\":%lu,"
                  "\"slept_ms\":%llu,\"uptime_ms\":%llu,\"wake\":{\"timer\":%lu,\"radio\":%lu,\"input\":%lu,\"other\":%lu},"
                  "\"rejected\":%lu,\"busy\":%lu}\n",
                  standby::reasonName(standbyReason), usbOnBus ? "attached" : "detached",
                  standbyUsb.vbus() ? "true" : "false", standbyUsb.mounted() ? "true" : "false",
                  standbyVcom.forced() ? "loop" : "timer", static_cast<unsigned long>(c.sleeps),
                  static_cast<unsigned long long>(c.sleptMs), static_cast<unsigned long long>(platform::uptimeMs()),
                  static_cast<unsigned long>(c.wakeTimer), static_cast<unsigned long>(c.wakeRadio),
                  static_cast<unsigned long>(c.wakeInput), static_cast<unsigned long>(c.wakeOther),
                  static_cast<unsigned long>(c.rejected), static_cast<unsigned long>(c.busy));
}

void standbyStep() {
    uint32_t now = millis();
    standbyUsb.update(now, digitalRead(board::USB_LAPTOP) == LOW, platform::usbMounted(), platform::usbSuspended());
    const measure::LinkCounters& link = bench.link();
    const uint32_t events = link.rxOk + link.rxBad + link.txFragments;
    if (events != radioEvents) {
        radioEvents = events;
        radioHold.extend(now, standby::RADIO_HOLD_MS);
    }
    const bool vcom = display.extcominOk();
    if (standbyVcom.tick(now)) standbyForceVcom();

    standby::Plan plan(now);
    if (bench.prep) plan.block(standby::Reason::PREP);
    if (nodeRole()) plan.block(standby::Reason::NODE);
    if (standbyUsb.blocks()) plan.block(standby::Reason::USB);
    const uint32_t linkMs = bench.sleepableMs();
    const bool radioHeld = radioHold.active(now), inputHeld = inputHold.active(now);  // co obieg: stan nie starzeje się
    if (!linkMs || radioHeld) plan.block(standby::Reason::RADIO);
    plan.wakeIn(linkMs);
    if (panelHeld() || inputHeld) plan.block(standby::Reason::PANEL);
    // Bit VCOM z programu (EMD niski, przewody przy stole) odwraca Display::maintain w obiegu co 500 ms: bez uśpienia.
    if (screenDirty || displayPending || (vcom && vcomFailed) || display.softwareVcom()) plan.block(standby::Reason::SCREEN);
    if (storeWork || rebootAtMs) plan.block(standby::Reason::WORK);
    plan.wakeIn(annunciation.untilChangeMs(now));
#if defined(WICI_V2)
    plan.wakeIn(radiocon::soundUntilMs(now));  // koniec PWM przetwornicy po dźwięku, bez czekania w uśpieniu
#endif
#if defined(WICI_POWER_SENSE)
    plan.wakeIn(powerMonitor.untilMs(now));
#endif
#if defined(WICI_POWER_OFF)
    plan.wakeIn(powerOff.untilMs(now));   // przytrzymanie wyłącznika, mozna_wyjac, ponowienie KILL
#endif
    if (wiciActive && linkAuto && !bench.silence) plan.wakeAt(wiciNextBeaconMs);
    plan.wakeIn(standbyUsb.untilMs(now));
    if (vcom) plan.wakeIn(standbyVcom.untilEdgeMs(now));
    standbyReason = plan.reason();

    // Powód trwały kończy czuwanie: EXTCOMIN wraca do licznika, stacja na magistralę USB.
    if (standby::persistent(standbyReason)) {
        if (standbyVcom.forced()) {
            standbyVcom.release();
            display.forceExtcomin(-1);
        }
        standbyAttach(true);
    }
    const uint32_t ms = plan.sleepMs();
    if (!ms) {
        delay(1);
        return;
    }
    standbyAttach(false);  // przed uśpieniem: laptop nie zaczyna połączenia ze śpiącym MCU
    if (vcom && !standbyVcom.forced()) {
        standbyVcom.take(now, display.extcominLevel());
        standbyForceVcom();
        if (vcomFailed) {
            delay(1);
            return;
        }
    }
    const mcu_sleep::Result r = platform::sleep(ms, &sleepHooks);
    standby::Counters& c = standbyCounters;
    now = millis();
    switch (r.cause) {
    case mcu_sleep::Cause::BUSY: ++c.busy; delay(1); return;
    case mcu_sleep::Cause::REJECTED: ++c.rejected; delay(1); return;
    case mcu_sleep::Cause::TIMER: ++c.wakeTimer; break;
    case mcu_sleep::Cause::LINE:
        if (r.line >= 0 && board::SLEEP_WAKE[r.line].pin == board::RADIO_DIO1) {
            ++c.wakeRadio;
            radioHold.extend(now, standby::RADIO_HOLD_MS);
        } else {
            ++c.wakeInput;  // także linia, która wróciła przed odczytem (drganie styku): r.line = -1
            inputHold.extend(now, standby::INPUT_HOLD_MS);
        }
        break;
    case mcu_sleep::Cause::OTHER:
        ++c.wakeOther;
        inputHold.extend(now, standby::INPUT_HOLD_MS);
        break;
    }
    ++c.sleeps;
    c.sleptMs += r.sleptMs;
    bench.resumed(now);  // okno CCA od wybudzenia: w uśpieniu zadanie odbioru nie zbierało znaczników
    if (standbyVcom.tick(now)) standbyForceVcom();
    // Takt FreeRTOS w lekkim uśpieniu stoi: zadanie odbioru (vTaskDelay(1)) i USB dostają rdzeń, zanim pętla
    // znowu uśnie, więc odbiór ramki po DIO1 i nadzór zadania odbioru (rx_watch.h) działają jak w pracy.
    delay(standby::AFTER_WAKE_MS);
}
}  // namespace
#endif

#if defined(ARDUINO_ARCH_NRF52)
// Cała praca stacji biegnie w osobnym zadaniu FreeRTOS z 16 KB stosu: zadanie loop() rdzenia
// Adafruit ma 4 KB, a rysowanie ekranu z odczytem rekordów FRAM i `configure` przez USB
// potrzebują więcej.
constexpr uint32_t STATION_STACK_WORDS = 4096;

void stationTask() {
    static bool started = false;
    if (!started) {
        started = true;
        stationSetup();
    }
    stationLoop();
    delay(1);  // jak na ESP32: zadanie bezczynności (tryb uśpienia FreeRTOS) dostaje rdzeń, obieg co około 1 ms
}

void setup() {
    Scheduler.startLoop(stationTask, STATION_STACK_WORDS, TASK_PRIO_LOW, "station");
}

void loop() {
    vTaskSuspend(nullptr);  // zadanie rdzenia nie jest potrzebne
}
#else
// ESP32-S3: pętla stacji w zadaniu loop() rdzenia z 16 KB stosu (domyślnie 8 KB).
SET_LOOP_TASK_STACK_SIZE(16 * 1024);

void setup() { stationSetup(); }

void loop() {
    stationLoop();
#if defined(WICI_STANDBY)
    standbyStep();  // uśpienie do terminu albo zdarzenia, a bez uśpienia delay(1) jak niżej
#else
    delay(1);  // oddaje rdzeń innym zadaniom (USB, bezczynność); obieg pętli zostaje co około 1 ms
#endif
}
#endif
