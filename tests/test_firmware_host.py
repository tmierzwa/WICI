# SPDX-License-Identifier: MIT
"""Host checks of Arduino-free firmware units: the P1 CRC, the test frame, the FRAM journal, the P1 frame codec,
SHA-256, HMAC-DRBG, the configuration document, the FRAM store, the station application layer, the USB protocol
"usb":2, the screen model with its texts, the console and the bitmap font, and the SA1 codec."""

from pathlib import Path
import base64
import hashlib
import hmac
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "firmware" / "src"
sys.path.insert(0, str(ROOT / "software" / "reference"))
from reference import MAX_CONTENT, PREFIX, check_button_configuration, crc16, encode_message, fragment  # noqa: E402

sys.path.insert(0, str(ROOT / "firmware" / "tools"))
import ui_texts  # noqa: E402

SOURCES = ("testframe.cpp", "annunciator.cpp", "journal.cpp", "p1frame.cpp", "ui.cpp", "font.cpp", "jsonlite.cpp", "sa1.cpp",
           "config.cpp", "sha2.cpp", "drbg.cpp", "store.cpp", "station.cpp", "usbproto.cpp", "console.cpp",
           "migration_state.cpp", "power.cpp", "shutdown.cpp", "cells.cpp", "converter.cpp")

HARNESS = r"""
#include <cstdio>
#include <cstdlib>
#include <algorithm>
#include <cstring>
#include <string>
#include <vector>
#include "annunciator.h"
#include "cmdargs.h"
#include "cells.h"
#include "converter.h"
#include "power.h"
#include "shutdown.h"
#include "config.h"
#include "console.h"
#include "crc16.h"
#include "crc32.h"
#include "drbg.h"
#include "font.h"
#include "fram_id.h"
#include "fram_ram.h"
#include "hexstr.h"
#include "journal.h"
#include "migration_state.h"
#include "p1frame.h"
#include "sa1.h"
#include "sha2.h"
#include "station.h"
#include "store.h"
#include "testframe.h"
#include "ui.h"
#include "usbproto.h"

// Wywołania ze skutkami liczone przed printf: kolejność argumentów zależy od kompilatora (GCC, Clang).

// FRAM w RAM: 512 KiB skasowane do 0xFF jak nowy układ. budget: bajty zapisu od store::TX_BASE do
// zaniku zasilania (zapis przerwany w połowie, potem każdy zapis magazynu zawodzi); -1 bez limitu.
// readFailures: tyle kolejnych odczytów rejestru zwraca błąd (przejściowa odmowa FRAM), po pominięciu readSkip odczytów.
struct RamStorage : journal::Storage {
    std::vector<uint8_t> bytes = std::vector<uint8_t>(512 * 1024, 0xFF);
    size_t readBytes = 0;
    long budget = -1;
    long readFailures = 0;
    long readSkip = 0;
    size_t writeCalls = 0;   // zapisy do FRAM (polecenie writes)
    bool read(uint32_t address, uint8_t* data, size_t count) override {
        if (address + count > bytes.size()) return false;
        if (address >= store::REGISTER_BASE && address < store::INBOX_BASE && readFailures > 0) {
            if (readSkip > 0) --readSkip;
            else { --readFailures; return false; }
        }
        memcpy(data, &bytes[address], count);
        readBytes += count;
        return true;
    }
    bool write(uint32_t address, const uint8_t* data, size_t count) override {
        if (address + count > bytes.size()) return false;
        ++writeCalls;
        size_t n = count;
        if (budget >= 0 && address >= store::TX_BASE) {
            if (static_cast<size_t>(budget) < n) n = static_cast<size_t>(budget);
            budget -= static_cast<long>(n);
        }
        memcpy(&bytes[address], data, n);
        return n == count;
    }
};

void printHex(const uint8_t* data, size_t length) {
    for (size_t i = 0; i < length; ++i) printf("%02X", data[i]);
}

void printLower(const uint8_t* data, size_t length) {
    for (size_t i = 0; i < length; ++i) printf("%02x", data[i]);
}

std::vector<uint8_t> unhex(const char* text) {
    std::vector<uint8_t> out;
    for (size_t i = 0; text[i] && text[i + 1]; i += 2) {
        const char byte[3] = {text[i], text[i + 1], 0};
        out.push_back(static_cast<uint8_t>(strtoul(byte, nullptr, 16)));
    }
    return out;
}

// --- Dziennik ----------------------------------------------------------------------------------

int journalScenario() {
    RamStorage ram;
    journal::Journal j(ram);
    const bool begun = j.begin();
    printf("fresh %d %d %u %u %u %d\n", begun, j.debtFresh(), j.debtValid(), j.clock().seq, j.eventSeq(), static_cast<int>(j.formatState()));
    const bool first = j.writeDebt(16228, 10);
    const bool second = j.writeDebt(5000, 20);
    printf("write %d %d\n", first, second);
    journal::Journal j2(ram);
    j2.begin();
    printf("reread %u %u %u %u\n", j2.debt().seq, j2.debt().a, j2.debt().b, j2.debtValid());
    // Zanik zasilania: treść rekordu 3 bez znacznika zatwierdzenia.
    journal::SmallRecord lost;
    lost.seq = 3; lost.a = 999; lost.b = 30;
    uint8_t body[journal::SMALL_RECORD];
    journal::encodeSmall(lost, body);
    ram.write(journal::DEBT_BASE + (3 % journal::SMALL_SLOTS) * journal::SMALL_RECORD, body, sizeof(body));
    journal::Journal j3(ram);
    j3.begin();
    printf("uncommitted %u %u %u\n", j3.debt().seq, j3.debt().a, j3.debtValid());
    // Uszkodzony bajt rekordu 2: zostaje rekord 1.
    ram.bytes[journal::DEBT_BASE + (2 % journal::SMALL_SLOTS) * journal::SMALL_RECORD + 5] ^= 0x01;
    journal::Journal j4(ram);
    j4.begin();
    printf("corrupt %u %u %u\n", j4.debt().seq, j4.debt().a, j4.debtValid());
    for (int i = 0; i < 40; ++i) j4.writeDebt(100 + i, 40 + i);
    journal::Journal j5(ram);
    j5.begin();
    printf("ring %u %u %u\n", j5.debt().seq, j5.debt().a, j5.debtValid());
    // Zegar: start +60 s do licznika i S, liczba startów; zapis co 60 s bez cofania.
    const bool started = j5.startClock();
    printf("start %d %u %u %u\n", started, j5.counterAtStart(), j5.skipS(), j5.starts());
    const bool ticked = j5.writeClock(500);
    const bool backwards = j5.writeClock(100);
    printf("clock %d %d %u %u %u\n", ticked, backwards, j5.clock().a, j5.skipS(), j5.starts());
    journal::Journal j6(ram);
    j6.begin();
    const bool restarted = j6.startClock();
    printf("restart %d %u %u %u\n", restarted, j6.counterAtStart(), j6.skipS(), j6.starts());
    // Ustawienia ekranu i rezerwacja numerów zapisu (tylko rosnąca, także ponad 32 bity).
    const bool settings = j6.writeSettings(3, 5);
    const bool r1 = j6.writeReservation(1024);
    const bool r2 = j6.writeReservation(0x100000400ULL);
    const bool r3 = j6.writeReservation(2048);
    printf("settings %d %u %u reserve %d %d %d\n", settings, j6.settings().a, j6.settings().b, r1, r2, r3);
    // Format: READY ze znacznikiem tożsamości, potem DESTROYING.
    const bool f1 = j6.writeFormat(journal::FormatState::READY, journal::FORMAT_IDENTITY);
    journal::Journal j7(ram);
    j7.begin();
    printf("format %d %d %u %u %llu %u %u\n", f1, static_cast<int>(j7.formatState()), j7.formatVersion(), j7.formatFlags(),
           static_cast<unsigned long long>(j7.reservation()), j7.settings().a, j7.settings().b);
    const bool f2 = j7.writeFormat(journal::FormatState::DESTROYING, 0);
    journal::Journal j8(ram);
    j8.begin();
    printf("destroying %d %d %u\n", f2, static_cast<int>(j8.formatState()), j8.formatFlags());
    // Zdarzenia z zawinięciem bufora 512 wpisów, długi tekst obcięty do 53 znaków.
    for (int i = 1; i <= 600; ++i) { char text[16]; snprintf(text, sizeof(text), "e%d", i); j8.writeEvent(i, text); }
    journal::Journal j9(ram);
    j9.begin();
    journal::EventRecord e0, e511, e512;
    const bool g0 = j9.readEvent(0, e0);
    const bool g511 = j9.readEvent(511, e511);
    const bool g512 = j9.readEvent(512, e512);
    printf("events %u %d %s %d %s %d\n", j9.eventSeq(), g0, e0.text, g511, e511.text, g512);
    j9.writeEvent(7, "0123456789012345678901234567890123456789012345678901234567890123456789");
    journal::EventRecord longest;
    j9.readEvent(0, longest);
    printf("long %zu\n", strlen(longest.text));
    // ZNISZCZ DANE: zdarzenia, zegar i ustawienia znikają; dług, rezerwacja i format zostają.
    const bool erased = j9.erase();
    journal::Journal j10(ram);
    j10.begin();
    printf("erase %d %u %u %u %u %llu %d %u\n", erased, j10.eventSeq(), j10.clock().seq, j10.settings().seq, j10.debt().a,
           static_cast<unsigned long long>(j10.reservation()), static_cast<int>(j10.formatState()), j10.formatVersion());
    // Rekordy formatu zatwierdzone z błędnym CRC bez żadnego poprawnego: uszkodzenie, nie nowa pamięć.
    for (uint32_t slot = 0; slot < journal::SMALL_SLOTS; ++slot) {
        const uint32_t at = journal::FORMAT_BASE + slot * journal::SMALL_RECORD;
        if (!journal::blank(&ram.bytes[at], journal::SMALL_RECORD)) ram.bytes[at + 5] ^= 0x01;
    }
    journal::Journal j11(ram);
    j11.begin();
    printf("format_corrupt %d\n", static_cast<int>(j11.formatState()));
    return 0;
}

// Wejścia w tryb przygotowania (journal.h): licznik tylko rośnie, zmiany należą do bieżącego wejścia,
// pierścień przetrwa zawinięcie, 1000 zdarzeń diagnostycznych i ZNISZCZ DANE; uszkodzony pierścień
// zaczyna od 1 ze znacznikiem.
int journalPrepScenario() {
    RamStorage ram;
    journal::Journal j(ram);
    j.begin();
    const bool early = j.notePrep(journal::PREP_CONFIG, 0x1234);   // zmiana bez wejścia: odmowa
    printf("fresh %u %d %d\n", j.prepEntries(), j.prepCorrupt(), early);
    const bool e1 = j.enterPrep(100);
    const bool n1 = j.notePrep(journal::PREP_CONFIG, 0xBEEF);
    printf("first %d %d %u %u %u %04X\n", e1, n1, j.prepEntries(), j.prepAtS(), j.prepChanges(), j.prepConfigSha());
    const bool e2 = j.enterPrep(200);   // nowe wejście bez zmian
    printf("second %d %u %u %u\n", e2, j.prepEntries(), j.prepAtS(), j.prepChanges());
    for (uint32_t i = 0; i < 25; ++i) { j.enterPrep(300 + i); j.notePrep(journal::PREP_CONFIG, static_cast<uint16_t>(i)); }
    for (int i = 0; i < 1000; ++i) j.writeEvent(i, "noise");
    j.erase();   // ZNISZCZ DANE
    journal::Journal j2(ram);
    j2.begin();
    printf("kept %u %u %u %04X %d\n", j2.prepEntries(), j2.prepAtS(), j2.prepChanges(), j2.prepConfigSha(), j2.prepRestarted());
    // Uszkodzony tylko najnowszy rekord (zmiana w wejściu 27): licznik niepewny, następne wejście ze znacznikiem,
    // uszkodzone gniazdo wyczyszczone, więc po restarcie licznik jest znów pewny.
    {
        const uint32_t at = journal::PREP_BASE + (j2.prep().seq % journal::PREP_SLOTS) * journal::SMALL_RECORD;
        ram.bytes[at + 5] ^= 0x01;
        journal::Journal n1(ram);
        n1.begin();
        const bool uncertain = n1.prepCorrupt();
        const uint32_t before = n1.prepEntries();
        const bool entered = n1.enterPrep(500);
        journal::Journal n2(ram);
        n2.begin();
        printf("newest_corrupt %d %u %d %u %d %d\n", uncertain, before, entered, n2.prepEntries(), n2.prepRestarted(), n2.prepCorrupt());
    }
    for (uint32_t slot = 0; slot < journal::PREP_SLOTS; ++slot) {
        const uint32_t at = journal::PREP_BASE + slot * journal::SMALL_RECORD;
        if (!journal::blank(&ram.bytes[at], journal::SMALL_RECORD)) ram.bytes[at + 5] ^= 0x01;
    }
    journal::Journal j3(ram);
    j3.begin();
    const bool corrupt = j3.prepCorrupt();
    const bool e3 = j3.enterPrep(900);
    j3.enterPrep(950);
    journal::Journal j4(ram);
    j4.begin();
    printf("corrupt %d %d %u %d %d\n", corrupt, e3, j4.prepEntries(), j4.prepRestarted(), j4.prepCorrupt());
    // Pierścień wejść nie nachodzi na dziennik zdarzeń ani pierścień formatu.
    printf("layout %u %u\n", static_cast<unsigned>(journal::PREP_BASE),
           static_cast<unsigned>(journal::PREP_BASE + journal::PREP_SLOTS * journal::SMALL_RECORD));
    return 0;
}

// --- SHA-256, HMAC, DRBG, konfiguracja ----------------------------------------------------------

int shaCommand(int argc, char** argv) {
    uint8_t out[sha2::DIGEST];
    if (argc == 4 && !strcmp(argv[2], "digest")) {
        const std::vector<uint8_t> data = unhex(argv[3]);
        sha2::digest(data.data(), data.size(), out);
        // Ten sam skrót w częściach po 7 B (bufor bloku).
        sha2::Hash h;
        for (size_t i = 0; i < data.size(); i += 7) h.update(data.data() + i, data.size() - i < 7 ? data.size() - i : 7);
        uint8_t parts[sha2::DIGEST];
        h.finish(parts);
        printLower(out, sizeof(out));
        printf(" %d\n", !memcmp(out, parts, sizeof(out)));
    } else if (argc == 5 && !strcmp(argv[2], "hmac")) {
        const std::vector<uint8_t> key = unhex(argv[3]), data = unhex(argv[4]);
        sha2::Hmac mac(key.data(), key.size());
        mac.update(data.data(), data.size());
        mac.finish(out);
        printLower(out, sizeof(out));
        printf("\n");
    } else if (argc == 5 && !strcmp(argv[2], "dest")) {
        const std::vector<uint8_t> key = unhex(argv[3]);
        if (key.size() != 64) return 2;
        uint8_t dest[16];
        sha2::destinationHash(key.data(), argv[4], dest);
        printLower(dest, sizeof(dest));
        printf("\n");
    } else return 2;
    return 0;
}

int drbgCommand(int argc, char** argv) {
    // drbg <entropia> <nonce> <długość>...
    const std::vector<uint8_t> entropy = unhex(argv[2]), nonce = unhex(argv[3]);
    drbg::Drbg d;
    std::vector<uint8_t> out(1);
    const bool unseeded = d.generate(out.data(), 1);
    d.seed(entropy.data(), entropy.size(), nonce.data(), nonce.size());
    printf("ready %d %d\n", d.ready(), unseeded);
    for (int i = 4; i < argc; ++i) {
        out.assign(strtoul(argv[i], nullptr, 10), 0);
        const bool ok = d.generate(out.data(), out.size());
        printf("%d ", ok);
        printLower(out.data(), out.size());
        printf("\n");
    }
    return 0;
}

struct TextSource : config::Source {
    std::string doc;
    size_t reads = 0, largest = 0;
    bool read(uint32_t offset, char* out, size_t length) override {
        if (offset + length > doc.size()) return false;
        memcpy(out, doc.data() + offset, length);
        ++reads;
        if (length > largest) largest = length;
        return true;
    }
};

void dumpConfig(const config::Config& c) {
    printf("conf role=%u stations=%u profile=%s\n", static_cast<unsigned>(c.role), c.stations, c.profile);
    if (c.network.id) printf("conf network %u %u %u %u %u %u %u ttl=%u\n", c.network.id,
                             c.network.station, c.network.root, c.network.parent, c.network.backupParent,
                             c.network.receiverMain, c.network.receiverBackup, c.network.ttl);
    for (size_t i = 0; i < c.behindCount; ++i) printf("conf behind %u via %u\n", c.behind[i].station, c.behind[i].via);
    for (size_t i = 0; i < c.addressCount; ++i) printf("conf address %s\n", c.addresses[i]);
    for (size_t i = 0; i < c.phraseCount; ++i) printf("conf phrase %s|%s|%s\n", c.phrases[i][0], c.phrases[i][1], c.phrases[i][2]);
    printf("conf ifac ");
    printLower(c.ifac, sizeof(c.ifac));
    printf("\n");
    if (c.role != config::Role::STATION) return;
    for (size_t r = 0; r < 2; ++r) {
        printf("conf receiver %zu ", r);
        printLower(c.receivers[r].lxmf, config::HASH);
        printf(" ");
        printLower(c.receivers[r].sa1, config::HASH);
        printf(" ");
        printLower(c.receivers[r].key, config::KEY);
        printf("\n");
    }
}

int configParse(const char* profile) {
    // Dokument ze standardowego wejścia; odczyt kawałkami jak z kopii w FRAM.
    TextSource source;
    char chunk[4096];
    size_t n;
    while ((n = fread(chunk, 1, sizeof(chunk), stdin)) > 0) source.doc.append(chunk, n);
    while (!source.doc.empty() && source.doc.back() == '\n') source.doc.pop_back();
    config::Config c;
    size_t worst = 0;
    const char* detail = config::parse(source, static_cast<uint32_t>(source.doc.size()), profile, c, worst);
    if (detail) { printf("parse err %s\n", detail); return 0; }
    printf("parse ok worst=%zu largest=%zu\n", worst, source.largest);
    dumpConfig(c);
    return 0;
}

// --- Stacja: magazyn, warstwa aplikacji, protokół USB, konsola i ekran nad wspólną FRAM w RAM -----

uint32_t storeCounter = 0;
void storeRandom(uint8_t* out, size_t count) {
    for (size_t i = 0; i < count; ++i) out[i] = static_cast<uint8_t>(0xE0 + (++storeCounter & 0x1F));
}

uint8_t xorshift(uint32_t& state) {
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    return static_cast<uint8_t>(state >> 24);
}

struct World;

struct FakeServices : station::Services {
    World* w = nullptr;
    bool sw = false, forced = false, ready = true, busyFlag = false, refuse = false, unknown = false;
    // oneSlot: łącze jak WICI-Link, jedna własna ramka naraz (zajęte od sendNumbered do potwierdzenia).
    bool oneSlot = false;
    uint32_t ownHandle = 0;
    uint32_t handle = 0;
    uint32_t rng = 12345;
    bool silence() override;
    bool silenceSwitch() override { return sw; }
    bool radioReady() override { return ready; }
    bool busy() override { return busyFlag || (oneSlot && ownHandle); }
    bool sendReady(const uint8_t*) override {
        if (unknown) printf("path request\n");   // cel bez trasy: stos pyta o trasę, pakiet nie wychodzi
        return !unknown;
    }
    bool numberedReady(uint16_t, uint16_t) override { return !unknown; }
    uint32_t sendNumbered(uint16_t net, uint16_t recipient, const uint8_t* data,
                          size_t length, uint32_t, bool exception) override {
        if (refuse || (oneSlot && ownHandle)) return 0;
        ++handle;
        if (oneSlot) ownHandle = handle;
        printf("numbered %u %u %u %d %.*s\n", handle, net, recipient, exception,
               static_cast<int>(length), reinterpret_cast<const char*>(data));
        return handle;
    }
    uint32_t send(const uint8_t to[store::HASH], const uint8_t* data, size_t length, uint32_t) override {
        if (refuse) { printf("send refused\n"); return 0; }
        ++handle;
        char hex[2 * store::HASH + 1];
        hexstr::encode(to, store::HASH, hex);
        printf("send %u %s %.*s\n", handle, hex, static_cast<int>(length), reinterpret_cast<const char*>(data));
        return handle;
    }
    void randomBytes(uint8_t* out, size_t count) override { for (size_t i = 0; i < count; ++i) out[i] = xorshift(rng); }
    void log(const char* text) override { printf("log %s\n", text); }
    void address(uint8_t out[store::HASH]) override { memset(out, 0xAB, store::HASH); }
    void changed() override;
};

struct FakeHost : usbproto::Host {
    World* w = nullptr;
    bool prepFlag = true, announceOk = true;
    uint32_t rng = 777;
    bool prep() override { return prepFlag; }
    bool silenceSwitch() override;
    void randomBytes(uint8_t* out, size_t count) override { for (size_t i = 0; i < count; ++i) out[i] = xorshift(rng); }
    void log(const char* text) override { printf("log %s\n", text); }
    bool identity(uint8_t key[64], uint8_t lxmf[store::HASH]) override {
        for (size_t i = 0; i < 64; ++i) key[i] = static_cast<uint8_t>(0x40 + i);
        sha2::destinationHash(key, config::LXMF_NAME, lxmf);
        return true;
    }
    const char* stationName() override { return "WICI-TEST00"; }
    const char* version() override { return "host"; }
    uint32_t counterS() override;
    bool contactBeforeStart() override { return false; }
    void power(char* out, size_t size) override {
        static const std::string pad(400, 'x');
        snprintf(out, size, "\"source\":\"12v\"%s%.*s%s", diagPad ? ",\"pad\":\"" : "", diagPad > 100 ? 100 : diagPad, pad.c_str(),
                 diagPad ? "\"" : "");
    }
    int diagPad = 0;   // dłuższe `diag` i `power` w `status` (stacja ma tam więcej pól niż program testowy)
    char migrationName[16] = "none";
    void migration(char* phase, size_t phaseSize, char* mid, size_t midSize) override {
        snprintf(phase, phaseSize, "%s", migrationName);
        snprintf(mid, midSize, "%s", strcmp(migrationName, "none") ? "00112233445566778899aabbccddeeff" : "");
    }
    bool migrationReceiveKey(uint8_t mid[16], uint8_t key[32], uint8_t fingerprint[8]) override {
        if (strcmp(migrationName, "none") && strcmp(migrationName, "receiving") &&
            strcmp(migrationName, "importing") && strcmp(migrationName, "imported")) return false;
        if (!strcmp(migrationName, "none")) snprintf(migrationName, sizeof(migrationName), "receiving");
        for (size_t i = 0; i < 16; ++i) mid[i] = static_cast<uint8_t>(i * 0x11);
        for (size_t i = 0; i < 32; ++i) key[i] = static_cast<uint8_t>(i);
        for (size_t i = 0; i < 8; ++i) fingerprint[i] = static_cast<uint8_t>(i + 32);
        return true;
    }
    bool migrationExport(const uint8_t mid[16], const uint8_t target[32], uint8_t sha[32]) override {
        uint8_t expected[16];
        for (size_t i = 0; i < 16; ++i) expected[i] = static_cast<uint8_t>(i * 0x11);
        if ((strcmp(migrationName, "none") && strcmp(migrationName, "export")) ||
            memcmp(mid, expected, sizeof(expected)) || target[0] != 1) return false;
        snprintf(migrationName, sizeof(migrationName), "export");
        memset(sha, 0x5a, 32);
        return true;
    }
    bool migrationExportRead(uint32_t offset, uint8_t* out, size_t length) override {
        for (size_t i = 0; i < length; ++i) out[i] = static_cast<uint8_t>((offset + i) & 255);
        return true;
    }
    std::vector<uint8_t> imported;
    bool migrationImportBegin(const uint8_t mid[16], const uint8_t[32]) override {
        uint8_t expected[16];
        for (size_t i = 0; i < 16; ++i) expected[i] = static_cast<uint8_t>(i * 0x11);
        if ((strcmp(migrationName, "receiving") && strcmp(migrationName, "importing")) ||
            memcmp(mid, expected, sizeof(expected))) return false;
        snprintf(migrationName, sizeof(migrationName), "importing");
        imported.clear();
        return true;
    }
    bool migrationImportPart(uint32_t offset, const uint8_t* data, size_t length, uint32_t& next) override {
        if (offset == imported.size()) imported.insert(imported.end(), data, data + length);
        else if (offset > imported.size() || length > imported.size() - offset ||
                 memcmp(imported.data() + offset, data, length)) return false;
        next = static_cast<uint32_t>(imported.size());
        return true;
    }
    bool migrationImportCommit(uint8_t confirm[32]) override {
        if (imported.size() != 270437) return false;
        memset(confirm, 0x6b, 32);
        snprintf(migrationName, sizeof(migrationName), "imported");
        return true;
    }
    void migrationConfirmation(char* out, size_t size) override {
        if (!strcmp(migrationName, "imported")) snprintf(out, size, "%064x", 0xaaaa);
        else if (!strcmp(migrationName, "retired")) snprintf(out, size, "%064x", 0xbbbb);
        else if (size) out[0] = '\0';
    }
    bool migrationRetire(const uint8_t mid[16], const uint8_t imported[32], uint8_t retired[32], const char*& reason) override {
        uint8_t expected[16];
        for (size_t i = 0; i < 16; ++i) expected[i] = static_cast<uint8_t>(i * 0x11);
        reason = "migration";
        if ((strcmp(migrationName, "export") && strcmp(migrationName, "retired")) ||
            memcmp(mid, expected, 16)) return false;
        if (imported[0] != 0xaa) { reason = "signature"; return false; }
        snprintf(migrationName, sizeof(migrationName), "retired");
        memset(retired, 0xbb, 32);
        return true;
    }
    bool migrationActivate(const uint8_t mid[16], const uint8_t* retired, bool& duplicate,
                           const char*& reason) override {
        uint8_t expected[16];
        for (size_t i = 0; i < 16; ++i) expected[i] = static_cast<uint8_t>(i * 0x11);
        reason = "migration";
        if ((strcmp(migrationName, "imported") && strcmp(migrationName, "none")) || memcmp(mid, expected, 16)) return false;
        if (!retired || retired[0] != 0xbb) { reason = "signature"; return false; }
        duplicate = !strcmp(migrationName, "none");
        snprintf(migrationName, sizeof(migrationName), "none");
        return true;
    }
    bool migrationAbortTarget(const uint8_t[16], const uint8_t* eph, uint8_t confirm[32],
                              bool& hasConfirm, bool& duplicate, const char*& reason) override {
        reason = "migration";
        if (strcmp(migrationName, "receiving") && strcmp(migrationName, "importing") && strcmp(migrationName, "imported")) return false;
        hasConfirm = eph != nullptr;
        duplicate = false;
        if (hasConfirm) memset(confirm, 0xcc, 32);
        snprintf(migrationName, sizeof(migrationName), "none");
        return true;
    }
    bool migrationAbortSource(const uint8_t[16], const uint8_t* confirm, bool& duplicate,
                              const char*& reason) override {
        reason = "migration";
        if (strcmp(migrationName, "export")) return false;
        if (!confirm || confirm[0] != 0xcc) { reason = "signature"; return false; }
        duplicate = false;
        snprintf(migrationName, sizeof(migrationName), "none");
        return true;
    }
    void diag(char* out, size_t size) override {
        static const std::string pad(400, 'x');
        snprintf(out, size, "\"corrupt\":0%s%.*s%s", diagPad ? ",\"pad\":\"" : "", diagPad, pad.c_str(), diagPad ? "\"" : "");
    }
    bool announce() override { printf("announce %d\n", announceOk); return announceOk; }
    bool destroy() override;
    void configChanged(bool roleChanged) override { printf("config changed %d\n", roleChanged); }
    void confirmBegin(usbproto::Question question, const char* detail) override;
    usbproto::Confirm confirmPoll() override;
    void confirmEnd() override;
    void showCard(const char* fingerprint) override;
};

struct FakeActions : console::Actions {
    World* w = nullptr;
    bool announce() override;
    bool destroy() override;
    bool node() override;
    void log(const char* text) override { printf("log %s\n", text); }
};

struct World {
    RamStorage ram;
    journal::Journal* journal = nullptr;
    store::Store* store = nullptr;
    station::Station* app = nullptr;
    usbproto::Protocol* proto = nullptr;
    console::Console* con = nullptr;
    FakeServices services;
    FakeHost host;
    FakeActions actions;
    ui::Model model;
    bool hosted = false;
    bool stalled = false;   // laptop nie czyta portu (kolejka wyjściowa się nie opróżnia)
    std::string received;   // bajty z kolejki do najbliższego LF
    uint32_t ms = 0;
    World() { services.w = this; host.w = this; actions.w = this; }
    ~World() { stop(); }
    void stop() {
        delete con; delete proto; delete app; delete store; delete journal;
        con = nullptr; proto = nullptr; app = nullptr; store = nullptr; journal = nullptr;
    }
    store::Begin start() {
        stop();
        journal = new journal::Journal(ram);
        journal->begin();
        store = new store::Store(ram, *journal, storeRandom, "p1");
        const store::Begin result = store->begin();
        store->now(ms / 1000);
        app = new station::Station(*store, services);
        proto = new usbproto::Protocol(*store, *app, host);
        proto->begin();
        con = new console::Console(*store, *app, actions);
        if (hosted) model.attach(con);
        return result;
    }
    int slotOf(unsigned number) {
        for (size_t i = 0; i < store::REGISTER_SLOTS; ++i) {
            if (store->request(i).used() && store->request(i).number() == number) return static_cast<int>(i);
        }
        return -1;
    }
};

bool FakeServices::silence() { return sw || forced || (w->store->ok() && w->store->meta().silence); }
void FakeServices::changed() { w->con->invalidate(); }
bool FakeHost::silenceSwitch() { return w->services.sw; }
uint32_t FakeHost::counterS() { return w->store->now() + 1000; }
bool FakeHost::destroy() {
    const bool ok = w->store->destroy();
    printf("destroyed %d\n", ok);
    w->con->invalidate();
    return ok;
}
void FakeHost::confirmBegin(usbproto::Question question, const char* detail) {
    printf("ask %u\n", static_cast<unsigned>(question));
    w->model.ask(static_cast<ui::Question>(question), detail);
}
usbproto::Confirm FakeHost::confirmPoll() {
    const ui::Answer a = w->model.answer();
    return a == ui::Answer::WAITING ? usbproto::Confirm::WAITING : a == ui::Answer::YES ? usbproto::Confirm::YES : usbproto::Confirm::NO;
}
void FakeHost::confirmEnd() { printf("ask end\n"); w->model.dismiss(); }
void FakeHost::showCard(const char* fingerprint) { w->model.ask(ui::Question::CARD, fingerprint); }
bool FakeActions::announce() { return w->host.announce(); }
bool FakeActions::destroy() { return w->host.destroy(); }
bool FakeActions::node() { return w->store->configured() && !w->store->station(); }

const char* const RESULTS[] = {"stored", "duplicate", "no_config", "no_address", "full", "number_taken", "conflict",
                               "stale", "closed", "too_late", "invalid", "memory", "not_found"};
const char* const CONFIG_RESULTS[] = {"ok", "hash", "invalid", "memory"};

void commitConfig(World& w, const char* doc, bool badSha) {
    const size_t size = strlen(doc);
    uint8_t sha[32];
    sha2::digest(reinterpret_cast<const uint8_t*>(doc), size, sha);
    if (badSha) sha[0] ^= 0x01;
    bool written = w.store->configBegin();
    for (size_t offset = 0; offset < size && written; offset += 200) {
        written = w.store->configWrite(static_cast<uint32_t>(offset), reinterpret_cast<const uint8_t*>(doc) + offset,
                                       size - offset < 200 ? size - offset : 200);
    }
    const char* detail = nullptr;
    size_t worst = 0;
    const store::Store::ConfigResult result = w.store->configCommit(static_cast<uint32_t>(size), sha, detail, worst);
    printf("cfg %d %s %s worst=%zu seq=%u\n", written, CONFIG_RESULTS[static_cast<int>(result)], detail ? detail : "-", worst,
           w.store->config().seq);
    w.con->invalidate();
}

void deliver(World& w, const char* fromHex, const char* sa1) {
    std::string packet = std::string("[\"WICI\",1,\"") + fromHex + "\",\"abababababababababababababababab\"," + sa1 + "]";
    const bool resolved = w.app->received(reinterpret_cast<const uint8_t*>(packet.data()), packet.size());
    const bool traffic = w.app->exceptionTraffic();
    printf("rx %d %d\n", resolved, traffic);
    w.con->invalidate();
}

void dumpRegister(World& w, const char* label) {
    for (size_t i = 0; i < store::REGISTER_SLOTS; ++i) {
        store::Request r;
        if (!w.store->request(i).used() || !w.store->readRequest(i, r)) continue;
        char id[2 * store::HASH + 1];
        hexstr::encode(r.id, store::HASH, id);
        const bool closed = w.store->requestClosed(i);
        printf("reg %s slot=%zu num=%04u id=%s type=%u origin=%u stage=%u flags=%u dec=%u drev=%u rmax=%u rrcv=%d att=%u next=%u "
               "shi=%u rhi=%u gen=%u closed=%d alarm=%u\n",
               label, i, store::shortNumber(r.id), id, r.type, r.origin, static_cast<unsigned>(r.stage), r.flags, r.decision, r.decisionRev,
               r.rMax, r.rRcv, r.attempts, r.nextTryS, r.statusHi, r.replyHi, r.gen, closed, w.store->request(i).alarmS);
    }
}

void dumpInbox(World& w, const char* label) {
    for (size_t i = 0; i < store::INBOX_SLOTS; ++i) {
        store::Message m;
        if (!w.store->message(i).used() || !w.store->readMessage(i, m)) continue;
        printf("msg %s slot=%zu type=%u msg=%u read=%d event=%u source=%u sa1=%s\n", label, i, m.type, m.number, m.read, m.event, m.source, m.sa1);
    }
}

// Ekran sterowany z wejścia (bez "H" sam model, z "H" dołączona konsola nad magazynem):
// "L <0-2>" język po restarcie, "S <0-2>" start z wyborem języka, "K <UP|DOWN|OK|BACK> <ms>" przycisk,
// "KD/KU <przycisk> <ms>" naciśnięcie i zwolnienie, "T <ms>" czas, "P <0|1>" tryb przygotowania,
// "Q <0|1>" cisza, "O <0|1>" radio, "U <s>" kontakt, "N <n>" nowe, "C <n> <s>" kolejka, "V <mV>" napięcie,
// "X <rxok> <rxbad> <tx> <drop> <defer> <debt_ms>", "F <hz>" odchyłka, "PC <słyszany> <s> <in> <out> <odrzuty>"
// komputer stanowiska, "PP <znany> <wejścia> <czas_znany> <s> <konfiguracja> <sha>" wejścia w tryb przygotowania, "R" ekran, "M" lista WIADOMOŚCI, "B" bajty odczytane z FRAM, "W <tekst>" łamanie,
// "D <s>" czas, "G <tekst>" glify. Polecenia stacji (małe litery): zob. world().
int world() {
    World* wp = new World();
    World& w = *wp;
    w.start();
    w.model.start(ui::Lang::PL);
    ui::Status status;
    status.version = "bench-a-test";
    status.name = "WICI-000000";
    const char* const names[] = {"UP", "DOWN", "OK", "BACK"};
    static char line[16384];
    // Laptop czyta port po każdym poleceniu programu testowego: wiersze z kolejki wyjściowej, a migawka
    // biegnie dalej (poll), dopóki jest miejsce.
    const auto drain = [&w]() {
        while (!w.stalled) {
            size_t n = 0;
            const char* data = w.proto->output(n);
            if (!n) {
                if (!w.proto->snapshotActive()) return;
                w.proto->poll(w.ms);
                continue;
            }
            for (size_t i = 0; i < n; ++i) {
                if (data[i] != '\n') { w.received += data[i]; continue; }
                printf("<- %s\n", w.received.c_str());
                w.received.clear();
            }
            w.proto->consume(n);
        }
    };
    while (fgets(line, sizeof(line), stdin)) {
        drain();
        char* nl = strchr(line, '\n');
        if (nl) *nl = '\0';
        char cmd[16] = "";
        sscanf(line, "%15s", cmd);
        const char* arg = strchr(line, ' ') ? strchr(line, ' ') + 1 : "";
        unsigned a = 0, b = 0, c = 0, d = 0, e = 0, f = 0;
        char word[16];
        char hex[80] = "";
        if (!strcmp(cmd, "readfail")) {   // readfail LICZBA [PO]: odmowa LICZBY odczytów rejestru po pominięciu PO
            int count = 0, skip = 0;
            sscanf(arg, "%d %d", &count, &skip);
            w.ram.readFailures = count;
            w.ram.readSkip = skip;
        }
        else if (!strcmp(cmd, "restart")) {
            const store::Begin result = w.start();
            printf("begin %s\n", store::beginName(result));
        } else if (!strcmp(cmd, "wipe")) {
            // Nowy układ FRAM (same 0xFF), start magazynu od zera.
            std::fill(w.ram.bytes.begin(), w.ram.bytes.end(), static_cast<uint8_t>(0xFF));
            const store::Begin result = w.start();
            printf("begin %s\n", store::beginName(result));
        } else if (!strcmp(cmd, "now")) {
            w.ms = static_cast<uint32_t>(strtoul(arg, nullptr, 10)) * 1000;
            w.store->now(w.ms / 1000);
        } else if (!strcmp(cmd, "ms")) {
            w.ms = static_cast<uint32_t>(strtoul(arg, nullptr, 10));
            w.store->now(w.ms / 1000);
        } else if (!strcmp(cmd, "cfg")) commitConfig(w, arg, false);
        else if (!strcmp(cmd, "cfgbad")) commitConfig(w, arg, true);
        else if (!strcmp(cmd, "cfgdump")) dumpConfig(w.store->config());
        else if (!strcmp(cmd, "staged")) {
            sscanf(arg, "%u %u", &a, &b);
            std::vector<uint8_t> out(b);
            const bool ok = w.store->configStaged(a, out.data(), b);
            printf("staged %d %.*s\n", ok, static_cast<int>(b), reinterpret_cast<const char*>(out.data()));
        } else if (!strcmp(cmd, "sub")) {
            sa1::Message m;
            const char* why = sa1::decode(arg, strlen(arg), m);
            if (why) { printf("sub err %s\n", why); continue; }
            station::Stored s;
            const station::Result result = w.app->submit(m, s);
            printf("sub %s %d %d %04u\n", RESULTS[static_cast<int>(result)], s.duplicate, s.released, s.number);
        } else if (!strcmp(cmd, "create")) {
            char text[200] = "";
            sscanf(arg, "%u %u %u %199[^\n]", &a, &b, &c, text);
            uint16_t number = 0;
            const station::Result result = w.app->create(static_cast<uint8_t>(a), static_cast<uint16_t>(b), static_cast<uint8_t>(c), text, number);
            printf("create %s %04u\n", RESULTS[static_cast<int>(result)], number);
        } else if (!strcmp(cmd, "revise")) {
            char text[200] = "";
            const int fields = sscanf(arg, "%u %u %u %199[^\n]", &a, &b, &c, text);
            const int slot = w.slotOf(a);
            const station::Result result = slot < 0 ? station::Result::NOT_FOUND
                                                    : w.app->revise(static_cast<uint16_t>(slot), static_cast<uint16_t>(b), static_cast<uint8_t>(c),
                                                                    fields == 4 ? text : nullptr);
            printf("revise %s\n", RESULTS[static_cast<int>(result)]);
        } else if (!strcmp(cmd, "cancel")) {
            uint8_t id[store::HASH] = {};
            hexstr::decode(arg, id, store::HASH);
            bool released = false;
            const station::Result result = w.app->cancel(id, released);
            printf("cancel %s %d\n", RESULTS[static_cast<int>(result)], released);
        } else if (!strcmp(cmd, "test")) {
            uint8_t nonce[store::NONCE] = {};
            hexstr::decode(arg, nonce, store::NONCE);
            station::Stored s;
            const station::Result result = w.app->test(nonce, s);
            printf("test %s ", RESULTS[static_cast<int>(result)]);
            printLower(s.id, store::HASH);
            printf(" %d\n", s.released);
        } else if (!strcmp(cmd, "stest")) {
            const station::Result result = w.app->scheduleTest(atoi(arg) != 0);
            printf("stest %s\n", RESULTS[static_cast<int>(result)]);
        } else if (!strcmp(cmd, "pause")) {
            const bool ok = w.app->pauseTest(atoi(arg) != 0);
            printf("pause %d %d\n", ok, w.app->testPaused());
        } else if (!strcmp(cmd, "backup")) {
            const bool ok = w.app->switchBackup();
            printf("backup %d\n", ok);
        } else if (!strcmp(cmd, "silence")) {
            const int fields = sscanf(arg, "%u %64s", &a, hex);
            uint8_t id[store::HASH] = {};
            const bool exception = fields == 2 && hexstr::decode(hex, id, store::HASH);
            const bool ok = w.app->setSilence(a != 0, exception ? id : nullptr, w.services.sw);
            printf("silence %d\n", ok);
        } else if (!strcmp(cmd, "switch")) w.services.sw = atoi(arg) != 0;
        else if (!strcmp(cmd, "radio")) w.services.ready = atoi(arg) != 0;
        else if (!strcmp(cmd, "busy")) w.services.busyFlag = atoi(arg) != 0;
        else if (!strcmp(cmd, "refuse")) w.services.refuse = atoi(arg) != 0;
        else if (!strcmp(cmd, "oneslot")) w.services.oneSlot = atoi(arg) != 0;
        else if (!strcmp(cmd, "writes")) printf("writes %s %zu\n", arg, w.ram.writeCalls);
        else if (!strcmp(cmd, "unknown")) w.services.unknown = atoi(arg) != 0;
        else if (!strcmp(cmd, "poll")) {
            w.app->poll();
            printf("inflight %zu\n", w.app->inFlight());
        } else if (!strcmp(cmd, "rcpt")) {
            sscanf(arg, "%u %u", &a, &b);
            if (w.services.ownHandle == a) w.services.ownHandle = 0;
            w.app->receipt(a, b != 0);
        } else if (!strcmp(cmd, "in")) {
            char from[2 * store::HASH + 1] = "00000000000000000000000000000000";
            if (w.store->recipient()) hexstr::encode(w.store->recipient(), store::HASH, from);
            deliver(w, from, arg);
        } else if (!strcmp(cmd, "infrom")) {
            sscanf(arg, "%64s", hex);
            deliver(w, hex, arg + strlen(hex) + 1);
        } else if (!strcmp(cmd, "inraw")) {
            const bool resolved = w.app->received(reinterpret_cast<const uint8_t*>(arg), strlen(arg));
            printf("rx %d 0\n", resolved);
        } else if (!strcmp(cmd, "inenv")) {
            int offset = 0;
            const int fields = sscanf(arg, "%u %u %u %n", &a, &b, &c, &offset);
            const bool resolved = fields == 3 && w.app->receivedEnvelope(
                static_cast<uint16_t>(a), static_cast<uint16_t>(b), static_cast<uint16_t>(c),
                reinterpret_cast<const uint8_t*>(arg + offset), strlen(arg + offset));
            printf("envrx %d\n", resolved);
        } else if (!strcmp(cmd, "reg")) dumpRegister(w, arg);
        else if (!strcmp(cmd, "inbox")) dumpInbox(w, arg);
        else if (!strcmp(cmd, "stats")) {
            const station::Stats& s = w.app->stats();
            printf("stats %s sent=%u delivered=%u failed=%u received=%u rejected=%u skipped=%u bulletins=%u full=%u evicted=%u\n", arg, s.sent,
                   s.delivered, s.failed, s.received, s.rejected, s.skipped, s.bulletinsSkipped, s.inboxFull, s.evicted);
        } else if (!strcmp(cmd, "alarm")) {
            station::Alarm al;
            const bool any = w.app->alarm(al);
            const bool cause = w.app->alarmCause();
            if (any) printf("alarm %u %04u %u cause=%d\n", static_cast<unsigned>(al.kind), al.number, al.minutes, cause);
            else printf("alarm none cause=%d\n", cause);
        } else if (!strcmp(cmd, "poweron")) {
            const store::Begin result = w.start();   // włączenie zasilania: restart magazynu i powerOn()
            w.app->powerOn();
            printf("begin %s\n", store::beginName(result));
        } else if (!strcmp(cmd, "ackalarm")) {
            station::Alarm al;
            if (w.app->alarm(al)) w.app->ackAlarm(al);
        } else if (!strcmp(cmd, "parent")) {
            printf("wake %d\n", w.app->parentHeard(atoi(arg) != 0));
        } else if (!strcmp(cmd, "retry")) {
            sscanf(arg, "%u %u %u %u", &a, &b, &c, &d);
            printf("retry %u\n", station::Station::retryDelayS(static_cast<uint16_t>(a), b != 0, c, d));
        } else if (!strcmp(cmd, "sevents")) {
            unsigned ok = 0;
            for (unsigned i = 0; i < strtoul(arg, nullptr, 10); ++i) ok += w.app->stationEvent(store::PREP, i);
            printf("sevents %u\n", ok);
        } else if (!strcmp(cmd, "powerev")) {   // źródło (1: ogniwa), kod alarmu, mV ogniw, mV 12 V (main.cpp)
            sscanf(arg, "%u %u %u %u", &a, &b, &c, &d);
            printf("powerev %d\n", w.app->powerEvent(a != 0, static_cast<uint8_t>(b), static_cast<uint16_t>(c), static_cast<uint16_t>(d)));
        } else if (!strcmp(cmd, "radioev")) {
            const bool ok = w.app->radioEvent(atoi(arg) != 0);
            printf("radioev %d\n", ok);
        } else if (!strcmp(cmd, "sa1s")) {
            for (size_t i = 0; i < store::REGISTER_SLOTS; ++i) {
                store::Request r;
                if (w.store->request(i).used() && w.store->readRequest(i, r)) printf("sa1 %04u %s\n", store::shortNumber(r.id), r.sa1);
            }
        } else if (!strcmp(cmd, "diag")) {
            const store::Diagnostics& g = w.store->diagnostics();
            printf("diag ok=%d corrupt=%u replayed=%u scrubbed=%u cfgcorrupt=%d head=%u min=%u requests=%zu messages=%zu free=%d ident=%d "
                   "receiver=%u silence=%d paused=%d epoch=",
                   w.store->ok(), g.corruptSlots, g.replayed, g.scrubbed, g.configCorrupt, w.store->head(), w.store->minEvent(),
                   w.store->requestCount(), w.store->messageCount(), w.store->freeRequestSlot(), w.store->identitySaved(),
                   w.store->meta().receiver, w.store->meta().silence, w.store->meta().testPaused);
            printLower(w.store->meta().epoch, store::EPOCH);
            printf("\n");
        } else if (!strcmp(cmd, "ev")) {
            store::Event ev;
            const bool ok = w.store->readEvent(static_cast<uint32_t>(strtoul(arg, nullptr, 10)), ev);
            printf("ev %d %u kind=%u a=%u value=%u\n", ok, ev.ev, static_cast<unsigned>(ev.kind), ev.a, ev.value);
        } else if (!strcmp(cmd, "slot")) {
            printf("slot %d state=%u\n", atoi(arg), static_cast<unsigned>(w.store->request(static_cast<size_t>(atoi(arg))).state));
        } else if (!strcmp(cmd, "close")) {
            const bool ok = w.store->close(w.store->head());
            printf("close %d\n", ok);
        } else if (!strcmp(cmd, "maintain")) {
            unsigned rounds = 0;
            while (w.store->maintain()) ++rounds;
            printf("maintain %u\n", rounds);
        } else if (!strcmp(cmd, "destroy")) {
            const bool ok = w.store->destroy();
            printf("destroy %d\n", ok);
        } else if (!strcmp(cmd, "destroykeep")) {
            const uint32_t at = store::FRAM_END - 512;
            const uint8_t marker[2] = {0x57, 0xa5};
            w.ram.write(at, marker, sizeof(marker));
            const bool ok = w.store->destroy(true);
            uint8_t saved[2] = {};
            w.ram.read(at, saved, sizeof(saved));
            printf("destroykeep %d %02x%02x %d\n", ok, saved[0], saved[1], w.store->identitySaved());
        } else if (!strcmp(cmd, "garbage")) {
            // Cała FRAM ze wzorem testowym (program diagnostyczny L0): bariera przeniesienia uszkodzona, więc jak
            // w main.cpp dziennik jest tylko odczytany, a Store::begin nie jest wołane. Potem ZNISZCZ DANE
            // (BenchHost::destroy) i restart: bariera pusta, dziennik i magazyn startują.
            uint32_t x = 0x2545F491u;
            for (uint8_t& b : w.ram.bytes) { x ^= x << 13; x ^= x >> 17; x ^= x << 5; b = static_cast<uint8_t>(x); }
            migration_state::Barrier before(w.ram);
            const bool barrierBefore = before.begin();
            w.stop();
            w.journal = new journal::Journal(w.ram);
            const bool read = w.journal->begin();
            w.store = new store::Store(w.ram, *w.journal, storeRandom, "p1");
            const bool ok = w.store->destroy();
            migration_state::Barrier after(w.ram);
            const bool barrierAfter = after.begin();
            const store::Begin result = w.start();
            printf("garbage %d %d %d %d %d %s %d\n", barrierBefore, read, ok, barrierAfter, after.permitsTransmit(),
                   store::beginName(result), w.journal->formatState() == journal::FormatState::READY);
        } else if (!strcmp(cmd, "ident")) {
            const bool ok = w.store->setIdentitySaved();
            printf("ident %d %d\n", ok, w.store->identitySaved());
        } else if (!strcmp(cmd, "destroying")) {
            const bool ok = w.journal->writeFormat(journal::FormatState::DESTROYING, w.journal->formatFlags());
            printf("destroying %d\n", ok);
        } else if (!strcmp(cmd, "txreq")) {
            // Wpis rejestru wprost przez transakcję: gniazdo, bajt id, r_max, nowy wpis.
            sscanf(arg, "%u %x %u %u", &a, &b, &c, &d);
            store::Request r;
            memset(r.id, static_cast<int>(b), store::HASH);
            hexstr::encode(r.id, store::HASH, hex);
            r.rMax = static_cast<uint16_t>(c);
            r.sa1Length = static_cast<uint16_t>(snprintf(r.sa1, sizeof(r.sa1), "[1,0,\"%s\",%u,1,1,\"a\",\"\",0]", hex, c));
            r.createdS = r.changedS = w.store->now();
            store::Tx tx(*w.store);
            tx.request(static_cast<uint16_t>(a), r, d != 0);
            const bool ok = tx.commit();
            printf("txreq %d %d\n", ok, w.store->ok());
        } else if (!strcmp(cmd, "tear")) w.ram.budget = atol(arg);
        else if (!strcmp(cmd, "flip")) w.ram.bytes[strtoul(arg, nullptr, 0)] ^= 0x01;
        else if (!strcmp(cmd, "poke")) {
            sscanf(arg, "%u %u", &a, &b);
            w.ram.bytes[a] = static_cast<uint8_t>(b);
        }
        else if (!strcmp(cmd, "addr")) {
            printf("addresses %zu selected %zu", w.store->addressCount(), w.store->selectedAddress());
            for (size_t i = 0; i < w.store->addressCount(); ++i) printf(" |%s", w.store->addressAt(i));
            printf(" |location %s\n", w.store->address());
        } else if (!strcmp(cmd, "sel")) w.store->selectAddress(strtoul(arg, nullptr, 10));
        else if (!strcmp(cmd, "connect")) w.proto->connected(w.ms);
        else if (!strcmp(cmd, "stall")) w.stalled = atoi(arg) != 0;
        else if (!strcmp(cmd, "markread")) printf("markread %d\n", w.app->markRead(static_cast<uint32_t>(strtoul(arg, nullptr, 10))));
        else if (!strcmp(cmd, "queue")) {
            size_t n = 0;
            w.proto->output(n);
            printf("queue accepts=%d snapshot=%d dropped=%u first=%zu\n", w.proto->acceptsInput(), w.proto->snapshotActive(),
                   w.proto->stats().dropped, n);
        }
        else if (!strcmp(cmd, "disconnect")) w.proto->disconnected();
        else if (!strcmp(cmd, "usb")) {
            w.proto->feed(arg, strlen(arg), w.ms);
            w.proto->feed("\n", 1, w.ms);
        } else if (!strcmp(cmd, "usbraw")) {
            const std::string longLine(strtoul(arg, nullptr, 10), 'x');
            w.proto->feed(longLine.data(), longLine.size(), w.ms);
            w.proto->feed("\n", 1, w.ms);
        } else if (!strcmp(cmd, "upoll")) w.proto->poll(w.ms);
        else if (!strcmp(cmd, "prep")) w.host.prepFlag = atoi(arg) != 0;
        else if (!strcmp(cmd, "migration")) snprintf(w.host.migrationName, sizeof(w.host.migrationName), "%s", arg);
        else if (!strcmp(cmd, "announce")) w.host.announceOk = atoi(arg) != 0;
        else if (!strcmp(cmd, "diagpad")) w.host.diagPad = atoi(arg);
        else if (!strcmp(cmd, "cause")) printf("cause %d\n", w.con->alarmCause());
        else if (!strcmp(cmd, "ask")) {
            char detail[32] = "";
            sscanf(arg, "%u %31s", &a, detail);
            w.model.ask(static_cast<ui::Question>(a), detail);
        } else if (!strcmp(cmd, "answer")) printf("answer %u\n", static_cast<unsigned>(w.model.answer()));
        else if (!strcmp(cmd, "dismiss")) w.model.dismiss();
        else if (!strcmp(cmd, "H")) {
            w.hosted = true;
            w.model.attach(w.con);
        } else if (!strcmp(cmd, "alarms")) {
            w.model.attachAlarms(w.con);  // main.cpp bez magazynu
        } else if (sscanf(line, "L %u", &a) == 1) w.model.restore(static_cast<ui::Lang>(a), ui::Screen::MAIN);
        else if (sscanf(line, "S %u", &a) == 1) w.model.start(static_cast<ui::Lang>(a));
        else if (sscanf(line, "PC %u %u %u %u %u", &a, &b, &c, &d, &e) == 5) {
            status.computerHeard = a; status.computerS = b; status.usbIn = c; status.usbOut = d; status.usbDrop = e;
        } else if (sscanf(line, "PP %u %u %u %u %u %x", &a, &b, &c, &d, &e, &f) == 6) {
            status.prepKnown = a; status.prepEntries = b; status.prepAgeKnown = c; status.prepAgeS = d;
            status.prepConfig = e; status.prepConfigSha = static_cast<uint16_t>(f);
        } else if (sscanf(line, "KD %15s %u", word, &a) == 2 || sscanf(line, "KU %15s %u", word, &a) == 2) {
            size_t i = 0;
            while (i < 4 && strcmp(word, names[i])) ++i;
            if (i < 4) { if (line[1] == 'D') w.model.down(static_cast<ui::Button>(i), a); else w.model.up(static_cast<ui::Button>(i), a); }
        } else if (sscanf(line, "K %15s %u", word, &a) == 2) {
            size_t i = 0;
            while (i < 4 && strcmp(word, names[i])) ++i;
            if (i < 4) w.model.press(static_cast<ui::Button>(i), a);
        } else if (sscanf(line, "T %u", &a) == 1) w.model.tick(a);
        else if (sscanf(line, "P %u", &a) == 1) status.prep = a;
        else if (sscanf(line, "Q %u", &a) == 1) { status.silence = a; w.services.forced = a; }
        else if (sscanf(line, "O %u", &a) == 1) { status.radioOk = a; status.channelJammed = false; w.con->setRadioFault(!a); }   // jak main.cpp: jedno źródło
        else if (sscanf(line, "J %u", &a) == 1) {   // zagłuszanie kanału: druga przyczyna awarii radia (main.cpp)
            status.radioOk = !a; status.channelJammed = a; w.con->setRadioFault(a, a);
        }
        else if (sscanf(line, "W %u", &a) == 1) { status.stackOk = a; w.con->setStackFault(!a); }   // stos sieciowy działa
        else if (sscanf(line, "MF %u", &a) == 1) w.con->setMigrationFrozen(a);   // przeniesienie w toku (main.cpp)
        else if (sscanf(line, "U %u", &a) == 1) status.contactS = a;
        else if (sscanf(line, "N %u", &a) == 1) status.newMessages = a;
        else if (sscanf(line, "C %u %u", &a, &b) == 2) { status.queued = a; status.queueAgeS = b; }
        else if (sscanf(line, "V %u", &a) == 1) status.millivolts = static_cast<uint16_t>(a);
        else if (sscanf(line, "PW %u %u %u", &a, &b, &c) == 3) {   // źródło (1: 12 V), pomiar ogniw, napięcie ogniw (main.cpp)
            status.mains12 = a; status.cellsMeasured = b; status.cellMillivolts = static_cast<uint16_t>(c);
        } else if (sscanf(line, "PO %u", &a) == 1) status.powerOff = static_cast<ui::PowerOff>(a);   // wyłączanie (main.cpp)
        else if (sscanf(line, "CH %u %u", &a, &b) == 2) { status.cellHoursKnown = a; status.cellHours = b; }   // szacunek (main.cpp)
        else if (sscanf(line, "CL %u", &a) == 1) {   // alarmy energii: bit 0 wymien_ogniwa, 1 odlaczone_12v, 2 za_wysokie_12v
            status.replaceCells = a & 1; status.mainsLow = a & 2; status.mainsHigh = a & 4;
            w.con->setPowerAlarms(a & 1, a & 2, a & 4);
        }
        else if (!strcmp(cmd, "remind")) printf("remind %d\n", w.con->remindCells());
        else if (sscanf(line, "X %u %u %u %u %u %u", &a, &b, &c, &d, &e, &f) == 6) {
            status.rxOk = a; status.rxBad = b; status.txDatagrams = c; status.txDrop = d; status.deferrals = e; status.debtMs = f;
        } else if (sscanf(line, "F %u", &a) == 1) { status.foffValid = true; status.foffHz = static_cast<int32_t>(a); }
        else if (!strcmp(line, "M")) {
            const size_t count = w.con->itemCount();
            printf("items %zu\n", count);
            for (size_t i = 0; i < count; ++i) {
                ui::Item item;
                if (!w.con->item(i, item)) continue;
                printf("item %d %u %04u %u %u %u %u %u %d %u %d |%s\n", item.own, item.type, item.number, item.category, item.people, item.urgency,
                       static_cast<unsigned>(item.stage), item.decision, item.sentOnce, item.attempts, item.unread, item.text);
            }
        } else if (!strcmp(line, "B")) {
            printf("read %zu\n", w.ram.readBytes);
            w.ram.readBytes = 0;
        } else if (line[0] == 'R' && !line[1]) {
            if (w.hosted) status.newMessages = static_cast<uint32_t>(w.store->unread());
            ui::Lines lines;
            w.model.render(status, lines);
            printf("screen %s %d\n", ui::screenName(w.model.screen()), static_cast<int>(w.model.language()));
            for (size_t i = 0; i < ui::LINES; ++i) printf("%d|%s\n", lines.inverted[i], lines.text[i]);
        } else if (line[0] == 'W' && line[1] == ' ') {
            char out[8][ui::LINE_BYTES];
            const size_t n = ui::wrap(line + 2, out, 8);
            printf("wrap %zu\n", n);
            for (size_t i = 0; i < n; ++i) printf("|%s\n", out[i]);
        } else if (sscanf(line, "D %u", &a) == 1) {
            char out[3][24];
            for (size_t l = 0; l < 3; ++l) ui::duration(a, static_cast<ui::Lang>(l), out[l], sizeof(out[l]));
            printf("%s|%s|%s\n", out[0], out[1], out[2]);
        } else if (line[0] == 'G' && line[1] == ' ') {
            const char* p = line + 2;
            size_t missing = 0, total = 0;
            for (uint32_t cp = font::next(p); cp; cp = font::next(p)) { ++total; if (!font::has(cp)) ++missing; }
            printf("glyphs %zu %zu\n", total, missing);
        } else if (line[0]) {
            printf("unknown command %s\n", line);
            delete wp;
            return 3;
        }
    }
    drain();
    delete wp;
    return 0;
}

// --- P1 -----------------------------------------------------------------------------------------

// Wszystkie długości 1..600 z danymi i % 256 i identyfikatorem "12345678": jedna ramka na wiersz.
int buildAll() {
    uint8_t data[p1frame::MAX_DATAGRAM];
    for (size_t i = 0; i < sizeof(data); ++i) data[i] = static_cast<uint8_t>(i);
    const uint8_t id[8] = {'1', '2', '3', '4', '5', '6', '7', '8'};
    for (size_t length = 1; length <= p1frame::MAX_DATAGRAM; ++length) {
        const uint8_t count = p1frame::fragmentCount(length);
        for (uint8_t index = 0; index < count; ++index) {
            uint8_t frame[p1frame::MAX_FRAME];
            const size_t n = p1frame::buildFrame(data, length, id, index, frame);
            printf("%zu %u ", length, index);
            printHex(frame, n);
            printf("\n");
        }
    }
    return 0;
}

// Składanie sterowane z wejścia: "P <ms> <hex>" ramka, "X <ms>" wygaszanie, "S" statystyki, "A" liczba prób.
int assembleScript() {
    p1frame::Assembler assembler;
    char line[4096];
    while (fgets(line, sizeof(line), stdin)) {
        unsigned long ms = 0;
        char hex[2048];
        if (sscanf(line, "P %lu %2047s", &ms, hex) == 2) {
            uint8_t frame[p1frame::MAX_FRAME + 8];
            const size_t n = strlen(hex) / 2;
            if (n > sizeof(frame)) { printf("too long\n"); continue; }
            for (size_t i = 0; i < n; ++i) { unsigned v; sscanf(hex + 2 * i, "%2x", &v); frame[i] = static_cast<uint8_t>(v); }
            p1frame::Fragment fragment;
            const p1frame::Parse parse = p1frame::parseFrame(frame, n, fragment);
            if (parse != p1frame::Parse::OK) { printf("parse %s\n", p1frame::parseName(parse)); continue; }
            const p1frame::Outcome outcome = assembler.push(fragment, ms);
            printf("%s", p1frame::outcomeName(outcome));
            if (outcome == p1frame::Outcome::COMPLETE) {
                printf(" %zu ", assembler.completedLength());
                printHex(assembler.completed(), assembler.completedLength());
            }
            printf("\n");
        } else if (sscanf(line, "X %lu", &ms) == 1) {
            assembler.expire(ms);
            printf("expired\n");
        } else if (line[0] == 'S') {
            const p1frame::Stats& s = assembler.stats();
            printf("stats %u %u %u %u %u %u %u\n", s.stored, s.completed, s.duplicates, s.conflicts, s.late, s.evicted, s.expired);
        } else if (line[0] == 'A') {
            printf("active %zu\n", assembler.active());
        }
    }
    return 0;
}

int main(int argc, char** argv) {
    if (argc >= 3 && !strcmp(argv[1], "annun")) {
        // Kroki "<ms>/<znaczniki>/<nieprzeczytane>": S ekran alarmu, C przyczyna alarmu, Q cisza,
        // M wyciszony dźwięk, R przypomnienie (potwierdzony wymien_ogniwa); wynik na krok "<dioda>,<sygnał ms>".
        annunciator::Annunciator a;
        for (int i = 2; i < argc; ++i) {
            char flags[8] = {};
            unsigned ms = 0, unread = 0;
            if (sscanf(argv[i], "%u/%7[A-Z]/%u", &ms, flags, &unread) != 3 && sscanf(argv[i], "%u//%u", &ms, &unread) != 2) return 2;
            annunciator::Inputs in;
            in.alarmScreen = strchr(flags, 'S') != nullptr;
            in.alarmCause = strchr(flags, 'C') != nullptr;
            in.silence = strchr(flags, 'Q') != nullptr;
            in.muted = strchr(flags, 'M') != nullptr;
            in.remind = strchr(flags, 'R') != nullptr;
            in.unread = unread;
            const uint32_t beep = a.poll(ms, in);
            printf("%d,%u\n", a.led() ? 1 : 0, static_cast<unsigned>(beep));
        }
        return 0;
    }
    if (argc >= 3 && !strcmp(argv[1], "cells")) {
        // Kroki "<praca ms>/<uśpienie ms>/<nadawanie ms>/<ostatni mV>/<średnia mV>/<1: ogniwa>"; pierwszy argument
        // "B<µWh>/<mV>/<1: ogniwa>" podaje stan z FRAM ("B-" bez stanu). Wynik na krok: zapis, zużyta energia [µWh],
        // średni pobór [µW], godziny, godziny przy wymien_ogniwa, nowe komplety.
        cells::Estimator e;
        cells::Saved saved;
        unsigned used = 0, mv = 0, on = 0;
        if (sscanf(argv[2], "B%u/%u/%u", &used, &mv, &on) == 3) {
            saved.valid = true; saved.usedUwh = used; saved.lastMv = static_cast<uint16_t>(mv); saved.lastOnCells = on;
        }
        e.begin(saved);
        for (int i = 3; i < argc; ++i) {
            unsigned awake = 0, slept = 0, tx = 0, last = 0, mean = 0, onCells = 0;
            if (sscanf(argv[i], "%u/%u/%u/%u/%u/%u", &awake, &slept, &tx, &last, &mean, &onCells) != 6) return 2;
            const bool save = e.update(awake, slept, tx, static_cast<uint16_t>(last), static_cast<uint16_t>(mean), onCells);
            printf("%d %lu %lu %lu %lu %lu\n", save, static_cast<unsigned long>(e.usedUwh()), static_cast<unsigned long>(e.averageUw()),
                   static_cast<unsigned long>(e.hours(false)), static_cast<unsigned long>(e.hours(true)),
                   static_cast<unsigned long>(e.freshSets()));
        }
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "cellsfram")) {
        // Pierścień licznika ogniw w luce magazynów: pusty, zapisy, odczyt po „restarcie” (nowy Journal), ZNISZCZ DANE.
        RamStorage ram;
        journal::Journal j(ram);
        journal::SmallRecord r;
        const bool begun = j.begin();
        const bool blank = !j.loadCells(r);
        bool written = true;
        for (unsigned k = 1; k <= 20; ++k) written = written && j.writeCells(k * 1000, 6000 - k, k & 1);
        journal::Journal again(ram);
        again.begin();
        const bool loaded = again.loadCells(r);
        const bool inGap = std::all_of(ram.bytes.begin() + journal::CELLS_BASE + journal::CELLS_SLOTS * journal::SMALL_RECORD,
                                       ram.bytes.begin() + store::REGISTER_BASE, [](uint8_t b) { return b == 0xFF; });
        std::fill(ram.bytes.begin() + store::TX_BASE, ram.bytes.end(), 0xFF);   // ZNISZCZ DANE kasuje TX_BASE..FRAM_END
        journal::Journal erased(ram);
        erased.begin();
        printf("cellsfram %d %d %d %d %lu %lu %lu %d %d\n", begun, blank, written, loaded, static_cast<unsigned long>(r.a),
               static_cast<unsigned long>(r.b), static_cast<unsigned long>(r.c), inGap, !erased.loadCells(r));
        return 0;
    }
    if (argc >= 3 && !strcmp(argv[1], "converter")) {
        // Kroki "<ms>/<działanie>": T i t początek i koniec nadawania, S<ms> dźwięk (S0 noTone), M<tryb> tryb
        // (auto, pwm, burst), puste nic; po działaniu expire() jak pętla. Wynik na krok: PWM, dźwięk, zmiana
        // z expire(), czas do końca potrzeby brzęczyka (-1 bez dźwięku).
        converter::Supply c;
        for (int i = 2; i < argc; ++i) {
            char op[16] = {};
            unsigned ms = 0;
            if (sscanf(argv[i], "%u/%15s", &ms, op) < 1) return 2;
            if (op[0] == 'T') c.transmit(true);
            else if (op[0] == 't') c.transmit(false);
            else if (op[0] == 'S') c.sound(ms, static_cast<uint32_t>(strtoul(op + 1, nullptr, 10)));
            else if (op[0] == 'M') {
                converter::Mode mode = converter::Mode::AUTO;
                if (!converter::parseMode(op + 1, mode)) return 3;
                c.setMode(mode);
            }
            const bool changed = c.expire(ms);
            const uint32_t left = c.untilMs(ms);
            printf("%d %d %d %ld\n", c.pwm(), c.sounding(), changed, left == converter::NEVER ? -1L : static_cast<long>(left));
        }
        return 0;
    }
    if (argc >= 3 && !strcmp(argv[1], "shutdown")) {
        // Kroki "<ms>/<znaczniki>": I INT niski, E ogniwa wyczerpane, S zapis zakończony (saved() po poll()).
        // Wynik na krok: faza, powód, KILL, zmiana, wpis o nieudanym KILL, ponowienia, czas do następnej zmiany.
        shutdown::Sequence q;
        for (int i = 2; i < argc; ++i) {
            char flags[8] = {};
            unsigned ms = 0;
            if (sscanf(argv[i], "%u/%7[A-Z]", &ms, flags) < 1) return 2;
            const bool changed = q.poll(ms, strchr(flags, 'I') != nullptr, strchr(flags, 'E') != nullptr);
            if (strchr(flags, 'S')) q.saved(ms);
            const bool log = q.failedLog();
            if (log) q.logged();
            printf("%s %s %d %d %d %lu %ld\n", shutdown::phaseName(q.phase()), shutdown::reasonName(q.reason()), q.kill(), changed, log,
                   static_cast<unsigned long>(q.retries()), q.untilMs(ms) == 0xFFFFFFFFu ? -1L : static_cast<long>(q.untilMs(ms)));
        }
        return 0;
    }
    if (argc >= 3 && !strcmp(argv[1], "power")) {
        // Kroki "<ms>/<od nadawania ms>[/<mV pinu ogniw>/<mV pinu 12 V>]": poll(), a przy READ sample() z podanymi
        // napięciami (bez nich 1000 i 800 mV). Wynik na krok: krok, czas do następnego, pomiar, średnia ogniw,
        // ostatni pomiar ogniw, 12 V, źródło, wymien_ogniwa, wyłączenie, przerwane, alarm energii.
        static const char* STEPS[] = {"none", "enable", "read", "disable"};
        power::Monitor m;
        for (int i = 2; i < argc; ++i) {
            unsigned ms = 0, cells = 1000, mains = 800;
            long since = 0;
            if (sscanf(argv[i], "%u/%ld/%u/%u", &ms, &since, &cells, &mains) < 2) return 2;
            const power::Step step = m.poll(ms, since < 0 ? 0xFFFFFFFFu : static_cast<uint32_t>(since));
            if (step == power::Step::READ) m.sample(ms, cells, mains);
            printf("%s %lu %d %u %u %u %s %d %d %lu %s\n", STEPS[static_cast<int>(step)], static_cast<unsigned long>(m.untilMs(ms)),
                   m.measured(), m.cellsMv(), m.lastCellsMv(), m.mainsMv(), power::sourceName(m.source()), m.replaceCells(),
                   m.shutdown(), static_cast<unsigned long>(m.aborted()), power::alarmName(m.alarm()));
        }
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "ramfram")) {
        // FRAM image in PSRAM (fram_ram.h, board_xiao.h): power-on content, software restart, bounds.
        static size_t synced = 0;
        auto sync = [](const void*, size_t count) { synced += count; };
        fram::RamMemory none(sync);
        none.begin(nullptr);
        uint8_t byte = 0;
        printf("none %s %d %d\n", fram::partName(none.identify().part), none.read(0, &byte, 1), none.write(0, &byte, 1));
        std::vector<uint8_t> block(fram::RamMemory::BLOCK, 0xA5);   // PSRAM content after power-on
        fram::RamMemory first(sync);
        first.begin(block.data());
        const bool zeroed = std::all_of(block.begin() + fram::RamMemory::MARKER, block.end(), [](uint8_t b) { return b == 0; });
        printf("poweron %s %d %d %zu\n", fram::partName(first.identify().part), first.kept(), zeroed, synced);
        journal::Journal j(first);
        const bool begun = j.begin();
        const int blank = j.formatState() == journal::FormatState::BLANK;
        const bool clock = j.startClock() && j.writeClock(500);
        store::Store st(first, j, storeRandom, "lora-sf7");
        st.now(10);
        const store::Begin b1 = st.begin();
        printf("new %d %d %d %s\n", begun, blank, clock, store::beginName(b1));
        fram::RamMemory again(sync);   // software restart: the same block with its marker
        again.begin(block.data());
        journal::Journal j2(again);
        j2.begin();
        j2.startClock();
        store::Store st2(again, j2, storeRandom, "lora-sf7");
        st2.now(20);
        const store::Begin b2 = st2.begin();
        printf("restart %d %u %u %s\n", again.kept(), j2.counterAtStart(), j2.starts(), store::beginName(b2));
        uint8_t two[2] = {1, 2};
        printf("bounds %d %d %d %d\n", again.write(fram::SIZE - 2, two, 2), again.write(fram::SIZE - 1, two, 2),
               again.read(fram::SIZE, two, 1), again.write(0xFFFFFFFFu, two, 2));
        block[3] ^= 1;   // marker damaged (another block, other content): cleared again
        fram::RamMemory moved(sync);
        moved.begin(block.data());
        journal::Journal j3(moved);
        j3.begin();
        printf("moved %d %d\n", moved.kept(), j3.formatState() == journal::FormatState::BLANK);
        return 0;
    }
    if (argc >= 2 && !strcmp(argv[1], "reqargs")) {
        uint32_t count = 0;
        int32_t textBytes = 0;
        if (!cmdargs::parseRequest(argv + 2, static_cast<size_t>(argc - 2), sa1::TEXT_MAX, count, textBytes)) { printf("err\n"); return 0; }
        char text[sa1::TEXT_MAX + 1];
        cmdargs::requestText(count, textBytes, text, sizeof(text));
        printf("ok %u %d %zu [%s]\n", count, textBytes, strlen(text), text);
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "framid")) {
        uint8_t id[fram::ID_BYTES] = {};
        for (size_t i = 0; i < fram::ID_BYTES && argv[2][2 * i] && argv[2][2 * i + 1]; ++i) {
            char byte[3] = {argv[2][2 * i], argv[2][2 * i + 1], 0};
            id[i] = static_cast<uint8_t>(strtoul(byte, nullptr, 16));
        }
        printf("%s\n", fram::partName(fram::classify(id)));
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "world")) return world();
    if (argc >= 3 && !strcmp(argv[1], "sha")) return shaCommand(argc, argv);
    if (argc >= 4 && !strcmp(argv[1], "drbg")) return drbgCommand(argc, argv);
    if (argc == 3 && !strcmp(argv[1], "health")) {
        // health <odczyt źródła entropii>: 1, gdy przechodzi test zdrowia
        const std::vector<uint8_t> entropy = unhex(argv[2]);
        printf("%d\n", drbg::healthy(entropy.data(), entropy.size()));
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "cfgparse")) return configParse(argv[2]);
    if (argc == 3 && !strcmp(argv[1], "crc32")) {
        printf("%08X\n", crc32::of(reinterpret_cast<const uint8_t*>(argv[2]), strlen(argv[2])));
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "sa1")) {
        sa1::Message m;
        const char* why = sa1::decode(argv[2], strlen(argv[2]), m);
        if (why) { printf("err %s\n", why); return 0; }
        char out[sa1::MAX_CONTENT + 1];
        const size_t n = sa1::encode(m, out, sizeof(out));
        printf("ok %zu %s\n", n, n ? out : "");
        return 0;
    }
    if (argc >= 3 && !strcmp(argv[1], "config")) {
        const char* why = nullptr;
        const size_t n = sa1::buttonConfigurationSize(argv[2], const_cast<const char* const*>(argv + 3), static_cast<size_t>(argc - 3), &why);
        if (n) printf("ok %zu\n", n); else printf("err %s\n", why);
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "crc")) {
        printf("%04X\n", p1::crc16(reinterpret_cast<const uint8_t*>(argv[2]), strlen(argv[2])));
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "journal")) return journalScenario();
    if (argc == 2 && !strcmp(argv[1], "journal_adopt")) {
        RamStorage memory;
        journal::Journal source(memory);
        source.begin();
        source.startClock();
        source.writeClock(500);
        const bool changed = source.adoptClock(900);
        journal::Journal resumed(memory);
        resumed.begin();
        printf("adopt %d %u %u %u\n", changed, resumed.clock().a, resumed.clock().b,
               resumed.clock().a - resumed.clock().b);
        resumed.startClock();
        printf("restart %u %u %u\n", resumed.clock().a, resumed.clock().b,
               resumed.clock().a - resumed.clock().b);
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "journal_prep")) return journalPrepScenario();
    if (argc == 2 && !strcmp(argv[1], "buildall")) return buildAll();
    if (argc == 2 && !strcmp(argv[1], "assemble")) return assembleScript();
    if ((argc == 4 || argc == 5) && !strcmp(argv[1], "frame")) {
        uint8_t frame[testframe::MAX_LENGTH];
        const size_t length = strtoul(argv[2], nullptr, 10);
        const uint16_t seq = static_cast<uint16_t>(strtoul(argv[3], nullptr, 10));
        const testframe::Fill fill = argc == 5 ? static_cast<testframe::Fill>(atoi(argv[4])) : testframe::Fill::PN9;
        if (!testframe::build(frame, length, seq, fill)) { printf("build failed\n"); return 1; }
        for (size_t i = 0; i < length; ++i) printf("%02X", frame[i]);
        printf("\n");
        uint16_t back = 0;
        const bool ok = testframe::check(frame, length, &back);
        frame[2] ^= 0x01;  // one flipped bit must fail the check (length 4 flips a CRC byte)
        const bool corrupt = testframe::check(frame, length, nullptr);
        printf("%s %u %s\n", ok ? "ok" : "bad", back, corrupt ? "accepted" : "rejected");
        return 0;
    }
    return 2;
}
"""

# Klucze tożsamości odbiorcy w próbach (dowolne 64 B wystarczą do skrótów).
MAIN_KEY = bytes(range(64))
BACKUP_KEY = bytes(range(64, 128))
SELF = "ab" * 16


def destination(key, name):
    """Reticulum destination hash: sha256(sha256(name)[:10] + sha256(key)[:16])[:16]."""
    return hashlib.sha256(hashlib.sha256(name.encode()).digest()[:10] + hashlib.sha256(key).digest()[:16]).digest()[:16]


def card(key):
    return {"lxmf": destination(key, "lxmf.delivery").hex(), "key": key.hex()}


MAIN_SA1 = destination(MAIN_KEY, "wici.sa1").hex()
BACKUP_SA1 = destination(BACKUP_KEY, "wici.sa1").hex()


def station_doc(addresses=("Szkoła, wejście B",), phrases=None, stations=2, profile="p1", **extra):
    doc = {"role": "stacja", "addresses": list(addresses), "receiver": {"main": card(MAIN_KEY), "backup": card(BACKUP_KEY)},
           "stations": stations, "phrases": phrases if phrases is not None else [], "ifac": "11" * 16,
           "radio": {"profile": profile}}
    doc.update(extra)
    if "network" in doc and "priority_keys" not in doc:
        doc["priority_keys"] = [{"id": 5, "ed25519": "ab" * 32, "x25519": "cd" * 32}]
    return doc


def node_doc(profile="p1"):
    return {"role": "wezel", "ifac": "22" * 16, "radio": {"profile": profile}}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def hmac_drbg(entropy, nonce, lengths):
    """HMAC-DRBG with SHA-256 (NIST SP 800-90A Rev. 1, 10.1.2): instantiate with entropy || nonce, no
    personalization string; generate without additional input."""
    key, value = b"\x00" * 32, b"\x01" * 32

    def mac(k, data):
        return hmac.new(k, data, hashlib.sha256).digest()

    def update(data):
        nonlocal key, value
        key = mac(key, value + b"\x00" + data)
        value = mac(key, value)
        if data:
            key = mac(key, value + b"\x01" + data)
            value = mac(key, value)

    update(entropy + nonce)
    out = []
    for length in lengths:
        stream = b""
        while len(stream) < length:
            value = mac(key, value)
            stream += value
        out.append(stream[:length])
        update(b"")
    return out


def compiler():
    for name in ("c++", "g++", "clang++"):
        path = shutil.which(name)
        if path:
            return path
    return None


@unittest.skipUnless(compiler(), "no host C++ compiler")
class HostUnitTests(unittest.TestCase):
    """Compile the Arduino-free firmware units with the host compiler and compare with the models and the spec."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        (root / "harness.cpp").write_text(HARNESS, encoding="utf-8")
        cls.binary = root / "harness"
        subprocess.run([compiler(), "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{SRC}", str(root / "harness.cpp"),
                        *(str(SRC / name) for name in SOURCES), "-o", str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_harness(self, *args):
        return subprocess.run([str(self.binary), *args], capture_output=True, text=True, check=True).stdout.split()

    # --- sygnalizacja, identyfikacja FRAM, CRC, ramki -------------------------

    def annun(self, *steps):
        return [tuple(int(v) for v in s.split(",")) for s in self.run_harness("annun", *steps)]

    def test_led_flashes_one_percent_for_each_cause(self):
        # oprogramowanie.md: dioda miga krótkimi błyskami do odczytu, do usunięcia przyczyny alarmu i w ciszy.
        for flags, unread in (("", 1), ("C", 0), ("Q", 0), ("S", 0)):
            steps = [f"{ms}/{flags}/{unread}" for ms in (1000, 1049, 1050, 3000, 5999, 6000, 6050)]
            self.assertEqual([led for led, _ in self.annun(*steps)], [1, 1, 0, 0, 0, 1, 0], (flags, unread))
        self.assertEqual([led for led, _ in self.annun("1000//0", "6000//0", "12000//0")], [0, 0, 0])

    def test_flash_survives_slow_loop(self):
        # Obieg pętli dłuższy niż błysk: błysk trwa do następnego obiegu, żaden okres nie ginie.
        self.assertEqual([led for led, _ in self.annun("0/Q/0", "300/Q/0", "5200/Q/0", "5400/Q/0", "10500/Q/0")],
                         [1, 0, 1, 0, 1])

    def test_alarm_beeps_every_two_seconds_until_ok(self):
        steps = ["0//0", "100/SC/0", "1000/SC/0", "2100/SC/0", "3000/C/0", "4200/C/0", "4300/SC/0"]
        self.assertEqual([beep for _, beep in self.annun(*steps)], [0, 200, 0, 200, 0, 0, 200])

    def test_cells_reminder_every_fifteen_minutes(self):
        # oprogramowanie.md: wymien_ogniwa przypomina dźwiękiem co 15 min. Ekran alarmu daje sygnał co 2 s; po
        # potwierdzeniu OK pierwsze przypomnienie 15 min później, potem co 15 min, do wymiany ogniw.
        q = 15 * 60 * 1000
        steps = ["0//0", "100/SC/0", "1000/CR/0", f"{1000 + q - 1}/CR/0", f"{1000 + q}/CR/0", f"{1000 + q + 2000}/CR/0",
                 f"{1000 + 2 * q}/CR/0", f"{1000 + 2 * q + 10}/C/0", f"{1000 + 3 * q}/CR/0", f"{1000 + 4 * q}/CR/0"]
        self.assertEqual([beep for _, beep in self.annun(*steps)], [0, 200, 0, 0, 200, 0, 200, 0, 0, 200])
        # Nowy ekran alarmu zeruje okres: przypomnienie liczy się od kolejnego potwierdzenia.
        steps = ["0/SC/0", "10/CR/0", f"{q - 10}/SC/0", f"{q}/CR/0", f"{q + 10}/CR/0", f"{2 * q - 1}/CR/0", f"{2 * q}/CR/0"]
        self.assertEqual([beep for _, beep in self.annun(*steps)], [200, 0, 200, 0, 0, 0, 200])

    def cells(self, *steps):
        out = subprocess.run([str(self.binary), "cells", *steps], capture_output=True, text=True, check=True).stdout
        return [[int(v) for v in line.split()] for line in out.splitlines()]

    @staticmethod
    def pulldown_ma():
        """Prąd rezystorów do masy na liniach trzymanych stale wysoko (cells.h, PULLDOWN_UA), z projektu płytki v2."""
        design = (ROOT / "hardware/plytka-v2/tools/design.py").read_text(encoding="utf-8")
        total = 0.0
        for ref, net in (("R12", "RF_RESET"), ("R64", "RF_GPIO3"), ("R19", "LCD_DISP")):
            m = re.search(rf"res\('{ref}', '(\d+)k', '{net}', 'GND'", design)
            total += 3.3 / float(m.group(1))   # kΩ -> mA
        return total

    @classmethod
    def model_input_uw(cls, awake_ms, slept_ms, tx_ms, mean_mv):
        """cells.h niezależnie, w liczbach rzeczywistych: szyna 3,3 V, sprawność 80%, dioda 0,35 V."""
        total = awake_ms + slept_ms
        rail_ma = (awake_ms * 45 + slept_ms * 3) / total + 6.2 + 1.0 + cls.pulldown_ma() + tx_ms / total * (60 - 6.2)
        return rail_ma * 3.3 / 0.80 * mean_mv / (mean_mv - 350) * 1000

    def test_cells_model_counts_pulldowns(self):
        # Przegląd 2026-11-29: R12 1 kΩ (NRESET radia), R64 10 kΩ (RXEN) i R19 10 kΩ (DISP ekranu) do masy na
        # liniach stale wysokich biorą razem około 4 mA z szyny 3,3 V; model energii je liczy.
        self.assertAlmostEqual(self.pulldown_ma(), 3.96, places=2)
        out = self.cells("B-", "0/0/0/6000/6000/1", "0/60000/0/6000/6000/1")
        without = (3 + 6.2 + 1.0) * 3.3 / 0.80 * 6000 / (6000 - 350) * 1000
        self.assertGreater(out[1][2], without * 1.35)   # w uśpieniu 4 mA to około 40% poboru

    def test_cells_hours_from_energy_balance(self):
        # Bilans energii (przyjęty 2026-11-18): godziny = (14,4 Wh − zużyte) / średni pobór, pobór ze stałych prądów
        # według czasu pracy, uśpienia i nadawania. Pierwszy pomiar bez czasu nie daje szacunku.
        out = self.cells("B-", "0/0/0/6000/6000/1", "60000/0/0/6000/6000/1")
        self.assertEqual(out[0][3], 0)
        uw = self.model_input_uw(60000, 0, 0, 6000)
        self.assertAlmostEqual(out[1][2], uw, delta=uw * 0.01)
        self.assertAlmostEqual(out[1][1], uw * 60 / 3600, delta=2)
        self.assertEqual(out[1][3], int((14400000 - out[1][1]) / out[1][2]))
        self.assertTrue(55 <= out[1][3] <= 65)   # MCU stale bez uśpienia: około 59 h
        # Czuwanie (MCU śpi 95% czasu) z nadawaniem 1%: kilka razy dłużej.
        out = self.cells("B-", "0/0/0/6000/6000/1", "3000/57000/600/6000/6000/1")
        uw = self.model_input_uw(3000, 57000, 600, 6000)
        self.assertAlmostEqual(out[1][2], uw, delta=uw * 0.01)
        self.assertGreater(out[1][3], 150)
        # Średnia wykładnicza z wagą 1/30: nagła praca bez uśpienia zmienia średnią o 1/30 różnicy.
        out = self.cells("B-", "0/0/0/6000/6000/1", "3000/57000/0/6000/6000/1", "60000/0/0/6000/6000/1")
        low, high = self.model_input_uw(3000, 57000, 0, 6000), self.model_input_uw(60000, 0, 0, 6000)
        self.assertAlmostEqual(out[2][2], low + (high - low) / 30, delta=high * 0.01)

    def test_cells_hours_limits_and_mains(self):
        # Przy 12 V ogniwa nie oddają energii: bez zużycia i bez szacunku. Przy wymien_ogniwa najwyżej 1 h, po
        # zużyciu całej energii modelu najmniej 1 h.
        out = self.cells("B-", "0/0/0/6200/6200/0", "60000/0/0/6200/6200/0")
        self.assertEqual([x[1:4] for x in out], [[0, 0, 0], [0, 0, 0]])
        out = self.cells("B14399000/5000/1", "0/0/0/5000/5000/1", "60000/0/0/5000/5000/1", "60000/0/0/5000/5000/1")
        self.assertEqual([x[3:5] for x in out[1:]], [[1, 1], [1, 1]])
        out = self.cells("B1000000/6000/1", "0/0/0/6000/6000/1", "60000/0/0/6000/6000/1")
        self.assertGreater(out[1][3], 1)
        self.assertEqual(out[1][4], 1)

    def test_cells_new_set_by_voltage_step(self):
        # Przyjęte 2026-11-18: nowy komplet, gdy pierwszy pomiar po starcie albo po przerwie bez ogniw (< 1 V) jest
        # o ≥0,4 V wyższy od zapisanego. Mniejszy skok albo skok w trakcie pracy nie zerują licznika.
        self.assertEqual(self.cells("B9000000/5800/1", "0/0/0/6200/6200/1")[0][1:], [0, 0, 0, 0, 1])
        self.assertEqual(self.cells("B9000000/5800/1", "0/0/0/6199/6199/1")[0][1], 9000000)
        self.assertEqual(self.cells("B9000000/5800/1", "0/0/0/5800/5800/1", "60000/0/0/6300/6300/1")[1][5], 0)
        # Zapisane przy 12 V (bez obciążenia), teraz z ogniw: pod obciążeniem ten sam komplet ma niższe napięcie,
        # więc porównanie wprost.
        self.assertEqual(self.cells("B9000000/5800/0", "0/0/0/6200/6200/1")[0][5], 1)
        self.assertEqual(self.cells("B9000000/5800/0", "0/0/0/6199/6199/1")[0][1], 9000000)
        # Wymiana przy 12 V: pomiar bez ogniw, potem nowy komplet bez obciążenia.
        out = self.cells("B9000000/6000/0", "0/0/0/6000/6000/0", "60000/0/0/0/3000/0", "60000/0/0/7100/5000/0")
        self.assertEqual([x[1] for x in out], [9000000, 9000000, 0])
        self.assertEqual(out[2][5], 1)
        # Zapis do FRAM: przy każdym pomiarze z ogniw, przy zmianie napięcia o ≥50 mV albo źródła; bez tego nie.
        out = self.cells("B9000000/6000/0", "0/0/0/6000/6000/0", "60000/0/0/6030/6000/0", "60000/0/0/6060/6000/0",
                         "60000/0/0/6060/6000/1")
        self.assertEqual([x[0] for x in out], [0, 0, 1, 1])

    def test_cells_new_set_after_shutdown_on_cells_started_on_mains(self):
        # Stacja wyłączyła się przy 4,0 V na ogniwach, nowy komplet włożony przy 12 V: 7,1 V bez obciążenia niczego
        # nie dowodzi, bo ten sam komplet bez obciążenia też ma wyższe napięcie. Zapisane 4,0 V zostaje (bez zapisu
        # do FRAM, więc restart przy 12 V daje to samo), a rozstrzyga pierwszy pomiar z ogniw.
        out = self.cells("B14000000/4000/1", "0/0/0/7100/7100/0", "60000/0/0/7100/7100/0", "60000/0/0/6300/6300/1",
                         "60000/0/0/6300/6300/1")
        self.assertEqual([x[0] for x in out], [0, 0, 1, 1])
        self.assertEqual([x[1] for x in out[:2]], [14000000, 14000000])
        self.assertEqual([x[5] for x in out], [0, 0, 1, 1])
        uw = self.model_input_uw(60000, 0, 0, 6300)
        self.assertAlmostEqual(out[2][1], uw * 60 / 3600, delta=2)   # licznik od zera, z energią tego pomiaru
        self.assertGreater(out[3][3], 50)
        # Wymiana w trakcie oczekiwania (przerwa bez ogniw przy 12 V) też rozstrzyga się pod obciążeniem.
        out = self.cells("B14000000/4000/1", "0/0/0/4800/4800/0", "60000/0/0/0/3000/0", "60000/0/0/7100/5000/0",
                         "60000/0/0/6300/6300/1")
        self.assertEqual([x[5] for x in out], [0, 0, 0, 1])

    def test_cells_same_set_back_after_shutdown_on_cells(self):
        # Ten sam komplet po wyłączeniu przy 4,0 V, start przy 12 V: bez obciążenia niżej niż 4,4 V kończy oczekiwanie
        # bez zerowania (nowy komplet pod obciążeniem byłby jeszcze niżej), a dalej napięcie śledzi się jak zwykle.
        out = self.cells("B14000000/4000/1", "0/0/0/4300/4300/0", "60000/0/0/4300/4300/0", "60000/0/0/4600/4600/1")
        self.assertEqual([x[0] for x in out], [1, 0, 1])
        self.assertEqual([x[5] for x in out], [0, 0, 0])
        # Bez obciążenia 4,6 V: oczekiwanie; pomiar przy 12 V niżej niż 4,4 V je kończy, a pierwszy pomiar z ogniw
        # pod obciążeniem bez skoku nie zeruje licznika.
        out = self.cells("B14000000/4000/1", "0/0/0/4600/4600/0", "60000/0/0/4350/4350/0", "60000/0/0/4500/4500/1")
        self.assertEqual([x[0] for x in out], [0, 1, 1])
        self.assertEqual([x[5] for x in out], [0, 0, 0])
        out = self.cells("B14000000/4000/1", "0/0/0/4600/4600/0", "60000/0/0/4600/4600/0", "60000/0/0/4200/4200/1")
        self.assertEqual([x[0] for x in out], [0, 0, 1])
        self.assertEqual([x[5] for x in out], [0, 0, 0])
        self.assertGreater(out[2][1], 14000000)

    def test_cells_counter_ring_in_store_gap(self):
        # Pierścień 8 rekordów pod 0xFA00 (przyjęte 2026-11-18): najnowszy po „restarcie”, nic poza pierścieniem
        # w luce, ZNISZCZ DANE go kasuje.
        out = self.run_harness("cellsfram")
        self.assertEqual(out, ["cellsfram", "1", "1", "1", "1", "20000", "5980", "0", "1", "1"])

    def converter(self, *steps):
        out = subprocess.run([str(self.binary), "converter", *steps], capture_output=True, text=True, check=True).stdout
        return [tuple(int(v) for v in line.split()) for line in out.splitlines()]

    def test_converter_pwm_while_transmitting_or_sounding(self):
        # converter.h: PWM przetwornicy 3,3 V, gdy nadawanie albo brzęczyk go potrzebuje; żadne źródło nie
        # wyłącza PWM drugiemu. Potrzeba brzęczyka trwa do końca dźwięku plus 20 ms zapasu.
        out = self.converter("0/", "100/S200", "150/T", "250/t", "319/", "320/", "400/T", "450/S100", "500/t",
                             "569/", "570/")
        self.assertEqual([x[0] for x in out], [0, 1, 1, 1, 1, 0, 1, 1, 1, 1, 0])
        self.assertEqual(out[1], (1, 1, 0, 220))
        self.assertEqual(out[5], (0, 0, 1, -1))     # koniec dźwięku po nadawaniu: Burst Mode
        self.assertEqual(out[8], (1, 1, 0, 70))     # koniec nadawania w czasie dźwięku: PWM zostaje

    def test_converter_sound_queue_and_notone(self):
        # tone() na ESP32: kolejny dźwięk i noTone() czekają na koniec bieżącego, więc termin się wydłuża,
        # a S0 go nie skraca; noTone bez dźwięku nic nie włącza.
        out = self.converter("0/S0", "0/S100", "50/S100", "100/S0", "219/", "220/")
        self.assertEqual(out[0], (0, 0, 0, -1))
        self.assertEqual([x[3] for x in out[1:5]], [120, 170, 120, 1])
        self.assertEqual(out[5], (0, 0, 1, -1))
        # Nowy dźwięk w czasie zapasu zaczyna się od razu.
        self.assertEqual(self.converter("0/S100", "110/S50")[1], (1, 1, 0, 70))

    def test_converter_forced_modes(self):
        # CONVERTER pwm i burst wymuszają poziom mimo źródeł; auto wraca do reguły.
        out = self.converter("0/Mburst", "0/T", "10/S100", "20/Mpwm", "30/t", "200/", "210/Mauto", "220/T")
        self.assertEqual([x[0] for x in out], [0, 0, 0, 1, 1, 1, 0, 1])

    def shutdown(self, *steps):
        out = subprocess.run([str(self.binary), "shutdown", *steps], capture_output=True, text=True, check=True).stdout
        return [line.split() for line in out.splitlines()]

    def test_shutdown_after_two_second_hold(self):
        # shutdown.h: INT niski 2 s (program odmierza), zapis, mozna_wyjac 2 s, KILL; krótsze naciśnięcie nic nie robi.
        out = self.shutdown("0/", "100/I", "1500/", "2000/I", "3999/I", "4000/I", "4001/IS", "5000/", "6000/", "6001/",
                            "7000/")
        self.assertEqual([x[0] for x in out], ["run", "run", "run", "run", "run", "saving", "removable", "removable",
                                               "removable", "killed", "killed"])
        self.assertEqual(out[1][6], "2000")             # czeka na koniec przytrzymania
        self.assertEqual(out[5][1:4], ["button", "0", "1"])
        self.assertEqual(out[9][2:4], ["1", "1"])       # KILL 2 s po zapisie
        self.assertEqual(out[10][2:4], ["1", "0"])

    def test_shutdown_ignores_hold_from_power_on_and_runs_on_empty_cells(self):
        # Przycisk trzymany przy włączaniu nie wyłącza: INT liczy się po pierwszym puszczeniu. Wyczerpane ogniwa
        # (power::Monitor::shutdown) wyłączają bez przycisku.
        out = self.shutdown("0/I", "5000/I", "5100/", "5200/I", "7200/I")
        self.assertEqual([x[0] for x in out], ["run", "run", "run", "run", "saving"])
        out = self.shutdown("0/E", "0/S", "2000/")
        self.assertEqual([x[:3] for x in out], [["saving", "cells", "0"], ["removable", "cells", "0"], ["killed", "cells", "1"]])

    def test_shutdown_failed_kill_stays_off_and_retries(self):
        # Decyzja 2026-11-18: KILL bez skutku po 5 s: bez restartu, jeden wpis w dzienniku, KILL ponawiany co 5 s
        # (puszczony na 100 ms). Przycisk ani ogniwa nic już nie zmieniają.
        out = self.shutdown("0/E", "0/S", "2000/", "6999/", "7000/", "8000/I", "12000/", "12099/", "12100/", "17100/",
                            "17200/")
        self.assertEqual([x[0] for x in out[4:]], ["failed"] * 7)
        self.assertEqual(out[3][0], "killed")
        self.assertEqual([x[4] for x in out[4:]], ["1", "0", "0", "0", "0", "0", "0"])
        self.assertEqual([x[2] for x in out[4:]], ["1", "1", "0", "0", "1", "0", "1"])
        self.assertEqual([x[5] for x in out[4:]], ["0", "0", "0", "0", "1", "1", "2"])
        self.assertEqual(out[4][6], "5000")

    def power(self, *steps):
        out = subprocess.run([str(self.binary), "power", *steps], capture_output=True, text=True, check=True).stdout
        return [line.split() for line in out.splitlines()]

    def power_reads(self, pins):
        """Pomiary co minutę bez nadawania: (mV pinu ogniw, mV pinu 12 V) na pomiar; wynik z kroku READ."""
        steps, t = [], 0
        for cells, mains in pins:
            steps += [f"{t}/-1", f"{t + 20}/-1/{cells}/{mains}"]
            t += 20 + 60000
        out = self.power(*steps)
        self.assertEqual([x[0] for x in out], ["enable", "read"] * len(pins))
        return [x[3:] for x in out[1::2]]

    def test_power_measurement_timing(self):
        # power.h: pierwszy pomiar od razu, odczyt 20 ms po DIV_EN, potem co 60 s; nie przez 2 s po nadawaniu,
        # a nadawanie w trakcie przerywa pomiar (DIV_EN wyłączony, pomiar po przerwie).
        out = self.power("0/-1", "10/-1", "20/-1/1000/800", "60019/-1", "60020/500", "61519/1999", "61520/2000", "61530/0",
                         "61540/10", "63540/2000", "63559/2019", "63560/2020/900/800")
        self.assertEqual([x[:2] for x in out], [["enable", "20"], ["none", "10"], ["read", "60000"], ["none", "1"],
                                                ["none", "1500"], ["none", "1"], ["enable", "20"], ["disable", "2000"],
                                                ["none", "1990"], ["enable", "20"], ["none", "1"], ["read", "60000"]])
        # V_AA = pin × 4,9, V12 = pin × 16; średnia z dwóch pomiarów; jedno przerwanie.
        self.assertEqual(out[2][3:], ["4900", "4900", "12800", "12v", "0", "0", "0", "none"])
        self.assertEqual(out[11][3:], ["4655", "4410", "12800", "12v", "0", "0", "1", "none"])

    def test_power_cells_alarm_mean_and_hysteresis(self):
        # Progi na średniej kroczącej z 5 pomiarów: wymien_ogniwa poniżej 4,4 V, zejście od 4,6 V (przyjęte
        # 2026-11-18); przy 12 V bez wyłączenia nawet bez ogniw.
        reads = self.power_reads([(1000, 800)] + [(880, 800)] * 5 + [(940, 800)] * 5 + [(0, 800)])
        self.assertEqual([r[0] for r in reads], ["4900", "4606", "4508", "4459", "4429", "4312",
                                                 "4370", "4429", "4488", "4547", "4606", "3684"])
        self.assertEqual([r[4] for r in reads], ["0", "0", "0", "0", "0", "1", "1", "1", "1", "1", "0", "1"])
        self.assertEqual({r[3] for r in reads}, {"12v"})
        self.assertEqual({r[5] for r in reads}, {"0"})
        # 12 V bez ogniw: średnia około 0 V, alarm wymien_ogniwa, bez wyłączenia.
        self.assertEqual(self.power_reads([(0, 800)])[0], ["0", "0", "12800", "12v", "1", "0", "0", "wymien_ogniwa"])

    def test_power_12v_alarms(self):
        # elektronika.md, „Stany zasilania 12 V”: przy pracy z ogniw odlaczone_12v, gdy źródło jest podłączone (pomiar od
        # 8,0 V, przyjęte 2026-11-18), ale za niskie; za_wysokie_12v powyżej 17 V. Bez przewodu (0 V) i przy 12 V bez
        # alarmu; wymien_ogniwa ma pierwszeństwo w jednym polu.
        mains = [800, 600, 499, 500, 700, 775, 1063, 1062, 0]
        reads = self.power_reads([(1000, m) for m in mains])
        self.assertEqual([(r[3], r[7]) for r in reads],
                         [("12v", "none"), ("aa", "odlaczone_12v"), ("aa", "none"), ("aa", "odlaczone_12v"), ("aa", "odlaczone_12v"),
                          ("12v", "none"), ("aa", "za_wysokie_12v"), ("12v", "none"), ("aa", "none")])
        self.assertEqual(self.power_reads([(850, 600)])[0][7], "wymien_ogniwa")

    def test_power_source_like_the_12v_switch(self):
        # Źródło jak łącznik 12 V: ogniwa poniżej 10,5 V i powyżej 17 V, 12 V od 12,4 V, w paśmie stan poprzedni;
        # pierwszy pomiar w paśmie zostaje przy 12 V. Wyłączenie przy średniej poniżej 4,0 V tylko z ogniw.
        mains = [700, 800, 700, 650, 600, 700, 774, 775, 1062, 1063, 800]
        reads = self.power_reads([(1000, m) for m in mains])
        self.assertEqual([r[2] for r in reads], [str(m * 16) for m in mains])
        self.assertEqual([r[3] for r in reads], ["12v", "12v", "12v", "aa", "aa", "aa", "aa", "12v", "12v", "aa", "12v"])
        # 10 400 mV: ogniwa; 12 384 mV w paśmie; 16 992 mV jeszcze 12 V, 17 008 mV odcięte.
        self.assertEqual(reads[3][3], "aa")
        # Start z wyczerpanymi ogniwami bez 12 V: decyzja z pierwszego pomiaru.
        self.assertEqual(self.power_reads([(800, 0)])[0], ["3920", "3920", "0", "aa", "1", "1", "0", "wymien_ogniwa"])
        self.assertEqual(self.power_reads([(800, 800)])[0][3:6], ["12v", "1", "0"])

    def test_power_no_shutdown_without_cells(self):
        # power.h: bez ogniw (ostatni pomiar poniżej cells::ABSENT_MV) program nie wyłącza stacji, nawet gdy pomiar
        # 12 V wypada poza pasmem łącznika: tuż pod 10,5 V (łącznik odcina dopiero przy 10,58–11,24 V, ADC zaniża
        # o 1–2%) albo powyżej 17 V (próg OVP 16,32–17,30 V). Bez ogniw stację zasila tylko 12 V (przegląd 2026-11-29).
        for mains in (650, 1063):
            reads = self.power_reads([(0, mains)] * 3)
            self.assertEqual([(r[3], r[5]) for r in reads], [("aa", "0")] * 3, mains)
        # Słabe ogniwa przy tym samym pomiarze 12 V: wyłączenie jak dotąd; po wyjęciu ogniw już nie.
        reads = self.power_reads([(800, 650), (0, 650)])
        self.assertEqual([(r[1], r[3], r[5]) for r in reads], [("3920", "aa", "1"), ("0", "aa", "0")])
        # Próg obecności: 1,0 V na komplecie (pin 205 mV × 4,9 = 1004 mV) to już ogniwa, 200 mV (980 mV) jeszcze nie.
        self.assertEqual(self.power_reads([(205, 650)])[0][5], "1")
        self.assertEqual(self.power_reads([(200, 650)])[0][5], "0")

    def test_new_message_beep_respects_mute_only(self):
        # Wyciszenie dotyczy tylko zwykłego sygnału nowej wiadomości; po starcie bez sygnału za stare.
        self.assertEqual([b for _, b in self.annun("0//3", "100//4", "200//4", "300//3", "400//4")], [0, 100, 0, 0, 100])
        self.assertEqual([b for _, b in self.annun("0/M/0", "100/M/1", "200/QM/2")], [0, 0, 0])
        self.assertEqual([b for _, b in self.annun("0//0", "100/Q/1")], [0, 100])
        self.assertEqual([b for _, b in self.annun("0//0", "100/SMC/1")], [0, 200])

    def test_fram_identification(self):
        # RDID: MB85RS4MT 4 bajty (Adafruit_FRAM_SPI), CY15B104Q 9 bajtów (karta Infineon 001-94895, „Device ID”).
        cases = {"047F4903": "MB85RS4MT", "047F490B": "MB85RS4MT", "7F7F7F7F7F7FC22608": "CY15B104Q",
                 "7F7F7F7F7F7FC22610": "CY15B104Q",   # inna wersja układu
                 # CY15B104QN (karta 002-20526, tabela 19): -50SXI, -20LPXI, -20LPXC; 1,8 V CY15V104QN odrzucony
                 "7F7F7F7F7F7FC22C00": "CY15B104QN", "7F7F7F7F7F7FC22C01": "CY15B104QN",
                 "7F7F7F7F7F7FC22CA1": "CY15B104QN", "7F7F7F7F7F7FC22C04": "unknown", "7F7F7F7F7F7FC22CA5": "unknown",
                 "7F7F7F7F7F7FC22508": "unknown",     # FM25V20A, 2 Mbit
                 "047F4803": "unknown",               # MB85RS2MT, 2 Mbit
                 "7F7F7F7F7FC22608": "unknown", "FFFFFFFFFFFFFFFFFF": "unknown", "000000000000000000": "unknown"}
        for hexid, part in cases.items():
            self.assertEqual(self.run_harness("framid", hexid), [part], hexid)

    def test_fram_image_in_psram(self):
        # fram_ram.h (zestaw XIAO): treść PSRAM po włączeniu zasilania kasowana do zer (nowa stacja), obraz z
        # znacznikiem zostaje po restarcie programowym, każdy zapis idzie do sync (zapis pamięci podręcznej).
        size = 512 * 1024
        lines = subprocess.run([str(self.binary), "ramfram"], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(lines[0], "none unknown 0 0")
        self.assertEqual(lines[1], f"poweron emulated-psram 0 1 {size + 16}")
        self.assertEqual(lines[2], "new 1 1 1 new")
        self.assertEqual(lines[3], "restart 1 560 2 ok")   # licznik 500 + przeskok 60 s jak w FRAM, drugi start
        self.assertEqual(lines[4], "bounds 1 0 0 0")
        self.assertEqual(lines[5], "moved 0 1")

    def test_request_command_arguments(self):
        # REQ <n> [<bajty tekstu>] (main.cpp): n 1..100, tekst dokładnie tej długości albo sama etykieta.
        self.assertEqual(self.run_harness("reqargs", "50"), ["ok", "50", "-1", "6", "[REQ", "50]"])
        self.assertEqual(self.run_harness("reqargs", "1", "12"), ["ok", "1", "12", "12", "[REQ", "1.......]"])
        self.assertEqual(self.run_harness("reqargs", "7", "3"), ["ok", "7", "3", "3", "[REQ]"])
        self.assertEqual(self.run_harness("reqargs", "2", "96")[3], "96")
        self.assertEqual(self.run_harness("reqargs", "2", "0")[:4], ["ok", "2", "0", "0"])
        for bad in ((), ("0",), ("101",), ("1", "97"), ("1", "-1"), ("x",), ("1", "2", "3")):
            self.assertEqual(self.run_harness("reqargs", *bad), ["err"], bad)

    def test_crc_matches_spec_vector_and_model(self):
        self.assertEqual(self.run_harness("crc", "123456789"), ["29B1"])
        for text in ("", "A", "WICI 0.5"):
            self.assertEqual(int(self.run_harness("crc", text)[0] if text else "FFFF", 16), crc16(text.encode()))
        # CRC-32 znacznika zatwierdzenia rekordów FRAM: wektor z crc32.h i zlib.
        self.assertEqual(self.run_harness("crc32", "123456789"), ["CBF43926"])
        self.assertEqual(int(self.run_harness("crc32", "WICI rekord")[0], 16), zlib.crc32(b"WICI rekord"))

    def test_frame_round_trip_and_corruption(self):
        for length, seq in ((4, 0), (18, 1), (103, 65535), (50, 1234)):
            frame_hex, ok, back, corrupt = self.run_harness("frame", str(length), str(seq))
            frame = bytes.fromhex(frame_hex)
            self.assertEqual(len(frame), length)
            self.assertEqual(int.from_bytes(frame[:2], "big"), seq)
            self.assertEqual(int.from_bytes(frame[-2:], "big"), crc16(frame[:-2]))
            self.assertEqual((ok, int(back), corrupt), ("ok", seq, "rejected"), (length, seq))

    def test_zeros_and_ones_fill(self):
        # radio.md: ramki wzorcowe z samych zer i samych jedynek (długie ciągi jednakowych bitów).
        for fill, byte in ((1, 0x00), (2, 0xFF)):
            frame_hex, ok, back, _ = self.run_harness("frame", "103", "5", str(fill))
            frame = bytes.fromhex(frame_hex)
            self.assertEqual(set(frame[2:-2]), {byte})
            self.assertEqual((ok, int(back)), ("ok", 5))

    def test_filler_depends_on_sequence_and_is_not_constant(self):
        a = bytes.fromhex(self.run_harness("frame", "40", "7")[0])
        b = bytes.fromhex(self.run_harness("frame", "40", "8")[0])
        self.assertNotEqual(a[2:-2], b[2:-2])
        self.assertGreater(len(set(a[2:-2])), 10)

    def test_rejects_bad_lengths(self):
        # 4..255 B: P1 stations limit TXPKT to 103 B through the driver, LoRa (SX1262) to 255 B.
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_harness("frame", "3", "1")
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_harness("frame", "256", "1")
        self.run_harness("frame", "255", "1")

    def test_p1_frames_match_model_for_every_length(self):
        lines = subprocess.run([str(self.binary), "buildall"], capture_output=True, text=True, check=True).stdout.splitlines()
        built = {}
        for line in lines:
            length, index, frame_hex = line.split()
            built[(int(length), int(index))] = bytes.fromhex(frame_hex)
        expected = {}
        for length in range(1, 601):
            data = bytes(i % 256 for i in range(length))
            for index, frame in enumerate(fragment(data, b"12345678")):
                expected[(length, index)] = frame[len(PREFIX):]
        self.assertEqual(built, expected)

    def assemble(self, script):
        return subprocess.run([str(self.binary), "assemble"], input="\n".join(script) + "\n", capture_output=True,
                              text=True, check=True).stdout.splitlines()

    @staticmethod
    def air(frame):
        return frame[len(PREFIX):].hex()

    def test_p1_assembly_matches_spec_rules(self):
        data = bytes(range(256)) * 2 + b"tail" * 22  # 600 B
        frames = fragment(data, b"ABCDEFGH")
        # Odwrócona kolejność, potem duplikat pierwszej ramki po złożeniu: spóźniony duplikat.
        script = [f"P {i} {self.air(f)}" for i, f in enumerate(reversed(frames))] + [f"P 10 {self.air(frames[0])}", "S"]
        out = self.assemble(script)
        self.assertEqual(out[:6], ["stored"] * 6)
        self.assertEqual(out[6], f"complete 600 {data.hex().upper()}")
        self.assertEqual(out[7:], ["late", "stats 7 1 0 0 1 0 0"])
        # Poprawny duplikat w trakcie składania, potem sprzeczny duplikat usuwa próbę.
        altered = bytearray(frames[0][len(PREFIX):-2])
        altered[-1] ^= 1
        altered_hex = (bytes(altered) + crc16(bytes(altered)).to_bytes(2, "big")).hex()
        out = self.assemble([f"P 0 {self.air(frames[0])}", f"P 1 {self.air(frames[0])}", f"P 2 {altered_hex}", "A",
                             f"P 3 {self.air(frames[0])}", "A", "S"])
        self.assertEqual(out, ["stored", "duplicate", "conflict", "active 0", "stored", "active 1", "stats 2 0 1 1 0 0 0"])
        # Ten sam identyfikator z inną długością datagramu usuwa próbę.
        other = fragment(b"x" * 100, b"ABCDEFGH")
        out = self.assemble([f"P 0 {self.air(frames[1])}", f"P 1 {self.air(other[0])}", "A", "S"])
        self.assertEqual(out, ["stored", "conflict", "active 0", "stats 1 0 0 1 0 0 0"])
        # Uszkodzone CRC i stare znaczenie LEN są odrzucane przy rozbiorze.
        corrupt = bytearray(frames[0][len(PREFIX):])
        corrupt[20] ^= 1
        old_len = bytearray(frames[0][len(PREFIX):-2])
        old_len[0] -= 2
        old_len_hex = (bytes(old_len) + crc16(bytes(old_len)).to_bytes(2, "big")).hex()
        out = self.assemble([f"P 0 {bytes(corrupt).hex()}", f"P 0 {old_len_hex}"])
        self.assertEqual(out, ["parse crc", "parse length"])

    def test_p1_assembly_overflow_and_expiry(self):
        starts = []
        for n in range(9):
            frames = fragment(bytes([n]) * 100, bytes([n]) * 8)  # dwa fragmenty, nadany tylko pierwszy
            starts.append((frames[0], frames[1]))
        script = [f"P {n * 10} {self.air(first)}" for n, (first, _) in enumerate(starts)] + ["A", "S",
                  f"P 100 {self.air(starts[0][1])}", "A", f"P 101 {self.air(starts[8][1])}", "S"]
        out = self.assemble(script)
        # Dziewiąta próba wypiera najstarszą z ośmiu równych; jej drugi fragment zaczyna nową próbę,
        # a dziewiąty datagram kończy się poprawnie.
        self.assertEqual(out[:9], ["stored"] * 9)
        self.assertEqual(out[9:12], ["active 8", "stats 9 0 0 0 0 1 0", "stored"])
        self.assertEqual(out[12], "active 8")
        self.assertTrue(out[13].startswith("complete 100 "))
        self.assertEqual(out[14], "stats 11 1 0 0 0 2 0")
        frames = fragment(b"z" * 200, b"EXPIRE01")
        out = self.assemble([f"P 0 {self.air(frames[0])}", "X 119999", "A", "X 120000", "A", "S"])
        self.assertEqual(out, ["stored", "expired", "active 1", "expired", "active 0", "stats 1 0 0 0 0 0 1"])

    # --- dziennik FRAM --------------------------------------------------------

    def test_journal_clock_reservation_format_and_erase(self):
        lines = subprocess.run([str(self.binary), "journal"], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(lines, [
            "fresh 1 1 0 0 0 0",                 # pusta pamięć: BLANK
            "write 1 1",
            "reread 2 5000 20 2",
            "uncommitted 2 5000 2",              # rekord bez znacznika zatwierdzenia pominięty
            "corrupt 1 16228 1",                 # rekord z błędnym CRC pominięty
            "ring 41 139 32",                    # 32 gniazda, najnowszy numer 41
            "start 1 60 60 1",                   # start: licznik +60 s, S +60 s, liczba startów 1
            "clock 1 0 500 60 1",                # zapis co 60 s; licznik się nie cofa
            "restart 1 560 120 2",               # po restarcie czas nie cofa się wobec czasu sprzed restartu
            "settings 1 3 5 reserve 1 1 0",      # rezerwacja tylko rosnąca
            "format 1 1 2 1 4294968320 3 5",     # READY, wersja 2, znacznik tożsamości
            "destroying 1 2 0",
            "events 600 1 e600 1 e89 0",
            "long 53",
            "erase 1 0 0 0 139 4294968320 2 2",  # dług, rezerwacja i format zostają
            "format_corrupt 3",                  # zatwierdzone z błędnym CRC bez poprawnych: CORRUPT
        ])

    def test_migration_clock_adoption_preserves_service_time(self):
        self.assertEqual(subprocess.run([str(self.binary), "journal_adopt"], capture_output=True,
                                        text=True, check=True).stdout.splitlines(),
                         ["adopt 1 900 460 440", "restart 960 520 440"])

    def test_journal_preparation_entries(self):
        lines = subprocess.run([str(self.binary), "journal_prep"], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(lines, [
            "fresh 0 0 0",                 # bez wejścia nie ma czego oznaczyć
            "first 1 1 1 100 1 BEEF",      # wejście 1 przy 100 s, nowa konfiguracja
            "second 1 2 200 0",            # wejście 2: zmiany od zera
            "kept 27 324 1 0018 0",        # po zawinięciu, 1000 zdarzeniach i ZNISZCZ DANE licznik zostaje
            "newest_corrupt 1 27 1 28 1 0",  # najnowszy rekord (zmiana w wejściu 27) uszkodzony: zostaje rekord
                                             # wejścia 27, licznik niepewny, wejście 28 ze znacznikiem
            "corrupt 1 1 2 1 0",           # uszkodzony pierścień: od 1 ze znacznikiem, który przechodzi dalej
            "layout 3840 4080",            # 0xF00..0xFF0, przed dziennikiem zdarzeń 0x1000
        ])

    # --- SHA-256, HMAC, DRBG --------------------------------------------------

    def test_sha256_hmac_and_destination_hash_match_python(self):
        for length in (0, 1, 55, 56, 63, 64, 65, 200, 1000):
            data = bytes((i * 7 + 3) % 256 for i in range(length))
            digest, parts = self.run_harness("sha", "digest", data.hex())
            self.assertEqual((digest, parts), (hashlib.sha256(data).hexdigest(), "1"), length)
        for key in (b"", b"k", bytes(range(32)), bytes(range(64)), bytes(range(100))):
            for data in (b"", b"WICI", bytes(range(130))):
                self.assertEqual(self.run_harness("sha", "hmac", key.hex(), data.hex()),
                                 [hmac.new(key, data, hashlib.sha256).hexdigest()], (len(key), len(data)))
        for key in (MAIN_KEY, BACKUP_KEY):
            for name in ("lxmf.delivery", "wici.sa1"):
                self.assertEqual(self.run_harness("sha", "dest", key.hex(), name), [destination(key, name).hex()])

    def test_drbg_matches_python_hmac_drbg(self):
        for entropy, nonce, lengths in ((bytes(range(48)), b"chip-0001", (32, 16, 100, 1)),
                                        (bytes(range(100, 132)), b"", (8, 65)),
                                        (b"\xff" * 48, bytes(8), (64, 64, 64))):
            out = subprocess.run([str(self.binary), "drbg", entropy.hex(), nonce.hex() or "", *map(str, lengths)],
                                 capture_output=True, text=True, check=True).stdout.splitlines()
            self.assertEqual(out[0], "ready 1 0")   # bez ziarna generator nie daje bajtów
            self.assertEqual(out[1:], ["1 " + x.hex() for x in hmac_drbg(entropy, nonce, lengths)])
        # Ziarno krótsze niż 32 B nie uruchamia generatora.
        out = subprocess.run([str(self.binary), "drbg", "00" * 31, "", "4"], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(out, ["ready 0 0", "0 00000000"])

    def test_entropy_health(self):
        # Źródło zablokowane (stała, krótki wzór, długa seria) odpada; losowe odczyty przechodzą.
        def healthy(entropy: bytes) -> str:
            return self.run_harness("health", entropy.hex())[0]
        blocked = [bytes(48), b"\xff" * 48, b"\x00\xff" * 24, bytes(range(42)) + b"\x07" * 6,
                   b"\x5a" * 6 + bytes(range(1, 43)), bytes([1, 2, 3]) * 16, bytes(range(40))]
        self.assertEqual([healthy(e) for e in blocked], ["0"] * len(blocked))
        rng = random.Random(2026)
        self.assertEqual({healthy(bytes(rng.randrange(256) for _ in range(48))) for _ in range(200)}, {"1"})
        self.assertEqual(healthy(bytes(range(48))), "1")   # licznik przechodzi: granica testu (drbg.h)

    # --- dokument configure ---------------------------------------------------

    def parse(self, doc, profile="p1"):
        text = doc if isinstance(doc, str) else json.dumps(doc, ensure_ascii=False)
        return subprocess.run([str(self.binary), "cfgparse", profile], input=text, capture_output=True, text=True,
                              check=True).stdout.splitlines()

    def test_config_document_parse_and_rejections(self):
        phrases = [["osoba na wózku", "людина на візку", "wheelchair user"], ["brak wody", "", ""]]
        doc = station_doc(addresses=["Szkoła A", "ś" * 32], phrases=phrases, stations=7)
        out = self.parse(doc)
        worst = max(check_button_configuration(a, tuple(p[0] for p in phrases)) for a in doc["addresses"])
        # Odczyt kawałkami: pole albo element listy najwyżej 640 B w RAM (karta odbiorcy ≈ 400 B).
        self.assertEqual(out[0].rsplit(" ", 1)[0], f"parse ok worst={worst}")
        self.assertLessEqual(int(out[0].rsplit("=", 1)[1]), 640)
        self.assertEqual(out[1:], [
            "conf role=0 stations=7 profile=p1", "conf address Szkoła A", "conf address " + "ś" * 32,
            "conf phrase osoba na wózku|людина на візку|wheelchair user", "conf phrase brak wody||", "conf ifac " + "11" * 16,
            f"conf receiver 0 {destination(MAIN_KEY, 'lxmf.delivery').hex()} {MAIN_SA1} {MAIN_KEY.hex()}",
            f"conf receiver 1 {destination(BACKUP_KEY, 'lxmf.delivery').hex()} {BACKUP_SA1} {BACKUP_KEY.hex()}"])
        # Największe zgłoszenie z przycisków przy najdłuższym adresie i frazie (64 B i 96 B) to 220 B: limit 256 B
        # SA1 nie daje się przekroczyć, bo limity tekstów odrzucają dłuższe pola wcześniej ("addresses", "phrases").
        longest = station_doc(addresses=["a" * 64], phrases=[["b" * 96, "", ""]])
        self.assertTrue(self.parse(longest)[0].startswith(f"parse ok worst={check_button_configuration('a' * 64, ('b' * 96,))} "))
        self.assertEqual(check_button_configuration("a" * 64, ("b" * 96,)), 220)
        node = self.parse(node_doc())
        self.assertEqual(node[1:], ["conf role=1 stations=0 profile=p1", "conf ifac " + "22" * 16])
        wrong_lxmf = station_doc()
        wrong_lxmf["receiver"]["backup"]["lxmf"] = destination(MAIN_KEY, "lxmf.delivery").hex()   # adres innego klucza
        same = station_doc()
        same["receiver"]["backup"] = card(MAIN_KEY)   # główna i zapasowa to ta sama tożsamość
        cases = [
            (station_doc(colour="red"), "colour"),                       # pole nieznane: jego nazwa
            (station_doc(addresses=["a\\\\b"]), "addresses"),             # ukośnik wsteczny w dokumencie
            (wrong_lxmf, "receiver"), (same, "receiver"),
            (station_doc(profile="p2"), "radio"),                        # profil spoza układu radiowego
            (station_doc(addresses=[]), "addresses"), (station_doc(addresses=["a"] * 9), "addresses"),
            (station_doc(addresses=["a" * 65]), "addresses"), (station_doc(addresses=['a"b']), "addresses"),
            (station_doc(phrases=[["ł" * 49, "", ""]]), "phrases"), (station_doc(phrases=[["", "", ""]]), "phrases"),
            (station_doc(phrases=[["a", "b"]]), "phrases"), (station_doc(stations=0), "stations"),
            (station_doc(stations=1001), "stations"), (dict(node_doc(), stations=3), "stations"),
            ({"role": "osp", "ifac": "00" * 16, "radio": {"profile": "p1"}}, "role"),
            ({"role": "wezel", "radio": {"profile": "p1"}}, "ifac"), ("[1,2]", "json"), ("", "json"),
        ]
        for value, detail in cases:
            self.assertEqual(self.parse(value), [f"parse err {detail}"], value)
        self.assertEqual(self.parse(station_doc(), profile="p2"), ["parse err radio"])

    def test_numbered_network_card_binding(self):
        network = {"id": 100, "station": 4, "root": 1, "parent": 1, "backup_parent": 0,
                   "receiver_main": 2, "receiver_backup": 3}
        main, backup = card(MAIN_KEY), card(BACKUP_KEY)
        main.update(id=2, net_id=100, x25519=main["key"][:64])
        backup.update(id=3, net_id=100, x25519=backup["key"][:64])
        doc = station_doc(network=network, receiver={"main": main, "backup": backup})
        self.assertIn("conf network 100 4 1 1 0 2 3 ttl=7", self.parse(doc))
        keys = dict(doc, priority_keys=[{"id": 5, "ed25519": "ab" * 32, "x25519": "cd" * 32}])
        self.assertIn("conf network 100 4 1 1 0 2 3 ttl=7", self.parse(keys))
        self.assertIn("conf network 100 4 1 1 0 2 3 ttl=15", self.parse(dict(keys, network=dict(network, ttl=15))))
        for ttl in (0, 16, True, "7"):
            self.assertEqual(self.parse(dict(keys, network=dict(network, ttl=ttl))), ["parse err network"])
        # `behind` only in the root's document: a station relay learns down routes only to its neighbours.
        root = dict(node_doc(), network=dict(network, station=1, parent=0))
        planned = self.parse(dict(root, priority_keys=[{"id": 5, "ed25519": "ab" * 32, "x25519": "cd" * 32,
                                                        "behind": [7, 8]}, {"id": 6, "ed25519": "ab" * 32,
                                                                            "x25519": "cd" * 32, "behind": [7]}]))
        self.assertEqual([line for line in planned if line.startswith("conf behind")],
                         ["conf behind 7 via 5", "conf behind 8 via 5", "conf behind 7 via 6"])
        for behind in ([7], []):
            self.assertEqual(self.parse(dict(doc, priority_keys=[{"id": 5, "ed25519": "ab" * 32, "x25519": "cd" * 32,
                                                                  "behind": behind}])),
                             ["parse err priority_keys"], behind)
        for behind in ([5], [1], [7, 7], "7"):
            self.assertEqual(self.parse(dict(root, priority_keys=[{"id": 5, "ed25519": "ab" * 32, "x25519": "cd" * 32,
                                                                   "behind": behind}])),
                             ["parse err priority_keys"], behind)
        self.assertEqual(self.parse(dict(doc, priority_keys=[{"id": 5, "ed25519": "ab" * 32}])),
                         ["parse err priority_keys"])
        self.assertEqual(self.parse(dict(doc, priority_keys=[])), ["parse err priority_keys"])
        self.assertEqual(self.parse(dict(doc, priority_keys=[{"id": 4, "ed25519": "ab" * 32, "x25519": "cd" * 32}])),
                         ["parse err priority_keys"])
        self.assertEqual(self.parse(dict(doc, priority_keys=[{"id": 5, "ed25519": "ab" * 32, "x25519": "cd" * 32}] * 2)),
                         ["parse err priority_keys"])
        bad = station_doc(network=network, receiver={"main": dict(main, net_id=101), "backup": backup})
        self.assertEqual(self.parse(bad), ["parse err receiver"])
        self.assertEqual(self.parse(station_doc(network=dict(network, station=1))), ["parse err network"])
        root = dict(node_doc(), network=dict(network, station=1, parent=0),
                    priority_keys=[{"id": 5, "ed25519": "ab" * 32, "x25519": "cd" * 32}])
        self.assertIn("conf network 100 1 1 0 0 2 3 ttl=7", self.parse(root))

    def test_numbered_envelope_plaintext_reaches_station_only_with_active_binding(self):
        network = {"id": 100, "station": 4, "root": 1, "parent": 1, "backup_parent": 0,
                   "receiver_main": 2, "receiver_backup": 3}
        main, backup = card(MAIN_KEY), card(BACKUP_KEY)
        main.update(id=2, net_id=100, x25519=main["key"][:64])
        backup.update(id=3, net_id=100, x25519=backup["key"][:64])
        doc = station_doc(network=network, receiver={"main": main, "backup": backup})
        content = compact([1, 1, self.rid(79), 1, 1, 1])
        out = self.world(["cfg " + json.dumps(doc, ensure_ascii=False),
                          f"inenv 100 2 4 {content}", f"inenv 101 2 4 {content}",
                          f"inenv 100 3 4 {content}", f"inenv 100 2 5 {content}",
                          "inenv 100 2 4 nonsense", "stats numbered"])
        # Wrong network, inactive receiver, other station, malformed SA1: permanent rejections are
        # resolved (true), so the envelope gets its HACK and the receiver its proof, as on LXMF.
        self.assertEqual(self.find(out, "envrx "), ["envrx 1"] * 5)
        self.assertIn("received=1 rejected=4", self.find(out, "stats numbered")[0])

    def test_numbered_silence_exception_burns_three_durable_unacked_attempts(self):
        network = {"id": 100, "station": 4, "root": 1, "parent": 1, "backup_parent": 0,
                   "receiver_main": 2, "receiver_backup": 3}
        main, backup = card(MAIN_KEY), card(BACKUP_KEY)
        main.update(id=2, net_id=100, x25519=main["key"][:64])
        backup.update(id=3, net_id=100, x25519=backup["key"][:64])
        doc = station_doc(network=network, receiver={"main": main, "backup": backup})
        rid = self.rid(91)
        out = self.world(["cfg " + json.dumps(doc, ensure_ascii=False), "now 100", self.sub(self.request(rid)),
                          "silence 1 " + rid, "poll", "rcpt 1 1", "now 160", "poll", "rcpt 2 1",
                          "now 220", "poll", "rcpt 3 1", "now 280", "poll", "restart", "poll",
                          "reg after", "stats after"])
        sends = self.find(out, "numbered ")
        self.assertEqual(len(sends), 3)
        self.assertTrue(all(line.split()[4] == "1" for line in sends))
        self.assertIn("delivered=0", self.find(out, "stats after")[0])
        self.assertEqual(self.regs(out, "after")[rid]["att"], 3)

    def test_numbered_busy_own_slot_is_not_a_failed_attempt(self):
        # Sprzęt: REQ 20 szło minutami, APP failed 24. Zajęte łącze (własna ramka WICI-Link w drodze) to nie
        # nieudana próba: bez failed, bez zapisu FRAM w obiegu pętli, zgłoszenia idą jedno po drugim.
        network = {"id": 100, "station": 4, "root": 1, "parent": 1, "backup_parent": 0,
                   "receiver_main": 2, "receiver_backup": 3}
        main, backup = card(MAIN_KEY), card(BACKUP_KEY)
        main.update(id=2, net_id=100, x25519=main["key"][:64])
        backup.update(id=3, net_id=100, x25519=backup["key"][:64])
        doc = station_doc(network=network, receiver={"main": main, "backup": backup})
        script = ["cfg " + json.dumps(doc, ensure_ascii=False), "oneslot 1", "now 100"]
        script += [self.sub(self.request(self.rid(200 + i))) for i in range(20)]
        script += ["poll", "writes first"] + ["poll"] * 5 + ["writes busy", "stats busy"]
        for handle in range(1, 21):
            script += [f"rcpt {handle} 1", "poll"]
        script += ["stats end", "reg end"]
        out = self.world(script)
        sends = self.find(out, "numbered ")
        self.assertEqual([int(line.split()[1]) for line in sends], list(range(1, 21)))
        self.assertEqual(len({line.split()[5] for line in sends}), 20)   # każde zgłoszenie raz
        first, busy = (int(self.find(out, f"writes {label}")[0].split()[2]) for label in ("first", "busy"))
        self.assertEqual(first, busy)
        self.assertIn("sent=1 delivered=0 failed=0", self.find(out, "stats busy")[0])
        self.assertIn("sent=20 delivered=20 failed=0", self.find(out, "stats end")[0])
        self.assertTrue(all(row["att"] == 1 for row in self.regs(out, "end").values()))

    # --- stacja: magazyn, warstwa aplikacji, USB, ekran ------------------------

    def world(self, script):
        result = subprocess.run([str(self.binary), "world"], input="\n".join(script) + "\n", capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr)
        return result.stdout.splitlines()

    @staticmethod
    def records(out, prefix, label):
        """Rows "<prefix> <label> key=value ..." as dicts (values as int where possible)."""
        rows = []
        for line in out:
            parts = line.split(" ")
            if len(parts) < 2 or parts[0] != prefix or parts[1] != label:
                continue
            row = {}
            for part in parts[2:]:
                key, _, value = part.partition("=")
                row[key] = int(value) if value.lstrip("-").isdigit() and key not in ("num", "id") else value
            rows.append(row)
        return rows

    def regs(self, out, label):
        return {r["id"]: r for r in self.records(out, "reg", label)}

    def stats(self, out, label):
        return self.records(out, "stats", label)[0]

    @staticmethod
    def find(out, prefix):
        return [line for line in out if line.startswith(prefix)]

    CONFIG = "cfg " + json.dumps(station_doc(phrases=[["osoba na wózku", "людина на візку", "wheelchair user"]]), ensure_ascii=False)

    @staticmethod
    def rid(n):
        """Request id with short number n (first 16 bits) and distinct tail."""
        return "%04x" % n + "%028x" % (n * 7919 + 1)

    @staticmethod
    def request(rid, revision=0, people=1, urgency=0, text="", category=2, location="Szkoła"):
        return [1, 0, rid, revision, category, people, location, text, urgency]

    def sub(self, value):
        return "sub " + compact(value)

    def test_store_transactions_restart_and_torn_writes(self):
        register = 0x10000   # store::REGISTER_BASE, gniazda po 512 B
        out = self.world([
            "wipe", "diag", "restart", "diag",
            "now 5", "txreq 0 11 0 1", "txreq 1 22 0 1", "txreq 0 11 1 0", "reg a",
            "restart", "reg b", "diag",
            # Zanik zasilania przed znacznikiem COMMIT (nagłówek 24 B i część rekordu): gniazdo zachowuje poprzednią treść.
            "tear 300", "txreq 0 11 2 0", "restart", "reg c", "diag",
            # Zanik po COMMIT (24 + 520 + 8 B), przed przepisaniem do gniazda: transakcja wykonana ponownie przy starcie.
            "tear 552", "txreq 0 11 3 0", "diag", "tear -1", "restart", "reg d", "diag",
            # Uszkodzony rekord gniazda i śmieci w pustym gnieździe: wyłączone z użycia, nigdy wolne.
            f"flip {register + 40}", f"poke {register + 3 * 512 + 100} 90", "restart", "slot 0", "slot 1", "slot 2", "slot 3",
            "reg e", "diag",
        ])
        self.assertEqual(self.find(out, "begin "), ["begin new"] + ["begin ok"] * 5)   # pusta FRAM: nowa stacja
        diags = self.find(out, "diag ")
        self.assertIn("ok=1", diags[0])
        self.assertIn("head=0 min=1 requests=0", diags[1])
        first = self.records(out, "reg", "a")
        self.assertEqual([(r["slot"], r["rmax"], r["gen"]) for r in first], [(0, 1, 1), (1, 0, 1)])
        self.assertEqual(self.records(out, "reg", "b"), first)   # indeks odtworzony z FRAM po restarcie
        self.assertEqual(self.find(out, "txreq "), ["txreq 1 1"] * 3 + ["txreq 0 1", "txreq 0 0"])
        self.assertEqual([r["rmax"] for r in self.records(out, "reg", "c")], [1, 0])   # zapis bez COMMIT odrzucony
        self.assertIn("replayed=0", diags[3])
        self.assertIn("ok=0", diags[4])                                                 # magazyn stoi do restartu
        self.assertEqual([r["rmax"] for r in self.records(out, "reg", "d")], [3, 0])   # zatwierdzona: wykonana ponownie
        self.assertIn("replayed=1", diags[5])
        # Uszkodzone gniazda: stan CORRUPT (2), liczone w diagnostyce; pierwsze wolne gniazdo to 2.
        self.assertEqual(self.find(out, "slot "), ["slot 0 state=2", "slot 1 state=1", "slot 2 state=0", "slot 3 state=2"])
        self.assertEqual([r["slot"] for r in self.records(out, "reg", "e")], [1])
        self.assertIn("corrupt=2", diags[6])
        self.assertIn("free=2", diags[6])

    def test_store_corrupt_ring_block_is_rewritten(self):
        # Blok pierścienia z błędnym znacznikiem (policzony przy starcie) nie blokuje transakcji ze zdarzeniem.
        ring = 0x42000   # store::RING_BASE
        out = self.world([self.CONFIG, self.sub(self.request(self.rid(41))), "diag", "flip %d" % (ring + 40), "restart", "diag",
                          self.sub(self.request(self.rid(42))), "maintain", "restart", "diag"])
        self.assertEqual(self.find(out, "sub ")[1].split()[1], "stored")
        diags = [dict(f.split("=", 1) for f in line.split()[1:] if "=" in f) for line in self.find(out, "diag ")]
        self.assertEqual([d["corrupt"] for d in diags], ["0", "1", "0"])   # maintain zapisał blok od nowa
        # Nowa epoka pierścienia (laptop robi migawkę), numeracja dalej za uszkodzonym blokiem; rejestr zostaje.
        self.assertNotEqual(diags[0]["epoch"], diags[1]["epoch"])
        self.assertEqual(diags[1]["epoch"], diags[2]["epoch"])
        self.assertEqual((diags[0]["head"], diags[1]["head"], diags[1]["min"], diags[2]["head"]), ("2", "16", "17", "17"))
        self.assertEqual([d["requests"] for d in diags], ["1", "1", "2"])
        # Dwa uszkodzone bloki na końcu pierścienia (zdarzenia 33-64): numeracja za najwyższym możliwym
        # numerem (32 + 2 × 16), więc nowa wiadomość nie dostaje numeru `msg` zachowanej wiadomości 49.
        out = self.world([self.CONFIG, "sevents 47", "in " + compact([1, 4, self.rid(78), 7, "Komunikat"]), "sevents 15", "diag",
                          "flip %d" % (ring + 2 * 512 + 40), "flip %d" % (ring + 3 * 512 + 40), "restart", "diag",
                          "in " + compact([1, 4, self.rid(79), 8, "Komunikat 2"]), "inbox a"])
        diags = [dict(f.split("=", 1) for f in line.split()[1:] if "=" in f) for line in self.find(out, "diag ")]
        self.assertEqual((diags[0]["head"], diags[1]["head"], diags[1]["corrupt"]), ("64", "64", "2"))
        self.assertEqual(sorted(int(line.split("msg=")[1].split()[0]) for line in self.find(out, "msg a ")), [49, 65])
        # Uszkodzony blok zbioru BULLETIN: `bulletin_floor` = najwyższy przyjęty event, komunikat nie wraca.
        bulletin = 0xF200   # store::BULLETIN_BASE
        b = self.rid(77)
        out = self.world([self.CONFIG, "in " + compact([1, 4, b, 7, "Komunikat"]), "flip %d" % (bulletin + 40), "restart",
                          "in " + compact([1, 4, b, 7, "Komunikat"]), "in " + compact([1, 4, b, 8, "Komunikat 2"]), "diag"])
        self.assertIn("messages=2", self.find(out, "diag ")[0])

    def test_retirement_erase_preserves_migration_marker(self):
        out = self.world(["ident", "destroykeep", "destroykeep", "diag"])
        self.assertEqual(self.find(out, "destroykeep "),
                         ["destroykeep 1 57a5 0", "destroykeep 1 57a5 0"])
        self.assertIn("ident=0", self.find(out, "diag ")[0])

    def test_destroy_repairs_fram_with_test_pattern(self):
        # FRAM po programie diagnostycznym L0 (wzór testowy w całej pamięci): bariera przeniesienia uszkodzona,
        # magazyn nie startuje, ekran ma tylko alarmy (main.cpp). ZNISZCZ DANE z panelu jest jedyną naprawą
        # (oprogramowanie.md, „Pamięć FRAM”): USŁUGI bez pozycji wymagających magazynu, sekwencja GÓRA, DÓŁ,
        # GÓRA, OK woła destroy, a po nim bariera jest pusta, dziennik ma format READY i magazyn startuje.
        labels = ui_texts.load()["labels"]
        to_services = ["K OK 0"] + ["K DOWN 0"] * 3 + ["K OK 0"] + ["K DOWN 0"] * 20 + ["K OK 0", "R"]
        out = self.world(["garbage", "alarms", "L 0"] + to_services +
                         ["K DOWN 0", "K OK 0", "R", "K UP 0", "K DOWN 0", "K UP 0", "K OK 0", "R", "diag"])
        # bariera przed: uszkodzona; dziennik odczytany; kasowanie; bariera po: pusta i bez przeniesienia; magazyn
        self.assertEqual(self.find(out, "garbage "), ["garbage 0 1 1 1 1 ok 1"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["services", "destroy", "main"])
        self.assertEqual(self.lines(s[0]), [labels["WYCISZ_DZWIEK"][0], labels["ZNISZCZ_DANE"][0], "", "", ""])
        self.assertIn("destroyed 1", out)
        self.assertIn("ok=1", self.find(out, "diag ")[0])

    def test_store_event_ring_close_maintain_and_destroy(self):
        out = self.world([
            "sevents 300", "ev 44", "ev 45", "ev 300", "diag", "restart", "ev 45", "ev 300", "diag",
            "txreq 0 11 0 1", "txreq 5 22 0 1", "close", "slot 0", "slot 5", "diag", "restart", "slot 0", "slot 5", "diag",
            "maintain", "slot 0", "slot 5", "diag", "restart", "slot 0", "diag",
            "ident", "txreq 3 33 0 1", "destroy", "diag", "restart", "diag",
            # ZNISZCZ DANE przerwane zanikiem zasilania: dokończone przy starcie, nowa pamięć.
            "txreq 3 33 0 1", "destroying", "restart", "diag",
            # Zdarzenie `radio`: przełącznik ma pierwszeństwo i wyklucza wyjątek ciszy z panelu.
            "silence 1 " + "11" * 16, "ev 1", "radioev 1", "ev 2", "radioev 0", "ev 3",
        ])
        self.assertEqual(self.find(out, "sevents"), ["sevents 300"])
        evs = self.find(out, "ev ")
        self.assertEqual(evs[0].split()[:2], ["ev", "0"])           # nadpisane: najstarsze w pierścieniu to 45
        self.assertEqual(evs[1], "ev 1 45 kind=6 a=3 value=44")
        self.assertEqual(evs[2], "ev 1 300 kind=6 a=3 value=299")
        self.assertEqual(evs[3:5], evs[1:3])
        diags = self.find(out, "diag ")
        self.assertIn("head=300 min=45", diags[0])
        self.assertIn("head=300 min=45", diags[1])
        epoch = diags[1].split("epoch=")[1]
        # ZAMKNIJ ZDARZENIE: nowa epoka, wpisy starej epoki STALE (3) i wolne do użycia, pierścień od zera.
        self.assertEqual(self.find(out, "close "), ["close 1"])
        slots = self.find(out, "slot ")
        self.assertEqual(slots[:4], ["slot 0 state=3", "slot 5 state=3"] * 2)
        self.assertIn("head=0 min=1 requests=0", diags[2])
        self.assertNotEqual(diags[2].split("epoch=")[1], epoch)
        self.assertEqual(diags[3].split("epoch=")[1], diags[2].split("epoch=")[1])
        # maintain() nadpisuje gniazda starej epoki (2 wpisy + 16 bloków pierścienia) transakcjami po 3.
        self.assertEqual(self.find(out, "maintain "), ["maintain 6"])
        self.assertEqual(slots[4:], ["slot 0 state=0", "slot 5 state=0", "slot 0 state=0"])
        self.assertIn("scrubbed=18", diags[4])
        # ZNISZCZ DANE: pusty magazyn bez znacznika tożsamości, nowa epoka.
        self.assertEqual(self.find(out, "ident "), ["ident 1 1"])
        self.assertEqual(self.find(out, "destroy "), ["destroy 1"])
        self.assertIn("requests=0", diags[6])
        self.assertIn("ident=0", diags[6])
        self.assertEqual(self.find(out, "begin "), ["begin ok"] * 4 + ["begin new"])
        self.assertIn("requests=0", diags[8])
        self.assertEqual(self.find(out, "ev ")[-3:], ["ev 1 1 kind=4 a=5 value=4369", "ev 1 2 kind=4 a=3 value=0", "ev 1 3 kind=4 a=5 value=4369"])

    def test_store_config_copies_hash_invalid_and_restart(self):
        doc = json.dumps(station_doc(addresses=["Obiekt A", "Obiekt B"]), ensure_ascii=False)
        bad = json.dumps(station_doc(addresses=["x"], colour=1), ensure_ascii=False)
        out = self.world(["cfg " + doc, "addr", "cfgbad " + json.dumps(station_doc(addresses=["Inny"]), ensure_ascii=False), "addr",
                          "cfg " + bad, "addr", "staged 0 20", "restart", "addr", "cfgdump", "diag",
                          "cfg " + json.dumps(station_doc(addresses=["Trzeci"]), ensure_ascii=False), "restart", "addr"])
        cfgs = self.find(out, "cfg ")
        self.assertEqual(cfgs[0], "cfg 1 ok - worst=%d seq=1" % check_button_configuration("Obiekt A", ()))
        self.assertEqual(cfgs[1], "cfg 1 hash - worst=0 seq=1")       # SHA-256 dokumentu nie zgadza się
        self.assertEqual(cfgs[2], "cfg 1 invalid colour worst=0 seq=1")
        self.assertEqual(cfgs[3].split()[:2], ["cfg", "1"])
        self.assertTrue(cfgs[3].endswith("seq=2"))
        addresses = self.find(out, "addresses ")
        self.assertEqual(addresses[:4], ["addresses 2 selected 0 |Obiekt A |Obiekt B |location Obiekt A"] * 4)  # poprzednia zostaje
        self.assertEqual(addresses[4], "addresses 1 selected 0 |Trzeci |location Trzeci")
        self.assertEqual(self.find(out, "staged "), ["staged 1 " + bad[:20]])   # nieaktywna kopia w zapisie
        # Konfiguracja czytana kawałkami z kopii w FRAM po restarcie równa rozbiorowi dokumentu w RAM.
        self.assertEqual(self.find(out, "conf "), [x for x in self.parse(doc) if x.startswith("conf ")])
        self.assertIn("cfgcorrupt=0", self.find(out, "diag ")[0])

    def lifecycle(self, messages, setup=None):
        """Request X with r_max = 1 and r_rcv = -1, then messages from the active receiver identity."""
        x = self.rid(1234)
        script = [self.CONFIG, self.sub(self.request(x)), self.sub(self.request(x, 1, people=2))]
        script += setup or []
        for m in messages:
            script.append(m if isinstance(m, str) else "in " + compact(m))
        script += ["reg end", "inbox end", "stats end"]
        out = self.world(script)
        return out, self.regs(out, "end")[x], self.stats(out, "end")

    def test_station_lifecycle_vectors(self):
        x = self.rid(1234)
        # RECEIVED(X,0), RECEIVED(X,1): r_rcv = 1, etap odebrane.
        _, r, s = self.lifecycle([[1, 1, x, 0, 1, 1], [1, 1, x, 1, 1, 1]])
        self.assertEqual((r["rrcv"], r["stage"], r["dec"]), (1, 3, 0))
        # STATUS(X,0,e=10,s=3), RECEIVED(X,1): decyzja 3, etap odebrane.
        _, r, s = self.lifecycle([[1, 2, x, 0, 10, 3], [1, 1, x, 1, 1, 1]])
        self.assertEqual((r["dec"], r["drev"], r["stage"], r["shi"]), (3, 0, 3, 10))
        # STATUS(X,1,e=10,s=2), STATUS(X,0,e=9,s=3): drugi pominięty; decyzja 2.
        _, r, s = self.lifecycle([[1, 2, x, 1, 10, 2], [1, 2, x, 0, 9, 3]])
        self.assertEqual((r["dec"], r["drev"], r["stage"], s["skipped"], s["received"]), (2, 1, 3, 1, 2))
        # STATUS(X,1,e=10,s=6) dwa razy: drugi pominięty jako powtórzenie; wpis zamknięty (decyzja 6 z r_max).
        _, r, s = self.lifecycle([[1, 2, x, 1, 10, 6], [1, 2, x, 1, 10, 6]])
        self.assertEqual((r["dec"], s["skipped"], r["closed"]), (6, 1, 1))
        # RECEIVED(X,2): pominięty (r > r_max).
        out, r, s = self.lifecycle([[1, 1, x, 2, 1, 1]])
        self.assertEqual((r["rrcv"], r["stage"], s["skipped"]), (-1, 0, 1))
        self.assertEqual(self.find(out, "rx "), ["rx 1 0"])   # rozstrzygnięty: dowód
        # REPLY(X,1,e=5), STATUS(X,1,e=4,s=5): oba przyjęte (osobne liczniki); decyzja 5, odpowiedź w skrzynce.
        out, r, s = self.lifecycle([[1, 3, x, 1, 5, "Zadzwoń pod 112"], [1, 2, x, 1, 4, 5]])
        self.assertEqual((r["dec"], r["rhi"], r["shi"], s["skipped"]), (5, 5, 4, 0))
        inbox = self.records(out, "msg", "end")
        self.assertEqual([(m["type"], m["event"], m["read"]) for m in inbox], [(3, 5, 0)])
        # STATUS(X,0,e=10,s=6), potem nowa rewizja 2: decyzja 6 zostaje, etap zapisane, wpis nie jest zamknięty.
        _, r, s = self.lifecycle([[1, 2, x, 0, 10, 6], self.sub(self.request(x, 2, people=3))])
        self.assertEqual((r["dec"], r["drev"], r["stage"], r["rmax"], r["closed"]), (6, 0, 0, 2, 0))
        # Cel bez trasy: stos pyta o trasę, pakiet nie wychodzi, więc `nadane` i liczba prób zostają, a ANULUJ działa.
        out, r, s = self.lifecycle(["unknown 1", "poll", "cancel " + x])
        self.assertEqual(self.find(out, "path request"), ["path request"])
        self.assertEqual(self.find(out, "send "), [])
        self.assertEqual(self.find(out, "cancel "), ["cancel stored 0"])
        self.assertEqual((r["att"], r["flags"] & 1, s["failed"]), (0, 0, 1))
        # Stos odmówił już po przekazaniu (sendReady przyjął): `nadane` zostaje, ANULUJ daje too_late.
        out, r, s = self.lifecycle(["refuse 1", "poll", "cancel " + x])
        self.assertEqual(self.find(out, "cancel "), ["cancel too_late 0"])
        self.assertEqual((r["att"], r["flags"] & 1), (1, 1))
        # X nadany (`nadane`), dowód i RECEIVED utracone, ANULUJ: too_late; późny RECEIVED(X,1) daje odebrane.
        out, r, s = self.lifecycle(["poll", "rcpt 1 0", "cancel " + x, [1, 1, x, 1, 1, 1]])
        self.assertEqual(self.find(out, "cancel "), ["cancel too_late 0"])
        self.assertEqual((r["stage"], r["flags"] & 1), (3, 1))
        # STATUS(Y,0,e=3,s=3) dla Y spoza rejestru: pominięty.
        out, r, s = self.lifecycle([[1, 2, self.rid(4321), 0, 3, 3]])
        self.assertEqual((s["skipped"], r["dec"]), (1, 0))
        # BULLETIN(B,e=100) dwa razy: drugi pominięty; BULLETIN(B1,e=200 000), BULLETIN(B2,e=100 000): drugi
        # pominięty (starszy o ponad dobę).
        b1, b2 = self.rid(7001), self.rid(7002)
        out, r, s = self.lifecycle([[1, 4, b1, 100, "Woda o 10"], [1, 4, b1, 100, "Woda o 10"], [1, 4, b1, 200000, "Prąd"],
                                    [1, 4, b2, 100000, "Stary"], [1, 4, b2, 113601, "Nowy"]])
        self.assertEqual(s["bulletins"], 2)
        self.assertEqual([m["event"] for m in self.records(out, "msg", "end")], [100, 200000, 113601])

    def test_station_messages_only_from_active_receiver(self):
        x = self.rid(1234)
        received = compact([1, 1, x, 1, 1, 1])
        out = self.world([self.CONFIG, self.sub(self.request(x)), self.sub(self.request(x, 1)),
                          f"infrom {BACKUP_SA1} {received}", f"infrom {'cd' * 16} {received}", "inraw nonsense",
                          "in " + compact([1, 0, x, 0, 2, 1, "a", "", 0]),   # REQUEST od odbiorcy: zły typ
                          "reg a", "stats a", "backup", f"infrom {MAIN_SA1} {received}", f"infrom {BACKUP_SA1} {received}",
                          "reg b", "stats b"])
        # Obca tożsamość, zły format i zły typ: trwałe odrzucenie z dowodem. Druga tożsamość tego odbiorcy
        # (zapasowa przed KLUCZ ZAPASOWY, główna po nim): „jeszcze nie”, bez dowodu, więc odbiorca ponowi.
        self.assertEqual(self.find(out, "rx "), ["rx 0 0", "rx 1 0", "rx 1 0", "rx 1 0", "rx 0 0", "rx 1 0"])
        self.assertEqual((self.stats(out, "a")["rejected"], self.regs(out, "a")[x]["stage"]), (4, 0))
        # Po KLUCZ ZAPASOWY tylko zapasowa tożsamość jest aktywna.
        self.assertEqual((self.stats(out, "b")["rejected"], self.regs(out, "b")[x]["stage"]), (5, 3))

    def test_station_register_full_release_and_inbox_full(self):
        z = self.rid(1)
        script = [self.CONFIG, "silence 1", self.sub(self.request(z)), "poll", "cancel " + z]
        script += [self.sub(self.request(self.rid(100 + i))) for i in range(255)]
        script += ["diag", self.sub(self.request(self.rid(400))), "diag", "cancel " + z, self.sub(self.request(z, 0)),
                   self.sub(self.request(self.rid(401)))]
        # X zamknięty (decyzja 6 z r_max), nowe zgłoszenie zwalnia go; późny STATUS pominięty.
        x = self.rid(100)
        script += ["in " + compact([1, 2, x, 0, 10, 6]), self.sub(self.request(self.rid(402))), "in " + compact([1, 2, x, 0, 11, 2]),
                   "stats a", self.sub(self.request(self.rid(403))), self.sub(self.request(x, 0)), self.sub(self.request(x, 1))]
        out = self.world(script)
        subs = self.find(out, "sub ")
        self.assertEqual(subs[:256], ["sub stored 0 0 %04d" % n for n in [1] + list(range(100, 355))])
        diags = self.find(out, "diag ")
        self.assertIn("requests=256", diags[0])
        self.assertIn("free=-1", diags[0])
        # Z (anulowany w ciszy, nigdy nie nadany) zwolniony; ANULUJ i ponowny submit tej rewizji: z pamięci zwolnionych.
        self.assertEqual(subs[256], "sub stored 0 0 0400")
        self.assertEqual(self.find(out, "cancel "), ["cancel stored 0", "cancel stored 1"])
        self.assertEqual(subs[257], "sub duplicate 1 1 0001")
        self.assertEqual(subs[258], "sub full 0 0 0401")   # brak wpisu zamkniętego: kolejka_pelna
        self.assertEqual(subs[259], "sub stored 0 0 0402")
        self.assertEqual(self.stats(out, "a")["skipped"], 1)
        self.assertEqual(subs[260:], ["sub full 0 0 0403", "sub duplicate 1 1 0100", "sub closed 0 0 0100"])
        # Skrzynka pełna REPLY otwartego zgłoszenia (bez dowodu, odbiorca ponowi).
        y = self.rid(500)
        script = [self.CONFIG, self.sub(self.request(y))]
        script += ["in " + compact([1, 3, y, 0, e, "odp %d" % e]) for e in range(1, 130)]
        script += ["stats b"]
        out = self.world(script)
        self.assertEqual(self.find(out, "rx "), ["rx 1 0"] * 128 + ["rx 0 0"])
        self.assertEqual((self.stats(out, "b")["full"], self.stats(out, "b")["evicted"]), (1, 0))

    def test_station_retry_schedule(self):
        out = self.world([f"retry {a} 0 0 {r}" for r in (0, 40) for a in range(0, 6)] +
                         [f"retry 1 0 {6 * 3600} {r}" for r in (0, 40)] + [f"retry 2 1 0 {r}" for r in (0, 1800, 1801)])
        values = [int(x.split()[1]) for x in self.find(out, "retry ")]
        # Po FAILED 1, 2, 5, 15 min ±20% (0,8 i 1,2), po 6 h co 60 min ±20%; po DELIVERED 30–60 min.
        self.assertEqual(values, [48, 48, 96, 240, 720, 720, 72, 72, 144, 360, 1080, 1080, 2880, 4320, 1800, 3600, 1800])
        x = self.rid(1234)
        out = self.world([self.CONFIG, "now 100", self.sub(self.request(x)), "poll", "reg a", "now 160", "rcpt 1 0", "reg b",
                          "now 400", "poll", "now 401", "rcpt 2 1", "reg c", "now 1001", "poll", "rcpt 3 1", "reg d", "stats e"])
        a, b, c, d = (self.regs(out, label)[x] for label in "abcd")
        self.assertEqual((a["stage"], a["att"], a["next"], a["flags"]), (1, 1, 160, 1))   # limit potwierdzenia 60 s
        self.assertTrue(160 + 48 <= b["next"] <= 160 + 72, b)                             # FAILED: 60 s ±20%
        self.assertEqual((c["stage"], c["att"], c["next"]), (2, 2, 401 + 600))            # DELIVERED: 10 min na RECEIVED
        self.assertEqual((d["stage"], d["att"]), (2, 3))
        self.assertTrue(1001 + 1800 <= d["next"] <= 1001 + 3600, d)                       # potem co 30–60 min
        self.assertEqual(self.find(out, "send ")[0].split()[2], MAIN_SA1)                 # do celu "wici.sa1" odbiorcy
        self.assertEqual(self.find(out, "send ")[0].split(" ", 3)[3],
                         '["WICI",1,"%s","%s",%s]' % (SELF, MAIN_SA1, compact(self.request(x))))
        self.assertEqual(self.find(out, "stats e")[0], "stats e sent=3 delivered=2 failed=1 received=0 rejected=0 skipped=0 bulletins=0 "
                                                      "full=0 evicted=0")

    def test_parent_contact_wakes_waiting_messages(self):
        # Próby przy stole 2026-11-14: po ciszy przekaźnika zgłoszenia czekały do 15 min, choć droga działała.
        # Kontakt z rodzicem przyspiesza jedną wiadomość po nieudanych próbach: BEACON najwyżej raz na 5 min
        # i z rozrzutem do 120 s, HACK zawsze i do 10 s; wiadomość z krótkim odstępem zostaje bez zmiany.
        x, y = self.rid(2101), self.rid(2102)
        out = self.world([self.CONFIG, "now 100", self.sub(self.request(x)), "now 101", self.sub(self.request(y)),
                          "poll", "rcpt 1 0", "rcpt 2 0", "parent 0",
                          "now 200", "poll", "rcpt 3 0", "rcpt 4 0",
                          "now 400", "poll", "rcpt 5 0", "rcpt 6 0", "reg a",
                          "parent 0", "reg b", "parent 0", "parent 1", "reg c", "parent 1",
                          "now 701", "parent 0",
                          # Obie przyspieszone próby bez HACK: HACK nie przyspiesza, aż przyspieszy BEACON.
                          "poll", "rcpt 7 0", "rcpt 8 0", "parent 1", "now 1010", "parent 0", "parent 1",
                          # BEACON przyspiesza tylko stację bez HACK rodzica od 5 min.
                          "now 1200", "poll", "rcpt 9 0", "rcpt 10 0", "parent 1", "now 1320", "parent 0", "now 1501", "parent 0"])
        wakes = self.find(out, "wake ")
        self.assertEqual(wakes, ["wake 0", "wake 1", "wake 0", "wake 1", "wake 0", "wake 0", "wake 0", "wake 1", "wake 1",
                                 "wake 0", "wake 0", "wake 1"])
        a, b, c = (self.regs(out, label) for label in "abc")
        self.assertTrue(all(a[i]["att"] == 3 and a[i]["next"] > 400 + 120 for i in (x, y)), a)
        self.assertTrue(400 <= b[x]["next"] <= 400 + 120 and b[y]["next"] == a[y]["next"], b)  # najstarsza pierwsza
        self.assertTrue(400 <= c[y]["next"] <= 400 + 10, c)

    def test_station_queue_order_in_flight_and_silence(self):
        ids = [self.rid(n) for n in (11, 12, 13, 14)]
        test = [1, 5, ids[0], 0, 9, 1, "Szkoła", "test", 0]
        script = [self.CONFIG, "now 10", self.sub(test), "now 20", self.sub(self.request(ids[1], urgency=0)), "now 30",
                  self.sub(self.request(ids[2], urgency=1)), "now 40", self.sub(self.request(ids[3], urgency=2)),
                  "poll", "poll", "rcpt 1 1", "poll", "rcpt 2 1", "rcpt 3 1", "poll"]
        out = self.world(script)
        sent = [line.split()[3] for line in self.find(out, "send ")]
        order = [json.loads(p)[4][2] for p in sent]
        # Pilność 2 pierwsza, potem REQUEST według COMMIT, TEST na końcu; najwyżej 2 w drodze.
        self.assertEqual(order, [ids[3], ids[1], ids[2], ids[0]])
        self.assertEqual(self.find(out, "inflight "), ["inflight 2", "inflight 2", "inflight 2", "inflight 1"])
        # Cisza z panelu wstrzymuje wysyłkę; wyjątek przepuszcza jedno zgłoszenie, ale nie przy przełączniku.
        a, b = self.rid(21), self.rid(22)
        out = self.world([self.CONFIG, self.sub(self.request(a)), self.sub(self.request(b)), "silence 1", "poll", "switch 1",
                          "silence 1 " + b, "poll", "switch 0", "poll", "in " + compact([1, 1, b, 0, 1, 1]),
                          "in " + compact([1, 2, self.rid(99), 0, 3, 3]), "silence 0", "poll"])
        sends = [json.loads(line.split()[3])[4][2] for line in self.find(out, "send ")]
        self.assertEqual(sends, [b, a])
        self.assertEqual(self.find(out, "inflight "), ["inflight 0", "inflight 0", "inflight 1", "inflight 2"])
        self.assertEqual(self.find(out, "rx "), ["rx 1 1", "rx 1 0"])   # ruch zgłoszenia z wyjątkiem (dowód w ciszy)
        # Wyjątek obejmuje parę (id, revision) i dowody RECEIVED i STATUS: REPLY bez dowodu w ciszy,
        # nowa rewizja tego id czeka jak każda inna wiadomość.
        out = self.world([self.CONFIG, self.sub(self.request(b)), "silence 1 " + b, "in " + compact([1, 1, b, 0, 1, 1]),
                          "in " + compact([1, 2, b, 0, 2, 3]), "in " + compact([1, 3, b, 0, 3, "Czekajcie"]),
                          self.sub(self.request(b, 1)), "poll"])
        self.assertEqual(self.find(out, "rx "), ["rx 1 1", "rx 1 1", "rx 1 0"])
        self.assertEqual(self.find(out, "send "), [])
        # Cisza z panelu (z wyjątkiem) jest w rekordzie meta: przetrwa restart i dalej wstrzymuje wysyłkę.
        out = self.world([self.CONFIG, self.sub(self.request(a)), self.sub(self.request(b)), "silence 1 " + b, "restart", "diag", "poll"])
        self.assertIn("silence=1", self.find(out, "diag ")[0])
        self.assertEqual([json.loads(line.split()[3])[4][2] for line in self.find(out, "send ")], [b])

    def test_station_backup_switch_retargets(self):
        x = self.rid(1234)
        out = self.world([self.CONFIG, "now 100", self.sub(self.request(x)), "poll", "rcpt 1 1", "in " + compact([1, 2, x, 0, 7, 2]),
                          "reg a", "now 101", self.sub(self.request(x, 1)), "poll", "rcpt 2 1", "now 102", "backup", "poll",
                          "reg b", "backup", "diag"])
        sends = self.find(out, "send ")
        self.assertEqual([s.split()[2] for s in sends], [MAIN_SA1, MAIN_SA1, BACKUP_SA1])   # od razu do zapasowej
        b = self.regs(out, "b")[x]
        self.assertEqual((b["flags"] & 4, b["shi"], b["dec"]), (4, 0, 2))   # liczniki od zera, decyzja zostaje
        self.assertEqual(self.find(out, "backup "), ["backup 1", "backup 0"])   # nieodwracalne
        self.assertIn("receiver=1", self.find(out, "diag ")[0])

    def test_station_alarms_and_tests(self):
        x, y = self.rid(31), self.rid(32)
        out = self.world([self.CONFIG, "now 1000", self.sub(self.request(x, urgency=2)), "now 1899", "alarm", "now 1900", "alarm",
                          "ackalarm", "alarm", "in " + compact([1, 1, x, 0, 1, 1]), "now 3699", "alarm", "now 3700", "alarm",
                          "in " + compact([1, 2, x, 0, 3, 3]), "alarm", "now 5000", self.sub(self.request(y, urgency=1)),
                          "now 8599", "alarm", "now 8600", "alarm"])
        self.assertEqual(self.find(out, "alarm "), [
            "alarm none cause=0", "alarm 1 0031 15 cause=1",      # pilność 2: 15 min bez RECEIVED
            "alarm none cause=1",                                 # potwierdzony OK; przyczyna trwa
            "alarm none cause=0", "alarm 2 0031 30 cause=1",      # brak_odczytu: 30 min po RECEIVED bez STATUS r_max
            "alarm none cause=0", "alarm none cause=0", "alarm 1 0032 60 cause=1"])   # pilność 1: 60 min
        out = self.world([self.CONFIG, "now 100", self.sub(self.request(x, urgency=0)), "now 21699", "alarm", "now 21700", "alarm"])
        self.assertEqual(self.find(out, "alarm "), ["alarm none cause=0", "alarm 1 0031 360 cause=1"])   # pilność 0: 6 h
        # TEST: z menu od razu, startowy w oknie 50 s x liczba stacji; WSTRZYMAJ anuluje czekający TEST.
        out = self.world([self.CONFIG, "now 100", "stest 1", "reg a", "stest 1", "pause 1", "reg b", "stest 0", "pause 0",
                          "stest 0", "reg c", "poll", "now 1899", "alarm", "now 1900", "alarm", "test 0102030405060708",
                          "test 0102030405060708", "reg d"])
        a = list(self.regs(out, "a").values())
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["type"], 5)
        self.assertTrue(100 <= a[0]["next"] < 100 + 50 * 2, a)
        self.assertEqual(self.find(out, "stest "), ["stest stored", "stest stored", "stest invalid", "stest stored"])
        self.assertEqual([r["stage"] for r in self.regs(out, "b").values()], [4])
        self.assertEqual(self.find(out, "pause "), ["pause 1 1", "pause 1 0"])
        self.assertEqual(sorted(r["stage"] for r in self.regs(out, "c").values()), [0, 4])
        self.assertEqual(self.find(out, "alarm "), ["alarm none cause=0", "alarm 1 %s 30 cause=1" % [
            r["num"] for r in self.regs(out, "c").values() if r["stage"] == 0][0]])
        tests = self.find(out, "test ")
        self.assertEqual(tests[0], tests[1])   # powtórzone nonce: ten sam wynik
        self.assertEqual(len(self.regs(out, "d")), 3)

    def test_repeated_message_gets_proof(self):
        # Ponowienie po utraconym dowodzie (nowy pakiet, ta sama wiadomość: id, rewizja, zdarzenie): rozstrzygnięte
        # z dowodem bez drugiego zapisu, a stan zgłoszenia jak po jednej kopii.
        x = self.rid(1234)
        messages = [[1, 1, x, 1, 1, 1], [1, 2, x, 1, 4, 5], [1, 3, x, 1, 5, "Zadzwoń pod 112"]]
        once, r1, s1 = self.lifecycle(messages)
        twice, r2, s2 = self.lifecycle([m for m in messages for _ in range(2)])
        self.assertEqual([line.split()[1] for line in self.find(twice, "rx ")], ["1"] * 6)
        self.assertEqual(r2, r1)
        self.assertEqual(self.records(twice, "msg", "end"), self.records(once, "msg", "end"))
        self.assertEqual((s2["received"], s2["skipped"]), (6, s1["skipped"] + 2))

    def test_reply_read_failure_gives_no_proof(self):
        # Nieudany odczyt gniazda zgłoszenia przy odbiorze REPLY: bez dowodu i bez wpisu; ponowienie zapisuje wiadomość raz.
        x = self.rid(1234)
        reply = "in " + compact([1, 3, x, 0, 1, "test reply"])
        out = self.world([self.CONFIG, self.sub(self.request(x)), "readfail 1", reply, "reg a", "inbox a", "stats a", reply, "reg b",
                          "inbox b", "restart", "reg c", "inbox c"])
        self.assertEqual([line.split()[1] for line in self.find(out, "rx ")], ["0", "1"])   # raz bez dowodu, potem z dowodem
        self.assertEqual(self.records(out, "msg", "a"), [])
        self.assertEqual(self.stats(out, "a")["skipped"], 0)
        self.assertEqual([r["rhi"] for r in self.regs(out, "a").values()], [0])
        self.assertEqual([r["rhi"] for r in self.regs(out, "b").values()], [1])
        self.assertEqual(len(self.records(out, "msg", "b")), 1)
        self.assertEqual(len(self.records(out, "msg", "c")), 1)
        self.assertEqual([r["rhi"] for r in self.regs(out, "c").values()], [1])

    def test_own_proof_read_failure_at_every_read(self):
        # Odmowa każdego kolejnego odczytu rejestru na ścieżce REPLY i STATUS, osobno: bez dowodu, wpisu, zmiany liczników
        # i `skipped`; po ustąpieniu błędu dowód, jeden wpis, także po restarcie.
        x = self.rid(1234)
        for kind, message, counter in (("REPLY", [1, 3, x, 0, 1, "test reply"], "rhi"), ("STATUS", [1, 2, x, 0, 10, 3], "shi")):
            line = "in " + compact(message)
            for skip in range(8):
                with self.subTest(kind=kind, skip=skip):
                    out = self.world([self.CONFIG, self.sub(self.request(x)), f"readfail 1 {skip}", line, "reg a", "inbox a", "stats a",
                                      line, "reg b", "inbox b", "restart", "reg c", "inbox c"])
                    proofs = [l.split()[1] for l in self.find(out, "rx ")]
                    if proofs[0] == "1" and [r[counter] for r in self.regs(out, "a").values()] != [0]:
                        break   # odmowa poza ścieżką: pierwszy odbiór przeszedł bez odmowy
                    self.assertEqual(proofs, ["0", "1"])
                    self.assertEqual(self.records(out, "msg", "a"), [])
                    self.assertEqual(self.stats(out, "a")["skipped"], 0)
                    self.assertEqual([r[counter] for r in self.regs(out, "a").values()], [0])
                    for label in "bc":
                        self.assertEqual([r[counter] for r in self.regs(out, label).values()], [message[4]], label)
                    expected = 1 if kind == "REPLY" else 0
                    for label in "bc":
                        self.assertEqual(len(self.records(out, "msg", label)), expected, label)
            else:
                self.fail("odmowa nie wyszła poza ścieżkę " + kind)

    def test_submit_read_failure_takes_no_new_slot(self):
        # Powtórne `submit` po nieudanym odczycie: błąd dla laptopa, bez drugiego gniazda; po ustąpieniu błędu duplikat.
        request = self.sub(self.request(self.rid(1234)))
        out = self.world([self.CONFIG, request, "readfail 1", request, "reg a", request, "reg b", "restart", "reg c"])
        self.assertEqual([line.split()[1] for line in self.find(out, "sub ")], ["stored", "memory", "duplicate"])
        for label in "abc":
            self.assertEqual(len(self.regs(out, label)), 1, label)

    def test_find_request_marks_slot_corrupted_after_start(self):
        # Treść gniazda uszkodzona po starcie (nie błąd odczytu): pierwsze wyszukanie wyłącza gniazdo jak skan przy starcie
        # (diag corrupt), kolejne dają „brak”; stacja nie zwraca MEMORY w nieskończoność.
        request = self.sub(self.request(self.rid(1234)))
        register = 0x10000   # store::REGISTER_BASE, gniazda po 512 B
        out = self.world([self.CONFIG, request, f"flip {register + 40}", "diag", request, "diag", request, "diag", "restart", "diag"])
        self.assertEqual([line.split()[1] for line in self.find(out, "sub ")], ["stored", "stored", "duplicate"])
        self.assertEqual(["corrupt=%d" % n in line for line, n in zip(self.find(out, "diag "), (0, 1, 1, 1))], [True] * 4)

    def test_pause_test_read_failure(self):
        # Nieudany odczyt czekającego TEST-u: WSTRZYMAJ nie udaje, nic się nie zmienia; po ustąpieniu błędu anuluje TEST.
        out = self.world([self.CONFIG, "now 100", "stest 1", "reg a", "readfail 1", "pause 1", "diag", "reg b",
                          "pause 1", "reg c", "pause 0", "now 123", "poll", "restart", "poll", "reg d"])
        self.assertEqual(self.find(out, "pause "), ["pause 0 0", "pause 1 1", "pause 1 0"])
        self.assertIn("paused=0", self.find(out, "diag ")[0])
        self.assertEqual(self.regs(out, "b"), self.regs(out, "a"))   # rekord TEST bez zmian
        self.assertEqual([r["stage"] for r in self.regs(out, "c").values()], [4])
        self.assertEqual(self.find(out, "send "), [])                # po WZNÓW i po restarcie stary TEST nie jest nadany
        self.assertEqual([r["stage"] for r in self.regs(out, "d").values()], [4])

    def test_alarms_after_power_on(self):
        # oprogramowanie.md, "Czas": bez RTC czas wyłączenia jest nieznany, więc po włączeniu zasilania
        # próg alarmu zgłoszenia odliczanego sprzed włączenia jest przekroczony; [n] to dolne oszacowanie.
        x, y, z = self.rid(31), self.rid(32), self.rid(33)
        out = self.world([self.CONFIG, "now 1000", self.sub(self.request(x, urgency=0)), "now 1130", "restart", "alarm",
                          "poweron", "alarm", "ackalarm", "alarm", self.sub(self.request(y, urgency=2)), "now 1200", "alarm"])
        self.assertEqual(self.find(out, "alarm "), [
            "alarm none cause=0",                 # restart programowy (watchdog): czas wyłączenia ≤60 s, zwykły próg
            "alarm 1 0031 2 cause=1",             # włączenie: pilność 0 bez RECEIVED alarmuje od razu
            "alarm none cause=1",                 # potwierdzony OK; przyczyna trwa
            "alarm none cause=1"])                # nowe zgłoszenie po włączeniu: zwykły próg 15 min
        # brak_odczytu sprzed włączenia; nowa rewizja i odpowiedź odbiorcy po włączeniu.
        out = self.world([self.CONFIG, "now 1000", self.sub(self.request(x, urgency=2)), "in " + compact([1, 1, x, 0, 1, 1]),
                          self.sub(self.request(y, urgency=1)), self.sub(self.request(z, urgency=1)), "now 1100", "poweron",
                          "alarm", "ackalarm", "alarm", "ackalarm", "alarm", "ackalarm", "alarm",
                          self.sub(self.request(y, revision=1, urgency=2)), "alarm",
                          "in " + compact([1, 1, z, 0, 1, 1]), "alarm"])
        self.assertEqual(self.find(out, "alarm ")[:4], [
            "alarm 2 0031 1 cause=1", "alarm 1 0032 1 cause=1", "alarm 1 0033 1 cause=1", "alarm none cause=1"])
        self.assertEqual(self.find(out, "alarm ")[4:], [
            "alarm 1 0032 1 cause=1",             # nowa rewizja y: niepotwierdzona rewizja sprzed włączenia zostaje
            "alarm 1 0032 1 cause=1"])            # RECEIVED z po włączeniu: z bez alarmu, y nadal
        # TEST pomijany: po włączeniu stacja proponuje nowy.
        out = self.world([self.CONFIG, "now 100", "stest 1", "poll", "now 200", "poweron", "alarm"])
        self.assertEqual(self.find(out, "alarm "), ["alarm none cause=0"])

    # --- protokół USB "usb":2 --------------------------------------------------

    @staticmethod
    def replies(out):
        return [json.loads(line[3:]) for line in out if line.startswith("<- ")]

    class Lines:
        """USB lines with an increasing `seq`."""

        def __init__(self):
            self.seq = 0

        def __call__(self, type_, **fields):
            self.seq += 1
            return "usb " + json.dumps({"usb": 2, "seq": self.seq, "type": type_, **fields}, ensure_ascii=False)

    def usb_session(self, steps):
        """Run USB steps: a callable gets the line builder, "XFER" runs the script so far and takes the `xfer` id from
        the last `ok` (the harness generator is deterministic), ("PART", offset, data) and "COMMIT" use that id."""
        script, u = [], self.Lines()
        xfer = None
        for step in steps:
            if callable(step):
                step = step(u)
            if isinstance(step, tuple) and step[0] == "PART":
                script.append(u("xfer_part", xfer=xfer, offset=step[1], data=step[2]))
            elif step == "COMMIT":
                script.append(u("xfer_commit", xfer=xfer))
            elif step == "connect":
                u.seq = 0   # nowa sesja zaczyna `seq` od 1
                script.append(step)
            elif step == "XFER":
                xfer = [r for r in self.replies(self.world(script)) if r["type"] == "ok" and "xfer" in r][-1]["xfer"]
            else:
                script.append(step)
        return self.world(script), u

    def test_usb_reports_durable_migration_barrier(self):
        replies = self.replies(self.world([
            "migration export", "connect",
            'usb {"usb":2,"seq":1,"type":"status"}',
            'usb {"usb":2,"seq":2,"type":"sync","epoch":"","cursor":0}',
            'usb {"usb":2,"seq":3,"type":"xfer_begin","op":"configure","size":1,"sha256":"00"}',
        ]))
        self.assertEqual(replies[0]["migration"], "export")
        self.assertEqual(replies[1]["migration"], "export")
        self.assertEqual(replies[1]["mid"], "00112233445566778899aabbccddeeff")
        self.assertEqual([(reply["reason"], reply["detail"]) for reply in replies[2:]],
                         [("migration", "active"), ("migration", "active")])

    def test_usb_migration_receive_key_and_status_are_idempotent(self):
        replies = self.replies(self.world([
            "connect",
            'usb {"usb":2,"seq":1,"type":"migrate","step":"receive_key"}',
            'usb {"usb":2,"seq":2,"type":"migrate","step":"receive_key"}',
            'usb {"usb":2,"seq":3,"type":"migrate","step":"status"}',
        ]))
        self.assertEqual(replies[1]["mid"], "00112233445566778899aabbccddeeff")
        self.assertEqual(replies[1]["key"], bytes(range(32)).hex())
        self.assertEqual(replies[1]["fingerprint"], bytes(range(32, 40)).hex())
        self.assertEqual((replies[2]["mid"], replies[2]["key"]), (replies[1]["mid"], replies[1]["key"]))
        self.assertEqual((replies[3]["migration"], replies[3]["mid"]), ("receiving", replies[1]["mid"]))

    def test_usb_imported_target_exposes_resumable_public_key_and_confirmation(self):
        replies = self.replies(self.world(["migration imported", "connect",
            'usb {"usb":2,"seq":1,"type":"migrate","step":"status"}',
            'usb {"usb":2,"seq":2,"type":"migrate","step":"receive_key"}']))
        self.assertEqual(replies[1]["confirm"], f"{0xaaaa:064x}")
        self.assertEqual(replies[2]["key"], bytes(range(32)).hex())

    def test_usb_export_requires_button_and_resumes_with_same_transfer_data(self):
        mid = "00112233445566778899aabbccddeeff"
        key = (b"\x01" * 32).hex()
        u = self.Lines()
        begin = u("xfer_begin", op="export", mid=mid, target_key=key)
        out = self.world(["H", self.CONFIG, "connect", begin, "K BACK 0", "upoll", begin.replace('"seq": 1', '"seq": 2'),
                          "K OK 0", "upoll"])
        replies = self.replies(out)
        self.assertEqual([r["type"] for r in replies], ["hello", "pending", "rejected", "pending", "ok"])
        self.assertEqual(replies[2]["reason"], "not_confirmed")
        self.assertEqual((replies[4]["size"], replies[4]["sha256"]), (270437, "5a" * 32))
        self.assertIn("ask 5", out)
        xfer = replies[4]["xfer"]
        resumed_out, _ = self.usb_session(["H", self.CONFIG, "migration export", "connect",
            lambda lines: lines("xfer_begin", op="export", mid=mid, target_key=key), "XFER",
            lambda lines: lines("xfer_read", xfer=xfer, offset=0, length=4)])
        resumed = self.replies(resumed_out)
        self.assertEqual(resumed[1]["sha256"], "5a" * 32)
        self.assertEqual((resumed[2]["type"], base64.b64decode(resumed[2]["data"])), ("data", bytes(range(4))))

    def test_usb_closes_export_reader_when_source_retires(self):
        mid = "00112233445566778899aabbccddeeff"
        u = self.Lines()
        first = ["migration export", "connect", u("xfer_begin", op="export", mid=mid, target_key="01" * 32)]
        xfer = self.replies(self.world(first))[1]["xfer"]
        out = self.world(first + ["migration retired", "upoll", u("xfer_read", xfer=xfer, offset=0, length=4)])
        replies = self.replies(out)
        self.assertEqual(replies[1]["type"], "ok")
        self.assertEqual((replies[-1]["type"], replies[-1]["reason"]), ("rejected", "invalid"))

    def test_usb_import_accepts_ordered_parts_and_rejects_replay_change(self):
        mid = "00112233445566778899aabbccddeeff"
        part = base64.b64encode(b"first part").decode()
        changed = base64.b64encode(b"other part").decode()
        out, _ = self.usb_session(["migration receiving", "connect",
            lambda u: u("xfer_begin", op="import", size=270437, sha256="aa" * 32, mid=mid), "XFER",
            ("PART", 0, part), ("PART", 0, part), ("PART", 0, changed),
            lambda u: u("xfer_begin", op="configure", size=1, sha256="00" * 32)])
        replies = self.replies(out)
        self.assertEqual([r["type"] for r in replies], ["hello", "ok", "ok", "ok", "rejected", "rejected"])
        self.assertEqual((replies[2]["next"], replies[3]["next"]), (10, 10))
        self.assertEqual([(r["reason"], r.get("detail")) for r in replies[-2:]],
                         [("migration", "part"), ("migration", "active")])

    def test_usb_migration_retire_and_activate_verify_confirmation(self):
        mid = "00112233445566778899aabbccddeeff"
        u = self.Lines()
        source = self.replies(self.world(["migration export", "connect",
            u("migrate", step="retire", mid=mid, confirm="00" * 32),
            u("migrate", step="retire", mid=mid, confirm="aa" * 32),
            u("migrate", step="retire", mid=mid, confirm="aa" * 32)]))
        self.assertEqual([(r["type"], r.get("reason")) for r in source[1:]],
                         [("rejected", "signature"), ("ok", None), ("ok", None)])
        self.assertEqual(source[2]["confirm"], "bb" * 32)
        target = self.replies(self.world(["migration imported", "connect",
            'usb {"usb":2,"seq":1,"type":"migrate","step":"activate","mid":"' + mid + '","confirm":"' + "00" * 32 + '"}',
            'usb {"usb":2,"seq":2,"type":"migrate","step":"activate","mid":"' + mid + '","confirm":"' + "bb" * 32 + '"}',
            'usb {"usb":2,"seq":3,"type":"migrate","step":"activate","mid":"' + mid + '","confirm":"' + "bb" * 32 + '"}']))
        self.assertEqual([(r["type"], r.get("reason"), r.get("duplicate")) for r in target[1:]],
                         [("rejected", "signature", None), ("ok", None, False), ("ok", None, True)])

    def test_usb_abort_imported_target_requires_button_before_source_recovers(self):
        mid = "00112233445566778899aabbccddeeff"
        eph = "01" * 32
        u = self.Lines()
        target = self.replies(self.world(["migration imported", "connect",
            u("migrate", step="abort", mid=mid, eph=eph), "K BACK 0", "upoll",
            u("migrate", step="abort", mid=mid, eph=eph), "K OK 0", "upoll"]))
        self.assertEqual([(r["type"], r.get("reason")) for r in target[1:]],
                         [("pending", None), ("rejected", "not_confirmed"), ("pending", None), ("ok", None)])
        self.assertEqual(target[-1]["confirm"], "cc" * 32)
        source = self.replies(self.world(["migration export", "connect",
            'usb {"usb":2,"seq":1,"type":"migrate","step":"abort","mid":"' + mid + '","confirm":"' + "cc" * 32 + '"}']))
        self.assertEqual((source[-1]["type"], source[-1]["duplicate"]), ("ok", False))

    def test_usb_forced_recovery_is_rejected(self):
        mid = "00112233445566778899aabbccddeeff"
        u = self.Lines()
        target = self.replies(self.world(["migration imported", "connect",
            u("migrate", step="activate", mid=mid, forced=True, confirm="bb" * 32),
            u("migrate", step="activate", mid=mid, forced=True)]))
        self.assertEqual([(r["type"], r.get("reason")) for r in target[1:]],
                         [("rejected", "migration"), ("rejected", "migration")])
        source = self.replies(self.world(["migration export", "connect",
            'usb {"usb":2,"seq":1,"type":"migrate","step":"abort","mid":"' + mid + '","forced":true}']))
        self.assertEqual([(r["type"], r.get("reason")) for r in source[1:]],
                         [("rejected", "migration")])

    def test_usb_hello_seq_fields_and_rejections(self):
        def line(seq, type_, usb=2, **fields):
            return "usb " + json.dumps({"usb": usb, "seq": seq, "type": type_, **fields})
        script = ["now 50", "connect", line(1, "status"), line(5, "status"), line(6, "status"), line(7, "status", colour=1),
                  line(8, "fly"), line(9, "cancel", id=5),
                  line(10, "status", usb=1),   # inna wersja kontraktu: odmowa i ponowne hello, numer nie przepada
                  "usb nonsense", "usb " + json.dumps({"usb": 2, "type": "status"}), "prep 0", line(10, "card"), "usbraw 1500",
                  line(11, "export"), "prep 1", line(12, "migrate"), line(13, "card")]
        r = self.replies(self.world(script))
        hello = r[0]
        self.assertEqual(hello["type"], "hello")
        self.assertEqual(set(hello), {"usb", "seq", "type", "boot", "contracts", "name", "lxmf", "fw", "role", "prep", "configured",
                                      "epoch", "head", "min", "migration"})
        self.assertEqual((hello["usb"], hello["seq"], hello["contracts"], hello["role"], hello["configured"], hello["lxmf"]),
                         (2, 1, [2], "stacja", False, ""))
        self.assertEqual((len(hello["boot"]), len(hello["epoch"]), hello["head"], hello["min"]), (16, 16, 0, 1))
        status = r[1]
        self.assertEqual((status["type"], status["re"], status["configured"], status["uptime"], status["register"],
                          status["receiver"], status["last_contact"], status["fram_format"]),
                         ("status", 1, False, 1050, 0, "main", None, 2))
        self.assertEqual((status["silence"], status["silence_source"], status["exception_id"], status["exception_revision"], status["power"]),
                         (False, None, None, None, {"source": "12v"}))
        rejected = [(x.get("re"), x["reason"], x.get("detail")) for x in r[2:] if x["type"] == "rejected"]
        self.assertEqual(rejected, [
            (5, "seq", None),                           # przeskok numeru; dalej od numeru laptopa
            (7, "invalid", "colour"), (8, "unknown_type", None), (9, "invalid", "id"), (10, "contract", None),
            (None, "invalid", "json"), (None, "seq", None), (10, "seq", None), (None, "too_long", None),
            (11, "unknown_type", None),                 # `export` to `op` transferu, nie polecenie
            (12, "invalid", "step")])
        # Karta przed pierwszą konfiguracją: klucze stacji do planu sieci są potrzebne przed configure.
        card = next(x for x in r if x["type"] == "card" and x.get("re") == 13)
        self.assertEqual((len(card["key"]), card["address"], "net_id" in card), (128, [], False))
        self.assertEqual([x["type"] for x in r].count("hello"), 2)
        self.assertEqual([x["type"] for x in r][3], "status")   # po odmowie `seq` liczy się dalej od numeru laptopa
        self.assertEqual([x["seq"] for x in r], list(range(1, len(r) + 1)))

    def test_usb_configure_transfer_config_get_and_role(self):
        doc = station_doc(addresses=["Szkoła A", "Hala B"], phrases=[["osoba na wózku", "людина на візку", "wheelchair user"]])
        data = json.dumps(doc, ensure_ascii=False).encode()
        sha = hashlib.sha256(data).hexdigest()
        parts = [base64.b64encode(data[o:o + 300]).decode() for o in range(0, len(data), 300)]
        self.assertGreaterEqual(len(parts), 3)
        steps = ["connect", lambda u: u("xfer_begin", op="configure", size=len(data), sha256=sha), "XFER",
                 ("PART", 0, parts[0]), ("PART", 0, parts[0]),                      # powtórzona część z tą samą treścią
                 ("PART", 0, base64.b64encode(b"x" * 300).decode()),               # ta sama część z inną treścią
                 ("PART", 600, parts[2]),                                           # przeskok przesunięcia
                 lambda u: u("xfer_commit", xfer="00000000")]
        steps += [("PART", 300 * i, p) for i, p in enumerate(parts) if i] + ["COMMIT", lambda u: u("xfer_begin", op="config_get"),
                                                                              "XFER"]
        out, _ = self.usb_session(steps)
        get = self.replies(out)[-1]
        self.assertEqual((get["type"], get["size"], get["sha256"]), ("ok", len(data), sha))
        # Odczyt w częściach po 512 B (identyfikator transferu deterministyczny w programie testowym).
        reads = [lambda u, o=o: u("xfer_read", xfer=get["xfer"], offset=o, length=min(512, len(data) - o)) for o in range(0, len(data), 512)]
        out, _ = self.usb_session(steps + reads + [lambda u: u("xfer_read", xfer=get["xfer"], offset=0, length=513),
                                                   lambda u: u("xfer_commit", xfer=get["xfer"]), lambda u: u("status"),
                                                   "prep 0", lambda u: u("card"), "prep 1", lambda u: u("card"), "connect"])
        r = self.replies(out)
        kinds = [(x["type"], x.get("reason"), x.get("detail")) for x in r]
        self.assertEqual(kinds[:7], [("hello", None, None), ("ok", None, None), ("ok", None, None), ("ok", None, None),
                                     ("rejected", "invalid", "data"), ("rejected", "invalid", "offset"), ("rejected", "invalid", "xfer")])
        self.assertEqual((r[1]["max_part"], r[2]["next"], r[3]["next"]), (512, 300, 300))
        commit = [x for x in r if x["type"] == "ok" and "config_seq" in x][0]
        self.assertEqual((commit["config_seq"], commit["worst_request"]),
                         (1, max(check_button_configuration(a, ("osoba na wózku",)) for a in doc["addresses"])))
        self.assertIn("config changed 0", out)
        datas = [x for x in r if x["type"] == "data"]
        self.assertEqual(b"".join(base64.b64decode(x["data"]) for x in datas), data)   # config_get: ten sam dokument
        tail = r[-6:]
        self.assertEqual([(x["type"], x.get("reason")) for x in tail],
                         [("rejected", "size"), ("ok", None), ("status", None), ("rejected", "prep_required"), ("card", None), ("hello", None)])
        self.assertEqual((tail[2]["configured"], tail[2]["config_seq"], tail[2]["role"]), (True, 1, "stacja"))
        key = bytes(0x40 + i for i in range(64))
        fp = hashlib.sha256(key).hexdigest()[:16]
        self.assertEqual((tail[4]["key"], tail[4]["lxmf"], tail[4]["address"], tail[4]["fingerprint"]),
                         (key.hex(), destination(key, "lxmf.delivery").hex(), ["Szkoła A", "Hala B"],
                          " ".join(fp[i:i + 4] for i in range(0, 16, 4))))
        self.assertEqual((tail[5]["configured"], tail[5]["lxmf"]), (True, destination(key, "lxmf.delivery").hex()))
        # Skrót niezgodny z dokumentem: `hash`; dokument niepoprawny: `invalid` z nazwą pola.
        bad = json.dumps(station_doc(addresses=["x"], colour=1)).encode()
        steps = ["connect", lambda u: u("xfer_begin", op="configure", size=len(data), sha256="00" * 32), "XFER"] + \
                [("PART", 300 * i, p) for i, p in enumerate(parts)] + ["COMMIT"] + \
                [lambda u: u("xfer_begin", op="configure", size=len(bad), sha256=hashlib.sha256(bad).hexdigest()), "XFER",
                 *[("PART", o, base64.b64encode(bad[o:o + 300]).decode()) for o in range(0, len(bad), 300)], "COMMIT",
                 lambda u: u("xfer_begin", op="configure", size=8000, sha256="00" * 32),
                 lambda u: u("xfer_begin", op="import", size=270437, sha256="00" * 32,
                             mid="00" * 16), lambda u: u("xfer_begin", op="config_get")]
        out, _ = self.usb_session(steps)
        rejected = [(x["reason"], x.get("detail")) for x in self.replies(out) if x["type"] == "rejected"]
        self.assertEqual(rejected, [("hash", None), ("invalid", "colour"), ("size", None), ("migration", "phase"), ("not_configured", None)])
        # Konfiguracja węzła stanowiska: polecenia stacji schronienia dają `role`.
        node = json.dumps(node_doc()).encode()
        steps = ["connect", lambda u: u("xfer_begin", op="configure", size=len(node), sha256=hashlib.sha256(node).hexdigest()), "XFER",
                 ("PART", 0, base64.b64encode(node).decode()), "COMMIT", "connect",
                 lambda u: u("submit", id=self.rid(5), revision=0, sa1=self.request(self.rid(5))),
                 lambda u: u("test", nonce="00" * 8), lambda u: u("status")]
        out, _ = self.usb_session(steps)
        r = self.replies(out)
        self.assertIn("config changed 1", out)
        self.assertEqual((r[-4]["type"], r[-4]["role"]), ("hello", "wezel"))
        self.assertEqual([(x["type"], x.get("reason")) for x in r[-3:]], [("rejected", "role"), ("rejected", "role"), ("status", None)])
        self.assertEqual(r[-1]["role"], "wezel")

    def test_usb_submit_cancel_test_and_rejections(self):
        u = self.Lines()
        x, y, z, w = self.rid(1234), self.rid(2345), self.rid(3456), self.rid(4567)
        req = self.request(x, text="osoba na wózku")
        script = [self.CONFIG, "connect", u("submit", id=x, revision=0, sa1=req), u("submit", id=x, revision=0, sa1=req),
                  u("submit", id=x, revision=0, sa1=self.request(x, people=9)),        # ta sama rewizja, inna treść
                  u("submit", id=x, revision=1, sa1=req),                              # revision niezgodne z SA1
                  u("submit", id=y, revision=0, sa1=self.request(x)),                  # id niezgodne z SA1
                  u("submit", id=x, revision=0, sa1=[1, 2, x, 0, 2, 2]),               # STATUS nie jest poleceniem stacji
                  u("submit", id="%04x" % 1234 + "f" * 28, revision=0, sa1=self.request("%04x" % 1234 + "f" * 28)),
                  u("submit", id=y, revision=0, sa1=self.request(y)), "poll",
                  u("cancel", id=y), u("submit", id=w, revision=0, sa1=self.request(w)), u("cancel", id=w), u("cancel", id=w),
                  u("submit", id=w, revision=1, sa1=self.request(w, 1)), u("cancel", id=z), u("cancel", id="zz"),
                  u("test", nonce="0102030405060708"), u("test", nonce="0102030405060708"), u("test", nonce="0102"),
                  u("submit", id=x, revision=1, sa1=self.request(x, 1, people=3)), u("submit", id=x, revision=0, sa1=req)]
        out = self.world(script)
        r = self.replies(out)[1:]
        kinds = [(x_["type"], x_.get("reason"), x_.get("detail")) for x_ in r]
        self.assertEqual(kinds, [
            ("stored", None, None), ("stored", None, None), ("rejected", "conflict", None), ("rejected", "invalid", "revision"),
            ("rejected", "invalid", "id"), ("rejected", "invalid", "sa1"), ("rejected", "numer_zajety", None), ("stored", None, None),
            ("rejected", "too_late", None),                       # po `nadane` tylko POTRZEBA USTAŁA
            ("stored", None, None), ("ok", None, None), ("ok", None, None), ("rejected", "closed", None),
            ("rejected", "invalid", "id"), ("rejected", "invalid", "id"),
            ("stored", None, None), ("stored", None, None), ("rejected", "invalid", "nonce"),
            ("stored", None, None), ("rejected", "stale", None)])
        self.assertEqual((r[0]["id"], r[0]["revision"], r[0]["number"], r[0]["duplicate"]), (x, 0, "1234", False))
        self.assertTrue(r[1]["duplicate"])
        # nonce: jeden TEST; krótki numer już w pierwszej odpowiedzi (ponowienie liczy go z id).
        self.assertEqual((r[15]["id"], r[15]["number"]), (r[16]["id"], r[16]["number"]))
        self.assertIn("log usb submit", out)

    def test_usb_power_event(self):
        # usb-protocol.md, zdarzenie `power`: źródło, napięcia i alarm energii przy zmianie źródła albo alarmu (main.cpp
        # po pomiarze, power.h). Wpis pierścienia 24 B niesie źródło i kod alarmu w `a`, napięcia w `value`.
        u = self.Lines()
        epoch = self.replies(self.world(["connect"]))[0]["epoch"]
        out = self.world([self.CONFIG, "powerev 1 0 5900 9800", "powerev 1 1 4380 9700", "powerev 0 1 4390 13200",
                          "powerev 0 3 0 65535", "connect", u("sync", boot="b", epoch=epoch, cursor=0), "ms 1000", "upoll"])
        self.assertEqual(self.find(out, "powerev "), ["powerev 1"] * 4)
        events = [e for e in self.replies(out) if e["type"] == "event" and e["kind"] == "power"]
        self.assertEqual([(e["source"], e["mv_aa"], e["mv_12v"], e["alarm"]) for e in events],
                         [("aa", 5900, 9800, "none"), ("aa", 4380, 9700, "wymien_ogniwa"), ("12v", 4390, 13200, "wymien_ogniwa"),
                          ("12v", 0, 65535, "za_wysokie_12v")])

    def test_usb_sync_events_window_resend_and_snapshot(self):
        x = self.rid(1234)
        u = self.Lines()
        epoch = self.replies(self.world(["connect"]))[0]["epoch"]   # epoka z `hello` (generator programu testowego)
        script = [self.CONFIG, "sevents 11", "connect",
                  u("sync", boot="b", epoch="00" * 8, cursor=0), u("sync", boot="b", epoch=epoch, cursor=99),
                  u("sync", boot="b", epoch=epoch, cursor=0), "ms 1000", "upoll", "ms 3000", "upoll", "ms 6000", "upoll",
                  u("ack", epoch=epoch, cursor=8), "upoll", u("ack", epoch=epoch, cursor=12), "upoll",
                  self.sub(self.request(x)), "upoll", "ms 7000", u("snapshot", epoch=epoch), u("snapshot", epoch="00" * 8),
                  "sevents 300", u("sync", boot="b", epoch=epoch, cursor=5)]
        out = self.world(script)
        r = self.replies(out)[1:]
        self.assertEqual((r[0]["type"], r[0]["reason"]), ("snap_required", "epoch"))
        self.assertEqual((r[1]["type"], r[1]["reason"], r[1]["head"]), ("snap_required", "ahead", 12))
        self.assertEqual((r[2]["type"], r[2]["from"], r[2]["head"]), ("sync_ok", 1, 12))
        events = [x_ for x_ in r if x_["type"] == "event"]
        # Okno 8 zdarzeń bez ack, ponowienie od cursor + 1 po 5 s, po ack dalsze.
        self.assertEqual([e["ev"] for e in events[:16]], list(range(1, 9)) + list(range(1, 9)))
        self.assertEqual([e["ev"] for e in events[16:20]], [9, 10, 11, 12])
        self.assertEqual(events[0]["kind"], "station")
        self.assertEqual((events[0]["what"], events[19]["what"], events[19]["detail"]), ("config", "prep", 10))
        own = events[20]
        self.assertEqual((own["ev"], own["kind"], own["id"], own["origin"], own["sa1"]), (13, "own", x, "usb", self.request(x)))
        snap = [x_ for x_ in r if x_["type"] in ("snap_begin", "snap", "snap_end")]
        self.assertEqual([s["type"] for s in snap[:3]], ["snap_begin", "snap", "snap_end"])
        self.assertEqual((snap[0]["count"], snap[0]["head"], snap[1]["item"], snap[1]["id"], snap[1]["stage"], snap[1]["number"]),
                         (1, 13, "request", x, "stored", "1234"))
        self.assertEqual(len(snap), 3)
        self.assertEqual([(x_["reason"], x_.get("detail")) for x_ in r if x_["type"] == "rejected"], [("invalid", "epoch")])
        last = r[-1]
        self.assertEqual((last["type"], last["reason"], last["min"]), ("snap_required", "gap", 313 - 256 + 1))

    def test_usb_event_stream_after_late_ack_and_lost_sync(self):
        # Zbiorczy `ack` po rozpoczętym ponowieniu: wysyłka idzie dalej od cursor + 1 (wcześniej stawała
        # do następnego `sync`). Pierścień nadpisany przed wysłaniem: `snap_required` bez `re`.
        u = self.Lines()
        epoch = self.replies(self.world(["connect"]))[0]["epoch"]
        subs = [self.sub(self.request(self.rid(3000 + i), text="x" * 80)) for i in range(10)]
        script = [self.CONFIG] + subs + ["connect", u("sync", boot="b", epoch=epoch, cursor=0), "ms 1000"] + ["upoll"] * 8
        script += ["ms 7000", "stall 1", "upoll", "stall 0", u("ack", epoch=epoch, cursor=8)]
        for ms in range(8000, 12000, 1000): script += [f"ms {ms}", "upoll"]
        events = [x_["ev"] for x_ in self.replies(self.world(script)) if x_["type"] == "event"]
        head = events[:8]
        self.assertEqual(head, list(range(1, 9)))
        self.assertIn(max(head) + 1, events[8:])   # po `ack` 8 kolejne zdarzenia wychodzą
        u = self.Lines()
        script = [self.CONFIG, "connect", u("sync", boot="b", epoch=epoch, cursor=0), "ms 1000", "upoll", "sevents 300", "ms 7000", "upoll",
                  "ms 8000", "upoll"]
        lost = [x_ for x_ in self.replies(self.world(script)) if x_["type"] == "snap_required"]
        self.assertEqual(len(lost), 1)
        self.assertEqual((lost[0]["reason"], "re" in lost[0], lost[0]["epoch"]), ("gap", False, epoch))

    def test_usb_test_paused_and_mark_read_retry(self):
        u = self.Lines()
        # TEST z laptopa przy WSTRZYMAJ: odmowa jak z menu, a nie `stored` bez nadania.
        epoch = self.replies(self.world([self.CONFIG, "connect"]))[0]["epoch"]
        out = self.world([self.CONFIG, "now 100", "pause 1", "connect", u("test", nonce="0102030405060708"), u("mark_read", epoch=epoch, msg=1),
                          u("mark_read", epoch=epoch, msg=9999)])
        r = self.replies(out)[1:]
        self.assertEqual((r[0]["type"], r[0]["reason"], r[0]["detail"]), ("rejected", "invalid", "paused"))
        # Numer nadany, ale bez wiadomości w skrzynce (wypadła albo to inne zdarzenie): `ok` dla ponowienia.
        self.assertEqual(r[1]["type"], "ok")
        self.assertEqual((r[2]["type"], r[2]["reason"]), ("rejected", "invalid"))

    def test_usb_mark_read_checks_epoch(self):
        u = self.Lines()
        epoch = self.replies(self.world([self.CONFIG, "connect"]))[0]["epoch"]
        other = "0" * 16 if epoch != "0" * 16 else "1" * 16
        out = self.world([self.CONFIG, "connect", u("mark_read", epoch=other, msg=1), u("mark_read", epoch="zz", msg=1), u("mark_read", msg=1)])
        r = self.replies(out)[1:]
        self.assertEqual((r[0]["type"], r[0]["reason"]), ("rejected", "stale"))
        self.assertEqual((r[1]["type"], r[1]["reason"], r[1]["detail"]), ("rejected", "invalid", "epoch"))
        self.assertEqual((r[2]["type"], r[2]["reason"], r[2]["detail"]), ("rejected", "invalid", "epoch"))

    def test_usb_sync_without_boot(self):
        u = self.Lines()
        out = self.world([self.CONFIG, "connect", u("sync", epoch="", cursor=0)])
        self.assertEqual(self.replies(out)[1]["type"], "snap_required")

    def test_test_revision_before_sending_does_not_alarm(self):
        # Nowa rewizja TEST po nadaniu poprzedniej: alarm liczy się od nadania nowej, nie od czasu 0.
        x = self.rid(77)
        test = lambda revision: [1, 5, x, revision, 9, 1, "Szkoła", "test", 0]
        out = self.world([self.CONFIG, "now 5000", self.sub(test(0)), "poll", "now 5010", self.sub(test(1)), "alarm"])
        self.assertEqual(self.find(out, "alarm "), ["alarm none cause=0"])

    def test_usb_output_queue_with_stalled_laptop(self):
        # Laptop przestaje czytać w trakcie migawki: kolejka ma najwyżej jeden pełny wiersz, wejście czeka,
        # nic nie przepada; po wznowieniu odczytu migawka kończy się pełna. Zdarzenie w trakcie: `stale`.
        u = self.Lines()
        epoch = self.replies(self.world(["connect"]))[0]["epoch"]
        subs = [self.sub(self.request(self.rid(2000 + i))) for i in range(30)]
        out = self.world([self.CONFIG] + subs + ["connect", "stall 1", u("snapshot", epoch=epoch), "upoll", "upoll", "queue",
                                                 "stall 0", "queue"])
        snap = [x_ for x_ in self.replies(out) if x_["type"] in ("snap_begin", "snap", "snap_end")]
        self.assertEqual([s_["type"] for s_ in snap], ["snap_begin"] + ["snap"] * 30 + ["snap_end"])
        self.assertEqual(snap[0]["count"], 30)
        queues = self.find(out, "queue ")
        self.assertTrue(queues[0].startswith("queue accepts=0 snapshot=1 dropped=0"), queues[0])
        self.assertTrue(0 < int(queues[0].split("first=")[1]) <= 1025)
        self.assertTrue(queues[1].startswith("queue accepts=1 snapshot=0 dropped=0"), queues[1])
        u = self.Lines()
        out = self.world([self.CONFIG] + subs + ["connect", "stall 1", u("snapshot", epoch=epoch), "sevents 1", "stall 0", "upoll"])
        r = [x_ for x_ in self.replies(out) if x_["type"] in ("snap_begin", "snap", "snap_end", "rejected")]
        self.assertEqual((r[0]["type"], r[-1]["type"], r[-1]["reason"], r[-1]["re"]), ("snap_begin", "rejected", "stale", r[0]["re"]))
        self.assertNotIn("snap_end", [x_["type"] for x_ in r])
        # Odczyt wiadomości na ekranie nie daje zdarzenia, a też zmienia stan: migawka z wiadomością 2
        # nieprzeczytaną nie może skończyć się wiadomością 10 przeczytaną (stan, którego nie było).
        u = self.Lines()
        messages = ["in " + compact([1, 4, self.rid(80), 7, "Komunikat"]), "sevents 7", "in " + compact([1, 4, self.rid(81), 8, "Komunikat 2"])]
        out = self.world([self.CONFIG] + messages + ["inbox a", "connect", "stall 1", u("snapshot", epoch=epoch), "upoll", "markread 2",
                                                     "markread 10", "stall 0", "upoll"])
        self.assertEqual(sorted(int(line.split("msg=")[1].split()[0]) for line in self.find(out, "msg a ")), [2, 10])
        self.assertEqual(self.find(out, "markread "), ["markread 1", "markread 1"])
        r = [x_ for x_ in self.replies(out) if x_["type"] in ("snap_begin", "snap", "snap_end", "rejected")]
        self.assertEqual((r[0]["type"], r[-1]["type"], r[-1]["reason"]), ("snap_begin", "rejected", "stale"))

    def test_usb_confirmation_decided_while_laptop_does_not_read(self):
        # Laptop przestaje czytać; `pending` i długi `status` zostawiają mniej niż PENDING_RESERVE: OK i limit
        # 30 s i tak zamykają pytanie na ekranie, a operacja i odpowiedź czekają na miejsce w kolejce.
        for answer, expected in ((["K OK 0"], ("ok", None)), (["ms 30000"], ("rejected", "not_confirmed"))):
            u = self.Lines()
            script = ["H", self.CONFIG, "diagpad 170", "connect", "stall 1", u("silence", on=True), u("status"), *answer, "upoll",
                      "upoll", "queue", "stall 0", "upoll", "queue"]
            out = self.world(script)
            queues = self.find(out, "queue ")
            self.assertIn("ask end", out[:out.index(queues[0])])   # pytanie zamknięte, laptop dalej nie czyta
            self.assertEqual(out.count("ask end"), 1)
            kinds = [(x_["type"], x_.get("reason")) for x_ in self.replies(out)[1:]]
            self.assertEqual(kinds, [("pending", None), ("status", None), expected])

    def test_usb_confirmed_commands_silence_close_destroy(self):
        u = self.Lines()
        epoch = self.replies(self.world(["connect"]))[0]["epoch"]
        x = self.rid(1234)
        # Zgłoszenie x przed poleceniami: wyjątek ciszy dotyczy tylko wpisu rejestru.
        script = ["H", self.CONFIG, self.sub(self.request(x)), "connect", u("silence", on=True), u("status"), u("cancel", id=x), "R", "K OK 0", "upoll", "R",
                  u("silence", on=True), u("silence", on=False), "K BACK 0", "upoll",
                  u("silence", on=True, exception_id=x), "ms 29999", "upoll", "ms 30000", "upoll",
                  "switch 1", u("silence", on=False), u("silence", on=True, exception_id=x), "switch 0",
                  u("silence", on=True, exception_id=self.rid(999)), "ms 31000", u("close", epoch=epoch, head=1), "K OK 0", "upoll",
                  "sevents 1", u("close", epoch=epoch, head=3), "K OK 0", "upoll", u("close", epoch=epoch, head=3),
                  u("destroy"), "K OK 0", "upoll", "diag"]
        out = self.world(script)
        r = self.replies(out)[1:]
        kinds = [(x_["type"], x_.get("reason")) for x_ in r]
        self.assertEqual(kinds, [
            ("pending", None), ("status", None), ("rejected", "busy"), ("ok", None),     # OK na ekranie stacji
            ("ok", None),                                      # ponowienie: stan docelowy już jest, bez pytania
            ("pending", None), ("rejected", "not_confirmed"),                             # WSTECZ
            ("pending", None), ("rejected", "not_confirmed"),                             # brak odpowiedzi przez 30 s
            ("rejected", "silence_switch"), ("rejected", "silence_switch"),
            ("rejected", "invalid"),                           # wyjątek dla id spoza rejestru
            ("pending", None), ("rejected", "stale"),          # po head 1 jest `own` (`radio` nie blokuje)
            ("pending", None), ("ok", None), ("ok", None), ("pending", None), ("ok", None)])
        self.assertEqual(r[0]["confirm_s"], 30)
        self.assertEqual((r[3]["silence"], r[3]["silence_source"]), (True, "panel"))
        self.assertEqual(r[4]["silence"], True)
        close = r[15]
        self.assertEqual(close["duplicate"], False)
        self.assertNotEqual(close["epoch"], epoch)
        # Powtórzone `close`: ten sam wynik, także gdy po head 3 przyszło zdarzenie nieblokujące (`station` 4).
        self.assertEqual((r[16]["duplicate"], r[16]["epoch"]), (True, close["epoch"]))
        self.assertIn("ask 0", out)
        screens = [line for line in out if line.startswith("screen ")]
        self.assertEqual(screens[0].split()[1], "confirm")
        self.assertNotEqual(screens[1].split()[1], "confirm")
        self.assertIn("destroyed 1", out)
        self.assertIn("requests=0", self.find(out, "diag ")[0])

    def test_usb_radio_events_keep_their_exception(self):
        # Zdarzenie `radio` podaje wyjątek z chwili zdarzenia: po wyłączeniu ciszy (meta bez wyjątku)
        # i po zwolnieniu wpisu (id z pamięci zwolnionych wpisów).
        u = self.Lines()
        epoch = self.replies(self.world(["connect"]))[0]["epoch"]
        x = self.rid(1234)
        script = ["H", self.CONFIG, self.sub(self.request(x)), "connect", u("silence", on=True, exception_id=x), "K OK 0", "upoll",
                  u("silence", on=False), "K OK 0", "upoll", u("cancel", id=x)]
        # Pełny rejestr (x w gnieździe 0): nowe zgłoszenie zwalnia anulowane x do pamięci zwolnionych wpisów.
        script += ["txreq %d %x 0 1" % (slot, slot) for slot in range(1, 256)]
        script += [self.sub(self.request(self.rid(4321))), u("cancel", id=x), u("sync", boot="b", epoch=epoch, cursor=0), "upoll"]
        out = self.world(script)
        self.assertEqual([x_.get("released") for x_ in self.replies(out) if x_["type"] == "ok" and "silence" not in x_], [None, True])
        radio = [x_ for x_ in self.replies(out) if x_["type"] == "event" and x_["kind"] == "radio"]
        self.assertEqual([(e["silence"], e["exception_id"], e["exception_revision"]) for e in radio], [(True, x, 0), (False, None, None)])
        self.assertNotIn("lost", radio[0])

    # --- ekran -----------------------------------------------------------------

    def ui(self, script):
        return self.world(script)

    @staticmethod
    def screens(out):
        """Split harness output into (screen name, language, [(inverted, text)], [arrow]) tuples. A scroll arrow
        in the last column (ui.cpp, arrow) goes to `arrow` ("▲", "▼" or ""), the text keeps the rest of the row."""
        result = []
        i = 0
        while i < len(out):
            if out[i].startswith("screen "):
                _, name, lang = out[i].split()
                rows = [row[2:] for row in out[i + 1:i + 6]]
                arrows = [row[-1] if row[-1:] in ("▲", "▼") else "" for row in rows]
                lines = [(row[0] == "1", text[:-1].rstrip() if arrow else text)
                         for row, text, arrow in zip(out[i + 1:i + 6], rows, arrows)]
                result.append((name, int(lang), lines, arrows))
                i += 6
            else:
                i += 1
        return result

    @staticmethod
    def lines(screen):
        return [t for _, t in screen[2]]

    def shown(self, screen):
        return " ".join(self.lines(screen)).strip()

    def test_screen_language_choice_then_main_screen(self):
        texts = ui_texts.load()["texts"]
        out = self.ui(["S 0", "O 1", "R", "K DOWN 0", "R", "K OK 1", "R", "K BACK 2", "R"])
        first, moved, main, still = self.screens(out)
        self.assertEqual(first[0], "language")
        self.assertEqual([t for _, t in first[2]], ["POLSKI", "УКРАЇНСЬКА", "ENGLISH", "", ""])
        self.assertEqual([inv for inv, _ in first[2]], [True, False, False, False, False])
        self.assertEqual([inv for inv, _ in moved[2]], [False, True, False, False, False])
        self.assertEqual((main[0], main[1]), ("main", 1))
        self.assertEqual(main[2][0][1], texts["radio_wlaczone"][1])
        self.assertEqual(main[2][1][1], texts["kontakt_ponad_krotki"][1].replace("[czas]", "0 ХВ"))
        self.assertEqual(main[2][2][1], texts["zasilanie_12v"][1].replace("[x]", "0,0"))
        self.assertEqual(main[2][3][1], "")
        self.assertEqual(main[2][4][1], texts["nowe_krotki"][1].replace("[n]", "0"))
        self.assertEqual(still[0], "main")  # WSTECZ na ekranie głównym nic nie zmienia

    def test_short_forms_fit_twenty_columns_with_largest_values(self):
        # oprogramowanie.md: krótkie formy <= 20 znaków po wstawieniu największych wartości w każdym języku.
        texts = ui_texts.load()["texts"]
        for lang in range(3):
            unit = ui_texts.UNITS[ui_texts.LANGS[lang]][0]
            out = self.ui([f"L {lang}", "O 1", "U 5940", "N 128", "C 128 5940", "V 13800", "R", "P 1", "R", "Q 1", "R"])
            plain, prep, silence = self.screens(out)
            expected = [
                texts["radio_wlaczone"][lang],
                texts["kontakt_ponad_krotki"][lang].replace("[czas]", f"99 {unit}"),
                texts["zasilanie_12v"][lang].replace("[x]", "13" + ui_texts.DECIMAL[ui_texts.LANGS[lang]] + "8"),
                texts["kolejka_krotki"][lang].replace("[n]", "128").replace("[czas]", f"99 {unit}"),
                texts["nowe_krotki"][lang].replace("[n]", "128"),
            ]
            self.assertEqual([t for _, t in plain[2]], expected, lang)
            for text in expected:
                self.assertLessEqual(len(text), 20, text)
            bar = texts["tryb_przygotowania"][lang]
            self.assertEqual([t for _, t in prep[2]], [" " * ((20 - len(bar)) // 2) + bar] + expected[:4], lang)   # wyśrodkowany
            self.assertEqual([inv for inv, _ in prep[2]], [True, False, False, False, False])   # pasek w inwersji
            # Cisza: pełny tekst `cisza` w wierszach 1-3, potem zasilanie i kolejka.
            silence_lines = [t for _, t in silence[2]]
            self.assertEqual(silence_lines[0].strip(), texts["tryb_przygotowania"][lang])
            self.assertEqual(" ".join(silence_lines[1:4]), texts["cisza"][lang])
            self.assertEqual(silence_lines[4], expected[2])

    def test_status_and_handover_show_preparation_entries(self):
        data = ui_texts.load()
        texts, labels = data["texts"], data["labels"]
        open_status = ["L 0", "O 1", "K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0", "R"] + ["K DOWN 0", "R"] * 22

        def status_lines(prep):
            seen = []
            for name, _, rows, _ in self.screens(self.ui([prep] + open_status)):
                if name == "status":
                    for _, text in rows:
                        if text not in seen:
                            seen.append(text)
            return seen

        seen = status_lines("PP 1 3 1 7200 1 beef")
        entries = texts["przygotowanie_wejscia"][0].replace("[n]", "3").replace("[czas]", "2 " + ui_texts.UNITS["PL"][1])
        change = texts["przygotowanie_konfiguracja"][0].replace("[xxxx]", "BEEF")
        at = seen.index("TRYB SERWISOWY:")
        self.assertEqual(" ".join(seen[at:at + 6]), entries + " " + change)
        self.assertEqual(seen[at + 6:at + 8], ["bench-a-test", "WICI-000000"])   # przed wersją i nazwą
        unknown = status_lines("PP 0 0 0 0 0 0")
        at = unknown.index("TRYB SERWISOWY:")
        self.assertEqual(unknown[at + 1:at + 3], ["WEJŚCIA ?", "bench-a-test"])   # pierścień uszkodzony: bez zmiany
        no_change = status_lines("PP 1 1 0 0 0 0")   # czas nieznany (po ZNISZCZ DANE), wejście bez zmian
        at = no_change.index("TRYB SERWISOWY:")
        self.assertEqual(" ".join(no_change[at:at + 4]),
                         texts["przygotowanie_wejscia_bez_czasu"][0].replace("[n]", "1") + " " + texts["przygotowanie_bez_zmian"][0])
        # PRZEKAZANIE ZMIANY: ten sam licznik i zmiana, przed zgłoszeniami.
        downs = seen.index(labels["PRZEKAZANIE_ZMIANY"][0])
        out = self.ui(["PP 1 3 1 7200 1 beef", "L 0", "O 1", "K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0", "R"] +
                      ["K DOWN 0"] * downs + ["K OK 0", "R"] + ["K DOWN 0", "R"] * 8)
        handover = []
        for name, _, rows, _ in self.screens(out):
            if name == "handover":
                for _, text in rows:
                    if text not in handover:
                        handover.append(text)
        at = handover.index("TRYB SERWISOWY:")
        self.assertEqual(" ".join(handover[at:at + 6]), entries + " " + change)

    def test_menu_status_and_language_navigation(self):
        data = ui_texts.load()
        labels = data["labels"]
        menu = [strings[0] for _, strings in data["menu"]]
        out = self.ui(["L 0", "O 1", "X 12 3 4 1 7 16228", "F 123", "K OK 0", "R", "K DOWN 0", "K DOWN 0", "K DOWN 0", "R",
                       "K OK 0", "R"] + ["K DOWN 0"] * 12 + ["R"] + ["K DOWN 0"] * 4 + ["R",
                       "K BACK 0", "R", "K DOWN 0", "K OK 0", "R", "K DOWN 0", "K DOWN 0", "K OK 0", "R", "K BACK 0", "R",
                       "K OK 0", "K OK 0", "R", "T 179999", "R", "T 180000", "R"])
        screens = self.screens(out)
        self.assertEqual([s[0] for s in screens],
                         ["menu", "menu", "status", "status", "status", "menu", "language_menu", "menu", "main", "category", "category", "main"])
        self.assertEqual([t for _, t in screens[0][2]], menu)
        self.assertEqual([inv for inv, _ in screens[0][2]], [True, False, False, False, False])
        self.assertEqual([inv for inv, _ in screens[1][2]], [False, False, False, True, False])
        status_top = [t for _, t in screens[2][2]]
        self.assertEqual(status_top[:5], [data["texts"]["radio_wlaczone"][0], "RX OK 12", "RX BAD 3", "TX 4 DROP 1", "DEFER 7"])
        status_mid = [t for _, t in screens[3][2]]
        self.assertIn("FOFF +123 HZ", status_mid)
        # Wejścia w tryb przygotowania przed wersją: bez wejść sam licznik (przygotowanie_wejscia_bez_czasu).
        texts_prep = data["texts"]["przygotowanie_wejscia_bez_czasu"][0].replace("[n]", "0")
        self.assertEqual(" ".join(status_mid[-2:]), texts_prep)
        status_end = [t for _, t in screens[4][2]]
        # Koniec ekranu STAN: wersja, nazwa, PRZEKAZANIE ZMIANY i USŁUGI (kursor na ostatnim wierszu).
        self.assertEqual(status_end[-4:], ["bench-a-test", "WICI-000000", labels["PRZEKAZANIE_ZMIANY"][0], labels["USLUGI"][0]])
        self.assertTrue(texts_prep.endswith(status_end[0]))
        self.assertEqual([inv for inv, _ in screens[4][2]], [False, False, False, False, True])
        # Strzałki przewijania: menu mieści się w oknie (bez strzałek); STAN na początku ▼ na dole, w środku ▲ i ▼,
        # na końcu ▲ na górze. Wiersze STAN mają najwyżej 19 znaków, bo ostatnia kolumna należy do strzałek.
        self.assertEqual(screens[0][3], [""] * 5)
        self.assertEqual([screens[i][3] for i in (2, 3, 4)],
                         [["", "", "", "", "▼"], ["▲", "", "", "", "▼"], ["▲", "", "", "", ""]])
        self.assertTrue(all(len(t) <= 19 for i in (2, 3, 4) for _, t in screens[i][2]))
        self.assertEqual([inv for inv, _ in screens[5][2]], [False, False, False, True, False])  # kursor wraca na STAN
        self.assertEqual([t for _, t in screens[6][2]][:3], ["POLSKI", "УКРАЇНСЬКА", "ENGLISH"])
        self.assertEqual(screens[7][1], 2)  # wybrano ENGLISH, powrót do menu
        self.assertEqual([t for _, t in screens[7][2]], [strings[2] for _, strings in data["menu"]])
        self.assertEqual([t for _, t in screens[9][2]][0], "MEDICAL HELP")  # kreator: kategoria 0 w języku EN
        self.assertEqual(screens[10][0], "category")   # 179 999 ms bez naciśnięcia: ekran zostaje
        self.assertEqual(screens[11][0], "main")  # 3 min bezczynności: ekran główny

    def test_press_after_loop_time_does_not_trigger_idle(self):
        # KEY z portu USB ma czas późniejszy niż `now` obiegu, w którym potem idzie tick: to nie bezczynność.
        out = self.ui(["L 0", "O 1", "K OK 5000", "T 4999", "R", "T 184999", "R", "T 185000", "R"])
        self.assertEqual([s[0] for s in self.screens(out)], ["menu", "menu", "main"])

    def test_wrap_duration_and_glyph_coverage(self):
        data = ui_texts.load()
        texts = data["texts"]
        long_pl = texts["pilnosc_2_potw"][0]
        out = self.ui([f"W {long_pl}", "D 5940", "D 6000", "D 172799", "D 172800", "D 9000000", "W " + "A" * 45,
                       "W " + "\U0001F600" * 25])
        count = int(out[0].split()[1])
        lines = [row[1:] for row in out[1:1 + count]]
        self.assertEqual(" ".join(lines), long_pl)
        self.assertTrue(all(len(line) <= 20 for line in lines), lines)
        self.assertEqual(out[1 + count:1 + count + 5], ["99 MIN|99 ХВ|99 MIN", "1 H|1 ГОД|1 H", "47 H|47 ГОД|47 H",
                                                       "2 D|2 Д|2 D", "99 D|99 Д|99 D"])
        self.assertEqual(out[1 + count + 5:1 + count + 9], ["wrap 3", "|" + "A" * 20, "|" + "A" * 20, "|" + "A" * 5])
        # Znaki 4-bajtowe (spoza BMP, np. z komunikatu przez radio): 20 znaków = 80 B mieści się w wierszu.
        self.assertEqual(out[1 + count + 9:1 + count + 12], ["wrap 2", "|" + "\U0001F600" * 20, "|" + "\U0001F600" * 5])
        # Każdy znak każdego tekstu kanonicznego ma glif w foncie.
        every = "".join(sorted(ui_texts.charset(data)))
        self.assertEqual(self.ui([f"G {every}"]), [f"glyphs {len(every)} 0"])
        self.assertEqual(self.ui(["G ĄĆĘŁŃÓŚŹŻąćęłńóśźż ҐґЇїЄєІі 漢"]), ["glyphs 29 1"])

    HOSTED = ["H", CONFIG, "L 0", "O 1"]
    # Kreator: kategoria 0, 1 osoba, pilność 2 z potwierdzeniem, bez frazy, zapis, powrót do ekranu głównego.
    CREATE = ["K OK 0", "K OK 0", "K OK 0", "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0"]

    def test_startup_address_check_object_list_and_test_offer(self):
        texts = ui_texts.load()["texts"]
        out = self.ui(["H", self.CONFIG, "S 0", "O 1", "K OK 0", "R", "K BACK 0", "R", "K OK 0", "R", "K OK 0", "R", "reg a",
                       "K BACK 0", "R", "reg b", "K OK 0", "R"])
        address, missing, offer, test, menu, blocked = self.screens(out)
        # Po NIE ZGŁOSZENIE nie startuje kreatora z odrzuconym adresem: adres_brak.
        self.assertEqual(blocked[0], "result")
        self.assertEqual(self.shown(blocked), texts["adres_brak"][0])
        self.assertEqual(address[0], "address")
        self.assertEqual(self.shown(address), texts["adres_kontrola"][0].replace("[x]", "Szkoła, wejście B"))
        self.assertEqual(self.shown(missing), texts["adres_brak"][0])  # WSTECZ = NIE
        self.assertEqual(offer[0], "test_offer")
        self.assertEqual(test[0], "test")
        # TEST startowy: losowe opóźnienie w oknie 50 s x 2 stacje, ekran test_zaplanowany, WSTECZ anuluje.
        scheduled = list(self.regs(out, "a").values())
        self.assertEqual([(r["type"], r["stage"]) for r in scheduled], [(5, 0)])
        self.assertTrue(0 <= scheduled[0]["next"] < 100)
        minutes = (scheduled[0]["next"] + 59) // 60
        self.assertEqual(self.shown(test), texts["test_zaplanowany"][0].replace("[mm]", str(minutes)))
        self.assertEqual([r["stage"] for r in self.regs(out, "b").values()], [4])
        self.assertEqual(menu[0], "menu")
        # Lista obiektów: wybór przyciskami; WSTECZ na kontroli wraca do listy, WSTECZ na liście = adres_brak.
        objects = "cfg " + json.dumps(station_doc(addresses=["Szkoła A", "Hala sportowa B", "Kościół C"]), ensure_ascii=False)
        out = self.ui(["H", objects, "S 0", "O 1", "K OK 0", "R", "K DOWN 0", "K OK 0", "R", "K BACK 0", "R", "K BACK 0", "R", "addr",
                       "K OK 0", "K OK 0", "reg c"])
        listed, check, again, missing = self.screens(out)
        self.assertEqual(listed[0], "address_list")
        self.assertEqual(self.lines(listed), ["Szkoła A", "Hala sportowa B", "Kościół C", "", ""])
        self.assertEqual(self.shown(check), texts["adres_kontrola"][0].replace("[x]", "Hala sportowa B"))
        self.assertEqual((again[0], [inv for inv, _ in again[2]]), ("address_list", [False, True, False, False, False]))
        self.assertEqual(self.shown(missing), texts["adres_brak"][0])
        self.assertIn("addresses 3 selected 1 |Szkoła A |Hala sportowa B |Kościół C |location Hala sportowa B", out)

    def test_chosen_object_goes_into_requests_and_revision_keeps_it(self):
        objects = "cfg " + json.dumps(station_doc(addresses=["Obiekt Alfa", "Obiekt Beta", "Obiekt Gamma"]), ensure_ascii=False)
        out = self.ui(["H", objects, "S 0", "O 1", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "reg a", "sa1s"])
        number = list(self.regs(out, "a").values())[0]["num"]
        out = self.ui(["H", objects, "S 0", "O 1", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "sel 0",
                       f"revise {number} 3 0", "sa1s", "restart", "addr"])
        sa1 = self.find(out, "sa1 ")
        self.assertIn('"Obiekt Gamma"', sa1[0])            # TEST startowy z wybranego obiektu
        self.assertIn("revise not_found", out)             # TEST nie ma rewizji z przycisków
        self.assertNotIn("Obiekt Alfa", " ".join(sa1))
        # Wybór obiektu jest w RAM (main.cpp odtwarza go z ustawień): po starcie magazynu pierwszy obiekt.
        self.assertIn("addresses 3 selected 0 |Obiekt Alfa |Obiekt Beta |Obiekt Gamma |location Obiekt Alfa", out)
        # Rewizja zgłoszenia po zmianie wyboru zachowuje lokalizację.
        out = self.ui(["H", objects, "S 0", "O 1", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K OK 0", "K BACK 0"] + self.CREATE +
                      ["reg a", "sel 0"])
        number = list(self.regs(out, "a").values())[0]["num"]
        out = self.ui(["H", objects, "S 0", "O 1", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K OK 0", "K BACK 0"] + self.CREATE +
                      ["sel 0", f"revise {number} 3 0", "sa1s"])
        self.assertIn("revise stored", out)
        self.assertEqual(len(self.find(out, "sa1 ")), 1)
        self.assertIn(',3,"Obiekt Gamma",', self.find(out, "sa1 ")[0])

    def test_digits_hold_repeat_discard_and_language_hold(self):
        texts = ui_texts.load()["texts"]
        script = ["K OK 0", "K OK 0", "K OK 0"] + ["K DOWN 0"] * 7 + ["R", "K OK 0", "R", "K UP 0", "K UP 0", "K OK 0", "K OK 0",
                  "K DOWN 0", "K DOWN 0", "R", "KD UP 1000", "T 1400", "T 1600", "T 1900", "KU UP 1900", "R", "K OK 0", "R",
                  "KD BACK 2000", "T 3000", "R", "T 4100", "R", "KU BACK 4200", "R", "K BACK 0", "R", "KD BACK 5000", "T 7100",
                  "R", "KU BACK 7100", "R", "K OK 0", "R", "KD BACK 8000", "T 11100", "KU BACK 11100", "R", "K BACK 0", "R",
                  "K UP 0", "K UP 0", "K UP 0", "K UP 0", "K OK 0", "K OK 0", "R"]
        s = self.screens(self.ui(self.HOSTED + script))
        self.assertEqual([x[0] for x in s], ["people", "digits", "digits", "digits", "urgency", "urgency", "discard", "discard",
                                             "urgency", "discard", "discard", "main", "language_menu", "menu", "people"])
        self.assertEqual([inv for inv, _ in s[0][2]], [False, False, False, False, True])  # INNA LICZBA
        # Liczby z rzeczownikiem (osoby_1, osoby_2, osoby_5): lista mówi sama, co się wybiera.
        self.assertEqual(self.lines(s[0]), ["10 OSÓB", "20 OSÓB", "50 OSÓB", "100 OSÓB", "INNA LICZBA"])
        self.assertEqual(self.lines(s[1])[1:3], ["0 0 1", "^"])
        self.assertEqual(self.lines(s[2])[1:3], ["2 0 9", "    ^"])
        self.assertEqual(self.lines(s[3])[1:3], ["2 0 2", "    ^"])  # przytrzymanie: 9 -> 0 od razu, potem co 150 ms
        self.assertEqual(self.shown(s[6]), texts["porzucic"][0])
        self.assertEqual(s[8][0], "urgency")  # WSTECZ na ekranie porzucenia wraca do kroku
        self.assertEqual(s[12][1], 0)
        self.assertEqual(self.lines(s[12])[:3], ["POLSKI", "УКРАЇНСЬКА", "ENGLISH"])  # 3 s poza kreatorem
        self.assertEqual([inv for inv, _ in s[14][2]], [True, False, False, False, False])  # po porzuceniu: szkic skasowany

    def test_own_phrase_list_revision_keeps_and_translates_phrase(self):
        # Własna lista fraz: rewizja liczby osób pokazuje zachowaną frazę w podsumowaniu, a POTRZEBA USTAŁA
        # (fraza domyślna spoza listy) jest tłumaczona na ekranie zgłoszenia.
        phrases = "cfg " + json.dumps(station_doc(phrases=[["brama zamknięta", "ворота зачинені", "gate closed"]]), ensure_ascii=False)
        create = ["K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0",
                  "K DOWN 0", "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "poll", "rcpt 1 1"]
        # WIADOMOŚCI → zgłoszenie → ZMIEŃ LICZBĘ OSÓB → ta sama liczba → podsumowanie; wysłanie.
        people = ["L 2", "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0"]
        # Najnowsza rewizja → POTRZEBA USTAŁA → wysłanie; potem ekran zgłoszenia przewinięty do frazy.
        resolved = ["K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0",
                    "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0"]
        script = ["H", phrases, "L 0", "O 1"] + create
        for key in people + resolved:
            script += [key, "R"]
        s = [x for x in self.screens(self.ui(script)) if x[0] in ("summary", "item")]
        self.assertEqual([x[0] for x in s], ["item", "summary", "item", "summary", "item", "item", "item"])
        self.assertIn("gate closed", self.scrolled_summary(script))  # zachowana fraza po przewinięciu
        self.assertIn("need resolved", self.lines(s[-1]))         # nie „potrzeba ustała”

    def test_own_text_entry_by_letter_groups(self):
        # Wpis tekstu (oprogramowanie.md, „Wpis tekstu”): lista GOTOWE, SPACJA i grupy; OK otwiera grupę, OK dopisuje
        # znak i wraca na tę samą grupę; WSTECZ na liście usuwa ostatni znak; GOTOWE kończy, a tekst trafia do SA1.
        data = ui_texts.load()
        texts, labels = data["texts"], data["labels"]
        to_phrase = ["K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0",
                     "K DOWN 0", "K OK 0"]
        own = ["K DOWN 0", "K DOWN 0", "K OK 0", "R"]    # brak, fraza stacji, WŁASNY TEKST

        def letter(moves, index):   # ruch po liście (+ w dół), otwarcie grupy, znak w grupie, dopisanie
            return ["K DOWN 0" if moves > 0 else "K UP 0"] * abs(moves) + ["K OK 0"] + ["K DOWN 0"] * index + ["K OK 0"]

        # PIĘTRO 2: P(gr. 6), I(4), Ę(3), T(7), R(6), O(5), spacja (1), 2 (9) i 3 usunięte WSTECZ; kursor startuje na grupie 2.
        typed = (letter(4, 1) + letter(-2, 1) + ["R"] + letter(-1, 2) + ["K OK 0", "K DOWN 0", "K DOWN 0", "R", "K BACK 0"] + letter(4, 1) + letter(-1, 3) +
                 letter(-1, 4) + ["K UP 0"] * 4 + ["K OK 0"] + letter(8, 2) + letter(0, 3) + ["K BACK 0", "R"])
        done = ["K UP 0"] * 9 + ["K OK 0", "R", "K BACK 0", "R", "K UP 0"] + ["K UP 0"] * 7 + ["K OK 0", "K OK 0", "R", "M"]
        script = self.HOSTED + to_phrase + ["R"] + own + typed + done
        out = self.ui(script)
        s = self.screens(out)
        phrase, empty, two, group, typed_screen, summary, back, final = s[0], s[1], s[2], s[3], s[4], s[5], s[6], s[7]
        self.assertEqual(self.lines(phrase)[2], labels["WLASNY_TEKST"][0])
        self.assertEqual(empty[0], "text")
        self.assertEqual(" ".join(self.lines(empty)[:2]).strip(), texts["nie_wpisuj_nazwisk"][0])
        self.assertEqual(self.lines(empty)[2], texts["wpis_wolne"][0].replace("[n]", "48"))
        self.assertEqual([(inv, t) for inv, t in empty[2][3:]], [(False, labels["SPACJA"][0]), (True, "A Ą B C Ć")])
        self.assertEqual(self.lines(two)[0], "PI_")
        self.assertEqual(self.lines(group)[3:], ["D E Ę F G", "    ^"])    # otwarta grupa ze znacznikiem pod Ę
        self.assertEqual(self.lines(typed_screen)[0], "PIĘTRO 2_")             # spacja i „2”, „3” usunięte WSTECZ
        self.assertEqual(self.lines(typed_screen)[2], texts["wpis_wolne"][0].replace("[n]", "40"))
        self.assertEqual(summary[0], "summary")
        self.assertIn("PIĘTRO 2", self.scrolled_summary(script))
        self.assertEqual(back[0], "text")                                       # WSTECZ z podsumowania: wpis
        self.assertEqual(final[0], "result")
        self.assertTrue(any(line.endswith("|PIĘTRO 2") for line in out if line.startswith("item ")), out)

        # Limit 48 znaków, GOTOWE bez spacji na końcu, cyrylica przy ukraińskim ekranie.
        many = ["K OK 0", "K OK 0"] * 50
        out = self.ui(self.HOSTED + to_phrase + own + many + ["R"])
        full = self.screens(out)[-1]
        self.assertEqual(self.lines(full)[:2], ["A" * 20, "A" * 8 + "_"])   # 48 znaków, wiersze od początku tekstu
        self.assertEqual(self.lines(full)[2], texts["wpis_wolne"][0].replace("[n]", "0"))
        out = self.ui(["H", self.CONFIG, "L 1", "O 1"] + to_phrase + own + ["K OK 0", "K DOWN 0", "K OK 0", "K UP 0", "K OK 0",
                                                                             "K UP 0", "K OK 0"] + ["K DOWN 0"] * 4 + ["R"])
        self.assertEqual(self.screens(out)[-1][0], "summary")
        self.assertIn("Б", self.lines(self.screens(out)[-1]))
        # GOTOWE przy pustym tekście wraca do listy fraz.
        out = self.ui(self.HOSTED + to_phrase + own + ["K UP 0", "K UP 0", "K OK 0", "R"])
        self.assertEqual(self.screens(out)[-1][0], "phrase")
        # Na ekranie wpisu powrót do ekranu głównego po 10 min zamiast 3 min; szkic z tekstem zostaje.
        out = self.ui(self.HOSTED + to_phrase + own + ["K OK 0", "K OK 0", "T 200000", "R", "T 600000", "R"] + ["K OK 0"] * 4 +
                      ["K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "R"])
        self.assertEqual([x[0] for x in self.screens(out)[-3:]], ["text", "main", "text"])
        self.assertEqual(self.lines(self.screens(out)[-1])[0], "A_")

    def test_own_text_spaces_hold_category_nine_and_revision(self):
        data = ui_texts.load()
        texts, labels = data["texts"], data["labels"]
        to_phrase = ["K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0",
                     "K DOWN 0", "K OK 0"]
        own = ["K DOWN 0", "K DOWN 0", "K OK 0"]
        # Tryb przygotowania (pasek u góry): jeden wiersz tekstu; SPACJA nie na początku i nie druga z rzędu.
        script = ["P 1"] + self.HOSTED + to_phrase + own + ["K UP 0", "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K UP 0",
                                                                  "K OK 0", "K OK 0", "R", "K UP 0", "K OK 0", "R"]
        out = self.ui(script)
        entry, summary = self.screens(out)[-2:]
        self.assertEqual(self.lines(entry)[0], texts["tryb_przygotowania"][0][:20])
        self.assertEqual(self.lines(entry)[1:3], ["A _", texts["wpis_wolne"][0].replace("[n]", "46")])
        self.assertIn((True, labels["SPACJA"][0]), entry[2][3:])
        self.assertEqual(summary[0], "summary")
        self.assertIn("A", self.scrolled_summary(script).splitlines())  # GOTOWE usuwa spację z końca
        # Przytrzymanie WSTECZ usuwa kolejne znaki (po 0,5 s co 150 ms), bez pytania o porzucenie i bez wyjścia z wpisu.
        out = self.ui(self.HOSTED + to_phrase + own + ["K OK 0", "K OK 0"] * 3 + ["KD BACK 1000", "T 1400", "R", "T 1500", "T 1650",
                                                                                 "KU BACK 1700", "R", "KD BACK 2000", "T 2500", "T 4200",
                                                                                 "KU BACK 4300", "R"])
        before, held, emptied = self.screens(out)[-3:]
        self.assertEqual(self.lines(before)[0], "AAA_")
        self.assertEqual(self.lines(held)[0], "A_")
        self.assertEqual(emptied[0], "text")
        self.assertEqual(" ".join(self.lines(emptied)[:2]).strip(), texts["nie_wpisuj_nazwisk"][0])
        # Kategoria 9: lista bez „-”, własny tekst spełnia wymóg opisu.
        script = self.HOSTED + ["K OK 0", "K OK 0"] + ["K DOWN 0"] * 9 + ["K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0",
                      "R", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "K UP 0", "K UP 0", "K OK 0", "R"]
        out = self.ui(script)
        phrases, summary = self.screens(out)[-2:]
        self.assertEqual(self.lines(phrases)[:2], [data["phrases"][0][0], labels["WLASNY_TEKST"][0]])
        self.assertEqual(summary[0], "summary")
        visible = self.scrolled_summary(script)
        self.assertIn(data["categories"][9][0], visible)
        self.assertIn("A", visible.splitlines())
        # Rewizja zgłoszenia z własnym tekstem zachowuje tekst i nie kasuje przerwanego szkicu nowego zgłoszenia.
        create = to_phrase + own + ["K OK 0", "K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K UP 0", "K UP 0", "K OK 0", "K OK 0", "K OK 0"]
        draft = ["K OK 0", "K OK 0", "K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0",
                 "K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0", "T 700000"]
        revise = ["K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0", "R", "K OK 0", "K OK 0"]
        resume = ["K OK 0", "K OK 0", "K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "R", "M"]
        out = self.ui(self.HOSTED + create + draft + revise + resume)
        rev, resumed = self.screens(out)[-2:]
        self.assertEqual(rev[0], "summary")
        self.assertIn("AB", self.scrolled_summary(self.HOSTED + create + draft + revise + resume).splitlines())
        self.assertEqual((resumed[0], self.lines(resumed)[0]), ("text", "C_"))
        own_items = [line for line in out if line.startswith("item ") and line.endswith("|AB")]
        self.assertEqual(len(own_items), 1, out)
        # Wynik zamknięty bezczynnością nie zostawia wysłanego zgłoszenia jako szkicu (kategoria wraca na 0).
        out = self.ui(self.HOSTED + create[:-1] + ["T 200000", "R", "K OK 0", "K OK 0", "R"])
        idle, category = self.screens(out)[-2:]
        self.assertEqual(idle[0], "main")
        self.assertEqual(category[0], "category")
        self.assertEqual([inv for inv, _ in category[2]][:3], [True, False, False])
        # Po rewizji nierozpoczęty szkic dostaje ostatnio użytą liczbę osób (10 z rewizji, nie 5).
        to_ten = ["K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0"]
        out = self.ui(self.HOSTED + create + to_ten + ["K OK 0", "K OK 0", "K OK 0", "R"])
        people = self.screens(out)[-1]
        self.assertEqual(people[0], "people")
        self.assertIn((True, "10 OSÓB"), people[2])
        # Przytrzymanie WSTECZ przy pustym tekście: zwolnienie działa jak WSTECZ (lista fraz).
        out = self.ui(self.HOSTED + to_phrase + own + ["KD BACK 1000", "T 1600", "KU BACK 1700", "R"])
        self.assertEqual(self.screens(out)[-1][0], "phrase")
        # Jeden wiersz tekstu (pasek przygotowania): 20 znaków bez samotnego kursora w wierszu.
        out = self.ui(["P 1"] + self.HOSTED + to_phrase + own + ["K OK 0", "K OK 0"] * 20 + ["R", "K OK 0", "K OK 0", "R"])
        twenty, more = self.screens(out)[-2:]
        self.assertEqual((self.lines(twenty)[1], self.lines(more)[1]), ("A" * 20, "A_"))
        # Alarm w trakcie wpisu: po potwierdzeniu ta sama grupa, nadal otwarta, ze znacznikiem na tym samym znaku.
        out = self.ui(self.HOSTED + to_phrase + own + ["K DOWN 0", "K OK 0", "K DOWN 0", "O 0", "T 1000", "R", "K OK 1000", "R"])
        alarm, back = self.screens(out)[-2:]
        self.assertEqual((alarm[0], back[0]), ("alarm", "text"))
        self.assertEqual(self.lines(back)[3:], ["D E Ę F G", "  ^"])

    def scrolled_summary(self, script):
        rendered = self.screens(self.ui(script))
        summary_index = next(i for i, screen in enumerate(rendered) if screen[0] == "summary")
        end = [i for i, command in enumerate(script) if command == "R"][summary_index] + 1
        scroll = [command for _ in range(16) for command in ("K DOWN 0", "R")]
        screens = self.screens(self.ui(script[:end] + scroll))[summary_index:]
        return "\n".join(line for screen in screens for line in self.lines(screen))

    def test_summary_shows_actions_and_scrolling_keeps_the_phrase(self):
        script = self.HOSTED + ["K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0",
                               "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0",
                               "K DOWN 0", "K OK 0", "R"]
        script += [entry for _ in range(16) for entry in ("K DOWN 0", "R")]
        screens = self.screens(self.ui(script))
        self.assertIn("OK = WYŚLIJ", self.shown(screens[0]))
        self.assertIn("= POPRAW", self.shown(screens[0]))
        # Tekst dłuższy niż ekran: ▼ w ostatniej kolumnie dolnego wiersza zamiast wiersza „DÓŁ: DALSZA TREŚĆ”,
        # po przewinięciu do końca ▲ w górnym; wiersze łamane na 19 znaków.
        self.assertEqual(screens[0][3], ["", "", "", "", "▼"])
        self.assertEqual(screens[-1][3][0], "▲")
        self.assertEqual(screens[-1][3][4], "")
        self.assertTrue(all(len(t) <= 19 for screen in screens for _, t in screen[2]))
        visible = " ".join(self.shown(screen) for screen in screens)
        self.assertIn("osoba na wózku", visible)
        self.assertIn("GODZIN", visible)

    def test_wizard_creates_request_and_item_shows_stage(self):
        data = ui_texts.load()
        texts, labels = data["texts"], data["labels"]
        script = self.HOSTED + ["now 100", "K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0",
                                "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K OK 0", "R", "K OK 0", "R", "K OK 0", "reg a",
                                # WIADOMOŚCI → zgłoszenie: etap zapisane, w ciszy zapisane_w_ciszy, po nadaniu wysylanie.
                                "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "R", "K OK 0", "R", "K BACK 0", "Q 1", "R", "Q 0",
                                "poll", "R", "K OK 0", "R", "K BACK 0", "K BACK 0", "M"]
        out = self.ui(script)
        reg = list(self.regs(out, "a").values())
        self.assertEqual(len(reg), 1)
        number, x = reg[0]["num"], reg[0]["id"]
        self.assertEqual((reg[0]["type"], reg[0]["origin"], reg[0]["stage"]), (0, 0, 0))
        s = self.screens(out)
        summary, result, item, menu, silent, sending, sending_menu = s
        self.assertEqual(self.lines(summary)[:4], ["OK = WYŚLIJ, WSTECZ", "= POPRAW", data["categories"][2][0], "5 PILNE – KILKA"])
        self.assertEqual((self.lines(summary)[4], summary[3][4]), ("GODZIN", "▼"))
        self.assertEqual(self.shown(result), texts["zapisane_w_stacji"][0] + " " + texts["zapisz_numer"][0].replace("[xxxx]", number))
        self.assertTrue(self.shown(item).startswith(texts["zapisane_w_stacji"][0]), item)
        # Przed `nadane`: ANULUJ WYSYŁKĘ dostępne.
        self.assertEqual(self.lines(menu)[:4], [labels["ZMIEN_LICZBE_OSOB"][0], labels["ZMIEN_PILNOSC"][0], labels["POTRZEBA_USTALA"][0],
                                                labels["ANULUJ_WYSYLKE"][0]])
        self.assertTrue(self.shown(silent).startswith(texts["zapisane_w_ciszy"][0]), silent)
        self.assertTrue(self.shown(sending).startswith(texts["wysylanie"][0].replace("[n]", "1").replace("[m]", "1")), sending)
        self.assertEqual(self.lines(sending_menu)[3], "")   # po `nadane` tylko POTRZEBA USTAŁA
        self.assertIn(f"item 1 0 {number} 2 5 1 1 0 1 1 0 |osoba na wózku", out)
        # STATUS(X,0,e=10,s=6), potem nowa rewizja (ZMIEŃ LICZBĘ OSÓB): zapisane_w_stacji i pod nim stan_6.
        script2 = script + ["in " + compact([1, 2, x, 0, 10, 6]), "K OK 0", "R", "K OK 0", "K OK 0", "K DOWN 0", "K OK 0", "R",
                            "K OK 0", "K OK 0", "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "R", "reg b"]
        out = self.ui(script2)
        s = self.screens(out)[7:]
        self.assertTrue(self.shown(s[0]).startswith(texts["stan_6"][0]), s[0])
        self.assertEqual(s[1][0], "summary")
        self.assertTrue(self.shown(s[2]).startswith(texts["zapisane_w_stacji"][0] + " " + texts["stan_6"][0]), s[2])
        b = self.regs(out, "b")[x]
        self.assertEqual((b["rmax"], b["stage"], b["dec"], b["closed"]), (1, 0, 6, 0))
        self.assertIn(f"log request {number} revision 1", out)

    def test_result_screen_follows_stage(self):
        # Próby przy stole 2026-11-14: ekran wyniku stał na „czeka na wysłanie” po przyjęciu i decyzji.
        # Teraz pokazuje bieżący etap zgłoszenia, jak WIADOMOŚCI: cisza, wysyłanie, stan z decyzji.
        texts = ui_texts.load()["texts"]
        wizard = self.HOSTED + ["now 100", "K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0",
                                "K DOWN 0", "K DOWN 0", "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "R"]
        reg = list(self.regs(self.ui(wizard + ["reg a"]), "a").values())[0]
        number, x = reg["num"], reg["id"]
        out = self.ui(wizard + ["Q 1", "R", "Q 0", "poll", "R", "in " + compact([1, 2, x, 0, 10, 2]), "R"])
        saved, silent, sending, decided = self.screens(out)
        tail = " " + texts["zapisz_numer"][0].replace("[xxxx]", number)[:20]   # dalej pod ▼
        self.assertEqual([x[0] for x in (saved, silent, sending, decided)], ["result"] * 4)
        self.assertTrue(self.shown(saved).startswith(texts["zapisane_w_stacji"][0] + tail), self.shown(saved))
        self.assertTrue(self.shown(silent).startswith(texts["zapisane_w_ciszy"][0] + tail), self.shown(silent))
        step = texts["wysylanie"][0].replace("[n]", "1").replace("[m]", "1")
        self.assertTrue(self.shown(sending).startswith(step + tail), self.shown(sending))
        self.assertTrue(self.shown(decided).startswith(texts["stan_2"][0] + tail), self.shown(decided))   # STATUS: odebrane

    def test_cancel_removes_item_and_test_screen_states(self):
        texts = ui_texts.load()["texts"]
        # Nowe zgłoszenie, WIADOMOŚCI → pozycja → ANULUJ WYSYŁKĘ: znika z listy.
        out = self.ui(self.HOSTED + self.CREATE + ["M", "K OK 0", "K DOWN 0", "K OK 0", "K OK 0", "K OK 0", "K DOWN 0", "K DOWN 0",
                                                   "K DOWN 0", "K OK 0", "R", "M", "reg a"])
        self.assertIn("items 1", out)
        self.assertEqual(self.find(out, "items "), ["items 1", "items 0"])
        self.assertEqual(self.screens(out)[-1][0], "messages")
        self.assertEqual([r["stage"] for r in self.regs(out, "a").values()], [4])
        self.assertTrue(any(line.startswith("log request ") and line.endswith(" cancelled") for line in out))
        # TEST: bez TEST, zaplanowany (z menu od razu), wysłany, potwierdzony, wstrzymany.
        to_test = ["K OK 0", "K DOWN 0", "K DOWN 0", "K OK 0"]
        out = self.ui(self.HOSTED + to_test + ["R", "K OK 0", "K OK 0", "R", "reg a", "poll", "R"])
        tid = list(self.regs(out, "a").values())[0]["id"]
        out = self.ui(self.HOSTED + to_test + ["R", "K OK 0", "K OK 0", "R", "reg a", "poll", "R", "in " + compact([1, 1, tid, 0, 1, 1]),
                                               "R", "K OK 0", "K DOWN 0", "K OK 0", "R", "K OK 0", "R"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["test", "test", "test", "test", "test", "test_menu"])
        self.assertEqual(self.shown(s[1]), texts["test_zaplanowany"][0].replace("[mm]", "0"))
        self.assertEqual(self.shown(s[2]), texts["test_wyslany"][0])
        self.assertEqual(self.shown(s[3]), texts["stan_1"][0])
        self.assertEqual(self.shown(s[4]), texts["test_wstrzymany"][0])
        self.assertEqual(self.lines(s[5])[1], ui_texts.load()["labels"]["WZNOW"][0])

    def test_alarm_screen_ack_and_handover(self):
        texts = ui_texts.load()["texts"]
        labels = ui_texts.load()["labels"]
        out = self.ui(self.HOSTED + ["now 10"] + self.CREATE + ["reg a", "now 909", "T 100000", "R", "now 910", "T 101000", "R",
                                                               "K OK 0", "R", "T 103000", "R"])
        number = list(self.regs(out, "a").values())[0]["num"]
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["main", "alarm", "main", "main"])
        self.assertTrue((texts["brak_potwierdzenia"][0].replace("[n]", "15") + " " +
                         texts["zapisz_numer"][0].replace("[xxxx]", number)).startswith(self.shown(s[1])))
        # PRZEKAZANIE ZMIANY: otwarte zgłoszenie z numerem, kategorią i etapem.
        out = self.ui(self.HOSTED + self.CREATE + ["K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0"] + ["K DOWN 0"] * 15 +
                      ["R", "K OK 0", "R", "reg a"])
        number = list(self.regs(out, "a").values())[0]["num"]
        status, handover = self.screens(out)
        self.assertEqual([t for inv, t in status[2] if inv], [labels["PRZEKAZANIE_ZMIANY"][0]])
        self.assertEqual(handover[0], "handover")
        # Najpierw stan stacji (nowe wiadomości, energia), potem zgłoszenia.
        self.assertEqual(self.lines(handover)[0], labels["PRZEKAZANIE_ZMIANY"][0])
        self.assertEqual(self.lines(handover)[3], number + " " + ui_texts.load()["categories"][0][0])
        self.assertTrue(" ".join(self.lines(handover)[4:]).startswith(texts["zapisane_w_stacji"][0][:15]))
        # Zgłoszenia ponad 24 wiersze tekstu nie znikają po cichu: ostatni wiersz podaje ich liczbę.
        out = self.ui(self.HOSTED + ["create 1 2 2 x"] * 12 + ["K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0"] +
                      ["K DOWN 0"] * 15 + ["K OK 0"] + ["R", "K DOWN 0"] * 30 + ["R"])
        last = self.screens(out)[-1]
        self.assertEqual(last[0], "handover")
        self.assertRegex(self.lines(last)[-1], r"^\+\d+$", self.lines(last))   # przewinięte do końca

    def test_radio_fault_alarm(self):
        # oprogramowanie.md: radio_awaria to alarm krytyczny jak brak_potwierdzenia: ekran alarmu do OK,
        # przyczyna (dioda, PRZEKAZANIE ZMIANY) trwa do naprawy; nowa awaria alarmuje od nowa.
        texts = ui_texts.load()["texts"]
        labels = ui_texts.load()["labels"]
        out = self.ui(["H", self.CONFIG, "L 0", "O 0", "cause", "T 1000", "R", "K OK 1000", "T 2000", "R", "cause",
                       "K OK 2050", "K DOWN 2100", "K DOWN 2200", "K DOWN 2300", "K OK 2400"] + ["K DOWN 2500"] * 15 + ["K OK 2600", "R",
                       "O 1", "cause", "K BACK 2700", "K BACK 2800", "K BACK 2900", "T 4000", "R", "O 0", "T 5000", "R"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["alarm", "main", "handover", "main", "alarm"])
        self.assertEqual(self.shown(s[0]), texts["radio_awaria"][0])
        self.assertEqual(self.lines(s[1])[0], texts["radio_awaria"][0])
        self.assertIn(texts["radio_awaria"][0], self.lines(s[2]))
        self.assertEqual(self.lines(s[2])[0], labels["PRZEKAZANIE_ZMIANY"][0])
        self.assertEqual(self.find(out, "cause "), ["cause 1", "cause 1", "cause 0"])
        # Magazyn zatrzymany (zanik zasilania w zapisie): awaria radia nadal jest przyczyną alarmu (dioda),
        # a sam magazyn też (blad_pamieci) do restartu.
        out = self.ui([self.CONFIG, "txreq 0 11 0 1", "tear 552", "txreq 0 11 1 0", "diag", "O 0", "cause", "O 1", "cause"])
        self.assertIn("ok=0", self.find(out, "diag ")[0])
        self.assertEqual(self.find(out, "cause "), ["cause 1", "cause 1"])
        # Bez magazynu ekran ma tylko alarmy (main.cpp): awaria radia, potem blad_pamieci, każdy do OK.
        out = self.ui([self.CONFIG, "txreq 0 11 0 1", "tear 552", "txreq 0 11 1 0", "diag", "alarms", "L 0", "O 0",
                       "T 1000", "R", "K OK 1000", "T 2000", "R", "K OK 2000", "T 3000", "R", "T 4000", "R"])
        self.assertIn("ok=0", self.find(out, "diag ")[0])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["alarm", "alarm", "main", "main"])
        self.assertEqual(self.shown(s[0]), texts["radio_awaria"][0])
        self.assertTrue(self.shown(s[1]).startswith(texts["blad_pamieci"][0][:20]))
        # Alarm mieści się w 5 wierszach po 20 znaków (po 19 byłoby 6): zostaje przy 20, bez strzałek.
        self.assertEqual((s[1][3], self.shown(s[1])), ([""] * 5, texts["blad_pamieci"][0]))
        self.assertEqual(self.lines(s[2])[0], texts["radio_awaria"][0])

    def test_cells_low_alarm(self):
        # oprogramowanie.md: wymien_ogniwa to alarm krytyczny jak radio_awaria: ekran alarmu do OK, przyczyna
        # (dioda, PRZEKAZANIE ZMIANY) do wymiany ogniw; po potwierdzeniu przypomnienie dźwiękiem (annunciator).
        # Przy pracy z ogniw bez szacunku godzin wiersz 3 to ogniwa_napiecie (STAN ma o wiersz ogniw więcej).
        texts = ui_texts.load()["texts"]
        out = self.ui(["H", self.CONFIG, "L 0", "O 1", "PW 0 1 4300", "CL 1", "cause", "remind", "T 1000", "R", "K OK 1000",
                       "T 2000", "R", "remind", "K OK 2050", "K DOWN 2100", "K DOWN 2200", "K DOWN 2300", "K OK 2400"] +
                      ["K DOWN 2500"] * 16 + ["K OK 2600", "R", "CL 0", "cause", "remind", "K BACK 2700", "K BACK 2800",
                                              "K BACK 2900", "T 4000", "R"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["alarm", "main", "handover", "main"])
        self.assertEqual(self.shown(s[0]), texts["wymien_ogniwa"][0])
        self.assertEqual(self.lines(s[1])[0], texts["radio_wlaczone"][0])
        self.assertEqual(self.lines(s[1])[2], texts["ogniwa_napiecie"][0].replace("[x]", "4,3"))
        self.assertIn(texts["wymien_ogniwa"][0], self.shown(s[2]))
        self.assertNotIn(texts["wymien_ogniwa"][0], self.shown(s[3]))
        self.assertEqual(self.find(out, "cause "), ["cause 1", "cause 0"])
        self.assertEqual(self.find(out, "remind "), ["remind 0", "remind 1", "remind 0"])
        # Kolejność ekranów alarmu: awaria radia, potem wymien_ogniwa, każdy do OK.
        out = self.ui(["H", self.CONFIG, "L 0", "O 0", "CL 1", "T 1000", "R", "K OK 1000", "T 2000", "R", "K OK 2000",
                       "T 3000", "R"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["alarm", "alarm", "main"])
        self.assertEqual([self.shown(x) for x in s[:2]], [texts["radio_awaria"][0], texts["wymien_ogniwa"][0]])
        for lang in range(3):
            alarm = self.screens(self.ui(["H", self.CONFIG, "L %d" % lang, "O 1", "CL 1", "T 1000", "R"]))[0]
            self.assertEqual(self.shown(alarm), texts["wymien_ogniwa"][lang])

    def test_mains_alarms_on_screen(self):
        # odlaczone_12v i za_wysokie_12v jak awarie stacji: ekran alarmu do OK (OK tylko wycisza), przyczyna (dioda,
        # PRZEKAZANIE ZMIANY) do powrotu 12 V; bez przypomnienia co 15 min. Kolejność po wymien_ogniwa.
        texts = ui_texts.load()["texts"]
        for bits, name in ((2, "odlaczone_12v"), (4, "za_wysokie_12v")):
            for lang in range(3):
                out = self.ui(["H", self.CONFIG, "L %d" % lang, "O 1", "PW 0 1 5900", "CL %d" % bits, "cause", "T 1000", "R", "K OK 1000",
                               "T 2000", "R", "remind", "CL 0", "cause"])
                s = self.screens(out)
                self.assertEqual([x[0] for x in s], ["alarm", "main"], (name, lang))
                self.assertEqual(self.shown(s[0]), texts[name][lang])
                self.assertLessEqual(len([x for x in self.lines(s[0]) if x.strip()]), 5)
                self.assertEqual(self.find(out, "cause "), ["cause 1", "cause 0"])
                self.assertEqual(self.find(out, "remind "), ["remind 0"])
        out = self.ui(["H", self.CONFIG, "L 0", "O 1", "CL 3", "T 1000", "R", "K OK 1000", "T 2000", "R", "K OK 2000", "T 3000", "R"])
        self.assertEqual([self.shown(x) for x in self.screens(out)[:2]], [texts["wymien_ogniwa"][0], texts["odlaczone_12v"][0]])

    def test_power_off_screens(self):
        # oprogramowanie.md: wylaczanie, potem mozna_wyjac; przy nieudanym KILL także nie_wylaczona. Przykrywa
        # każdy ekran, także alarm (przycisków main.cpp w trakcie wyłączania nie obsługuje).
        texts = ui_texts.load()["texts"]
        for lang in range(3):
            out = self.ui(["H", self.CONFIG, "L %d" % lang, "O 1", "CL 1", "PO 1", "T 1000", "R",
                           "PO 2", "R", "PO 3", "R", "PO 0", "T 2000", "R"])
            s = self.screens(out)
            self.assertEqual([self.shown(x) for x in s[:4]],
                             [texts["wylaczanie"][lang], texts["mozna_wyjac"][lang],
                              texts["mozna_wyjac"][lang] + " " + texts["nie_wylaczona"][lang], texts["wymien_ogniwa"][lang]], lang)
            self.assertLessEqual(len([x for x in self.lines(s[2]) if x.strip()]), 5)   # alarm wraca, gdy stacja pracuje dalej

    def test_cells_hours_on_screen(self):
        # Wiersz 3 przy pracy z ogniw: zasilanie_aa z szacunkiem godzin, bez szacunku ogniwa_napiecie; STAN dodaje
        # ogniwa_czas pod napięciem ogniw. Przy 12 V bez zmian.
        texts = ui_texts.load()["texts"]
        for lang in range(3):
            main = self.screens(self.ui([f"L {lang}", "O 1", "PW 0 1 5900", "CH 1 37", "R"]))[0]
            self.assertEqual(self.lines(main)[2], texts["zasilanie_aa"][lang].replace("[x]", "37"))
            self.assertLessEqual(len(texts["zasilanie_aa"][lang].replace("[x]", "999")), 20)
        main = self.screens(self.ui(["L 0", "O 1", "PW 0 1 5900", "CH 0 0", "R"]))[0]
        self.assertEqual(self.lines(main)[2], texts["ogniwa_napiecie"][0].replace("[x]", "5,9"))
        main = self.screens(self.ui(["L 0", "O 1", "V 12800", "PW 1 1 5900", "CH 1 37", "R"]))[0]
        self.assertEqual(self.lines(main)[2], texts["zasilanie_12v"][0].replace("[x]", "12,8"))
        open_status = ["L 0", "O 1", "PW 0 1 5900", "CH 1 37", "K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0", "R"] + \
            ["K DOWN 0", "R"] * 24
        seen = []
        for name, _, rows, _ in self.screens(self.ui(open_status)):
            if name == "status":
                seen += [t for _, t in rows if t not in seen]
        joined = " ".join(seen)
        self.assertIn(texts["ogniwa_czas"][0].replace("[x]", "37"), joined)
        self.assertLess(joined.index(texts["ogniwa_napiecie"][0].replace("[x]", "5,9")),
                        joined.index(texts["ogniwa_czas"][0].replace("[x]", "37")[:10]))

    def test_status_shows_cells_voltage(self):
        # STAN: napięcie 12 V zawsze, ogniwa_napiecie po pierwszym pomiarze ogniw (v2), bez ogniwa_czas bez szacunku.
        texts = ui_texts.load()["texts"]
        open_status = ["L 0", "O 1", "K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0", "R"] + ["K DOWN 0", "R"] * 22

        def status_lines(power):
            seen = []
            for name, _, rows, _ in self.screens(self.ui(power + open_status)):
                if name == "status":
                    for _, text in rows:
                        if text not in seen:
                            seen.append(text)
            return seen

        mains = texts["zasilanie_12v"][0].replace("[x]", "12,8")
        cells = texts["ogniwa_napiecie"][0].replace("[x]", "4,9")
        seen = status_lines(["V 12800", "PW 1 1 4900"])
        self.assertEqual(seen[seen.index(mains) + 1], cells)
        seen = status_lines(["V 0", "PW 0 1 4900"])
        self.assertIn(texts["zasilanie_12v"][0].replace("[x]", "0,0"), seen)
        self.assertIn(cells, seen)
        seen = status_lines(["V 12800", "PW 1 0 0"])   # stanowisko i L0: bez pomiaru ogniw
        self.assertIn(mains, seen)
        self.assertFalse([x for x in seen if x.startswith(texts["ogniwa_napiecie"][0].split("[x]")[0])])

    def test_frozen_migration_is_not_a_memory_fault(self):
        # usb-protocol.md, „Przeniesienie stacji”: po restarcie w toku przeniesienia magazyn jest celowo zamknięty;
        # ekran pokazuje tryb_przygotowania bez alarmu blad_pamieci (próba 16: odłączenie USB w każdym kroku).
        # Ten sam magazyn bez przeniesienia daje alarm (wyżej, test awarii radia), a po przeniesieniu wraca.
        texts = ui_texts.load()["texts"]
        out = self.ui([self.CONFIG, "txreq 0 11 0 1", "tear 552", "txreq 0 11 1 0", "diag", "MF 1", "alarms", "L 0", "O 1", "P 1",
                       "cause", "T 1000", "R", "T 2000", "R", "MF 0", "cause", "T 3000", "R"])
        self.assertIn("ok=0", self.find(out, "diag ")[0])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["main", "main", "alarm"])
        self.assertEqual(self.lines(s[0])[0].strip(), texts["tryb_przygotowania"][0])
        self.assertNotIn(texts["blad_pamieci"][0][:20], " ".join(self.lines(s[0]) + self.lines(s[1])))
        self.assertIn(texts["blad_pamieci"][0][:20], self.shown(s[2]))
        self.assertEqual(self.find(out, "cause "), ["cause 0", "cause 1"])

    def test_jammed_channel_is_the_radio_fault_alarm(self):
        # R3-43: zagłuszanie kanału to druga przyczyna alarmu awarii radia, z tym samym ekranem alarmu do OK,
        # przyczyną (dioda) do wolnego kanału i wpisem w PRZEKAZANIU ZMIANY; tekst kanal_zagluszony.
        texts = ui_texts.load()["texts"]
        out = self.ui(["H", self.CONFIG, "L 0", "J 1", "cause", "T 1000", "R", "K OK 1000", "T 2000", "R",
                       "K OK 2050", "K DOWN 2100", "K DOWN 2200", "K DOWN 2300", "K OK 2400"] + ["K DOWN 2500"] * 15 +
                      ["K OK 2600", "R", "J 0", "cause"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["alarm", "main", "handover"])
        self.assertEqual(self.shown(s[0]), texts["kanal_zagluszony"][0])
        self.assertEqual(self.lines(s[1])[0], texts["kanal_zagluszony"][0])
        self.assertIn(texts["kanal_zagluszony"][0], self.lines(s[2]))
        self.assertNotIn(texts["radio_awaria"][0], self.lines(s[2]))
        self.assertEqual(self.find(out, "cause "), ["cause 1", "cause 0"])

    def test_stack_fault_alarm(self):
        # oprogramowanie.md: brak_lacznosci (stos sieciowy nie działa) jak radio_awaria: ekran alarmu do OK
        # (brak_lacznosci_alarm, najwyżej 5 wierszy w każdym języku), wiersz 1 i PRZEKAZANIE ZMIANY do usunięcia
        # przyczyny; przy awarii radia wiersz 1 to radio_awaria, a oba alarmy przychodzą po kolei (radio, potem
        # stos), każdy do OK.
        texts = ui_texts.load()["texts"]
        out = self.ui(["H", self.CONFIG, "L 0", "O 1", "W 0", "cause", "T 1000", "R", "K OK 1000", "T 2000", "R",
                       "K OK 2050", "K DOWN 2100", "K DOWN 2200", "K DOWN 2300", "K OK 2400"] + ["K DOWN 2500"] * 15 + ["K OK 2600", "R",
                       "K BACK 2700", "K BACK 2800", "K BACK 2900", "W 1", "cause", "T 4000", "R"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["alarm", "main", "handover", "main"])
        self.assertEqual(self.shown(s[0]), texts["brak_lacznosci_alarm"][0])
        self.assertEqual(self.lines(s[1])[0], texts["brak_lacznosci"][0])
        self.assertIn(texts["brak_lacznosci"][0], self.lines(s[2]))
        self.assertEqual(self.lines(s[3])[0], texts["radio_wlaczone"][0])
        self.assertEqual(self.find(out, "cause "), ["cause 1", "cause 0"])
        out = self.ui(["H", self.CONFIG, "L 0", "O 0", "W 0", "T 1000", "R", "K OK 1000", "T 2000", "R", "K OK 2000",
                       "T 3000", "R"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["alarm", "alarm", "main"])
        self.assertEqual([self.shown(x) for x in s[:2]], [texts["radio_awaria"][0], texts["brak_lacznosci_alarm"][0]])
        self.assertEqual(self.lines(s[2])[0], texts["radio_awaria"][0])
        for lang in range(3):
            alarm = self.screens(self.ui(["H", self.CONFIG, "L %d" % lang, "O 1", "W 0", "T 1000", "R"]))[0]
            self.assertEqual(self.shown(alarm), texts["brak_lacznosci_alarm"][lang])
            self.assertLessEqual(len([x for x in self.lines(alarm) if x.strip()]), 5)
    def test_alarm_after_power_on_does_not_invent_waiting_minutes(self):
        out = self.ui(self.HOSTED + ["create 1 2 0 x", "poll", "now 1000", "poweron", "T 1000000", "R"])
        screen = self.screens(out)[-1]
        self.assertEqual(screen[0], "alarm")
        self.assertIn("CZAS OCZEKIWANIA", self.shown(screen))
        self.assertIn("NIEZNANY", self.shown(screen))
        self.assertNotIn("OD 0 MIN", self.shown(screen))

    def test_alarm_on_language_screen_refresh_and_new_revision(self):
        texts = ui_texts.load()["texts"]
        # Po włączeniu (wybór języka) alarm zgłoszenia zajmuje ekran; OK wraca do wyboru języka.
        out = self.ui(["H", self.CONFIG, "S 0", "create 1 2 2 x", "poll", "now 2000", "T 2000000", "R", "K OK 2000000", "T 2002000", "R"])
        self.assertEqual([x[0] for x in self.screens(out)], ["alarm", "language"])
        # Ekran alarmu odświeża minuty co sekundę (wcześniej zostawały z chwili wywołania).
        out = self.ui(self.HOSTED + ["create 1 2 2 x", "poll", "now 1100", "T 1000000", "R", "now 8000", "T 1002000", "R"])
        first, later = self.screens(out)[-2:]
        self.assertEqual((first[0], later[0]), ("alarm", "alarm"))
        self.assertNotEqual(self.shown(first), self.shown(later))
        self.assertIn(texts["brak_potwierdzenia"][0].split("[n]")[0] + "133", self.shown(later))
        # Potwierdzony alarm wraca przy nowej rewizji (np. wyższa pilność), nie tylko po restarcie.
        out = self.ui(self.HOSTED + ["create 1 2 0 x", "poll", "now 30000", "T 1000000", "R", "K OK 1000000", "T 1002000", "R"])
        number = self.find(out, "create ")[0].split()[2]
        self.assertEqual([x[0] for x in self.screens(out)], ["alarm", "main"])
        out = self.ui(self.HOSTED + ["create 1 2 0 x", "poll", "now 30000", "T 1000000", "K OK 1000000", "T 1002000",
                                     f"revise {int(number)} 2 2", "poll", "now 31200", "T 1004000", "R"])
        self.assertEqual(self.screens(out)[-1][0], "alarm")

    def test_confirm_question_and_node_menu(self):
        out = self.ui(["L 0", "ask 0", "R", "answer", "K OK 0", "answer", "R", "ask 3", "K BACK 0", "answer", "ask 7 ABCD", "R",
                       "K OK 0", "answer", "ask 1", "dismiss", "answer", "R", "ask 4 0427", "R", "dismiss"])
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["confirm", "main", "confirm", "main", "confirm"])
        self.assertTrue(self.shown(s[0]).startswith("LAPTOP: WŁĄCZYĆ CISZĘ RADIOWĄ?"))
        self.assertIn("ABCD", self.shown(s[2]))
        self.assertIn("NR 0427", self.shown(s[4]))   # pytanie_cisza_wyjatek z krótkim numerem
        # OK = TAK, WSTECZ = NIE, odcisk karty zamyka się bez zgody, dismiss() kończy pytanie bez odpowiedzi.
        self.assertEqual(self.find(out, "answer "), ["answer 0", "answer 1", "answer 2", "answer 2", "answer 2"])
        # Konfiguracja węzła stanowiska: menu tylko STAN i JĘZYK, bez kontroli adresu i TEST.
        data = ui_texts.load()
        menu = [strings[0] for _, strings in data["menu"]]
        texts, labels = data["texts"], data["labels"]
        out = self.ui(["H", "cfg " + json.dumps(node_doc()), "S 0", "O 1", "K OK 0", "R", "PC 1 300 12 30 1", "R", "K OK 0", "R",
                       "K OK 0", "R"] + ["K DOWN 0"] * 16 + ["R", "K OK 0", "R"])
        main, heard, menu_screen, status_top, status_end, services = self.screens(out)
        power = texts["zasilanie_12v"][0].replace("[x]", "0,0")
        self.assertEqual(self.lines(main), [texts["radio_wlaczone"][0], texts["komputer_brak"][0], power, "", ""])
        self.assertEqual(self.lines(heard)[1], texts["komputer_osp"][0].replace("[czas]", "5 " + ui_texts.UNITS["PL"][0]))
        self.assertEqual(self.lines(menu_screen), [menu[3], menu[4], "", "", ""])
        self.assertEqual(status_top[0], "status")
        prep = texts["przygotowanie_wejscia_bez_czasu"][0].replace("[n]", "0").split(": ")
        self.assertEqual(self.lines(status_end), [prep[0] + ":", prep[1], "bench-a-test", "WICI-000000", labels["USLUGI"][0]])
        self.assertEqual(self.lines(services), [labels["WYCISZ_DZWIEK"][0], labels["ZNISZCZ_DANE"][0], "", "", ""])

    def test_services_backup_and_destroy_sequences(self):
        labels = ui_texts.load()["labels"]
        texts = ui_texts.load()["texts"]
        to_services = ["K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0"] + ["K DOWN 0"] * 16 + ["K OK 0", "R"]
        script = self.HOSTED + self.CREATE + to_services + [
            "K OK 0", "R", "K OK 0",                                    # OGŁOŚ ADRES: wynik, powrót
            "K DOWN 0", "K OK 0", "R",                                  # WYCISZ DŹWIĘK
            "K DOWN 0", "K OK 0", "R", "K UP 0", "K DOWN 0", "K UP 0", "K OK 0", "R", "diag", "poll"] + \
            ["K DOWN 0"] * 18 + ["K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0", "R", "K UP 0", "K DOWN 0", "K DOWN 0", "R",
                                 "K UP 0", "K DOWN 0", "K UP 0", "K OK 0", "R", "diag"]
        out = self.ui(script)
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["services", "result", "services", "backup", "status", "destroy", "destroy", "main"])
        self.assertEqual(self.lines(s[0]), [labels["OGLOS_ADRES"][0], labels["WYCISZ_DZWIEK"][0], labels["KLUCZ_ZAPASOWY"][0],
                                            labels["ZAMKNIJ_ZDARZENIE"][0], labels["ZNISZCZ_DANE"][0]])
        self.assertIn("announce 1", out)
        self.assertEqual(self.shown(s[1]), texts["adres_ogloszony"][0])
        self.assertEqual(self.lines(s[2])[1], labels["WLACZ_DZWIEK"][0])
        self.assertEqual(self.shown(s[3]), texts["klucz_zapasowy"][0])
        self.assertIn("log switched to backup receiver", out)
        self.assertIn("receiver=1", self.find(out, "diag ")[0])
        # Zgłoszenie zapisane przed przełączeniem idzie do zapasowej tożsamości.
        self.assertEqual([line.split()[2] for line in self.find(out, "send ")], [BACKUP_SA1])
        self.assertEqual(self.shown(s[5]), texts["zniszcz_ostrzezenie"][0])
        self.assertEqual(s[6][0], "destroy")   # zła sekwencja: nic się nie dzieje
        self.assertIn("destroyed 1", out)
        self.assertIn("requests=0", self.find(out, "diag ")[1])
        self.assertIn(texts["dzwiek_wyciszony"][0], self.lines(s[7]))
        # Bez działającego stosu: własny komunikat.
        failed = self.screens(self.ui(self.HOSTED + to_services + ["announce 0", "K OK 0", "R"]))[-1]
        self.assertEqual((failed[0], self.shown(failed)), ("result", texts["adres_nie_ogloszony"][0]))

    def test_services_close_event_sequence(self):
        # ZAMKNIJ ZDARZENIE z menu: WSTECZ wychodzi bez zmian, zła sekwencja nic nie robi, GÓRA, DÓŁ, GÓRA, OK
        # zamyka zdarzenie jak potwierdzone `close`: nowa epoka, pusty rejestr i lista WIADOMOŚCI.
        texts = ui_texts.load()["texts"]
        to_services = ["K OK 0", "K DOWN 0", "K DOWN 0", "K DOWN 0", "K OK 0"] + ["K DOWN 0"] * 16 + ["K OK 0"]
        to_close = ["K DOWN 0"] * 3 + ["K OK 0", "R"]
        script = self.HOSTED + self.CREATE + ["diag"] + to_services + to_close + ["K BACK 0", "R", "diag"] + to_close + [
            "K UP 0", "K UP 0", "R", "diag", "K UP 0", "K DOWN 0", "K UP 0", "K OK 0", "R", "diag",
            "K OK 0", "K DOWN 0", "K OK 0", "R"]
        out = self.ui(script)
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["close", "services", "close", "close", "main", "messages"])
        self.assertEqual(self.shown(s[0]), texts["zamknij_ostrzezenie"][0])
        diags = self.find(out, "diag ")
        self.assertIn("requests=1", diags[0])
        self.assertEqual(diags[1], diags[0])   # WSTECZ: bez zmian
        self.assertEqual(diags[2], diags[0])   # zła sekwencja: bez zmian
        self.assertIn("requests=0", diags[3])
        self.assertNotEqual(diags[3].split("epoch=")[1], diags[0].split("epoch=")[1])
        self.assertIn("log event closed (screen)", out)
        self.assertEqual(self.shown(s[5]), "")   # WIADOMOŚCI puste

    def test_lists_render_from_the_ram_index(self):
        # Lista WIADOMOŚCI i PRZEKAZANIE ZMIANY korzystają ze skrótu z indeksu w RAM: rysowanie nie czyta rekordów
        # własnych zgłoszeń z FRAM; treść komunikatu dekoduje się raz na rekord.
        script = self.HOSTED + self.CREATE * 3 + ["in " + compact([1, 4, self.rid(77), 7, "Komunikat"]), "K OK 0", "K DOWN 0",
                                                  "K OK 0", "R", "B", "R", "B", "K OK 0", "R", "B", "K BACK 0", "K BACK 0",
                                                  "K DOWN 0", "K DOWN 0", "K OK 0"] + ["K DOWN 0"] * 15 + ["K OK 0", "R", "B", "R", "B"]
        out = self.ui(script)
        s = self.screens(out)
        self.assertEqual([x[0] for x in s], ["messages", "messages", "item", "handover", "handover"])
        reads = [int(line.split()[1]) for line in out if line.startswith("read ")]
        self.assertEqual(reads[1], 0)            # ponowne rysowanie listy: treść z pamięci ostatniej pozycji
        self.assertGreaterEqual(reads[2], 512)   # otwarcie oznacza jako przeczytany: rekord czytany od nowa
        self.assertEqual(reads[3:], [0, 0])      # PRZEKAZANIE ZMIANY: wyłącznie indeks w RAM

    # --- SA1 -----------------------------------------------------------------

    MID = "0123456789abcdef0123456789abcdef"
    SHAPES = (
        [1, 0, MID, 65535, 9, 999, "ś" * 32, "ł" * 48, 2],
        [1, 1, MID, 7, 1, 1],
        [1, 2, MID, 7, 2147483647, 6],
        [1, 3, MID, 7, 5, "ż" * 48],
        [1, 4, MID, 2147483647, "ż" * 96],
        [1, 5, MID, 0, 9, 1, "Szkoła, wejście B", "test", 0],
    )

    def sa1(self, value):
        wire = json.dumps(value, ensure_ascii=False, separators=(",", ":")) if not isinstance(value, str) else value
        line = subprocess.run([str(self.binary), "sa1", wire], capture_output=True, text=True, check=True).stdout.rstrip("\n")
        return line.split(" ", 2) if line.startswith("ok") else line.split(" ", 1)

    def test_sa1_every_shape_matches_model_encoding(self):
        for value in self.SHAPES:
            out = self.sa1(value)
            self.assertEqual(out[0], "ok", value)
            self.assertEqual(out[2].encode(), encode_message(value), value)
            self.assertLessEqual(int(out[1]), MAX_CONTENT)
        # Zapis z \u i spacjami daje tę samą postać kanoniczną.
        loose = json.dumps(self.SHAPES[5], ensure_ascii=True, separators=(", ", ": "))
        self.assertEqual(self.sa1(loose)[2].encode(), encode_message(self.SHAPES[5]))

    def test_sa1_rejections_match_model(self):
        cases = [
            ([1, 0, "x" * 32, 0, 1, 1, "a", "", 0], "Invalid message id"),
            ([1, 0, self.MID, 0, 1, 1, "a", "", 0, 0], "Invalid message arity"),
            ([1, 2, self.MID, 0, 1, 2], "Invalid integer"),           # STATUS event 1
            ([1, 2, self.MID, 0, 2, 7], "Invalid integer"),           # state 7
            ([1, 1, self.MID, 0, True, 1], "Invalid integer"),        # bool
            ([1, 0, self.MID, 0, 1, 1, "", "", 0], "Invalid UTF-8 text size"),
            ([1, 0, self.MID, 0, 1, 1, "a", "ł" * 49, 0], "Invalid UTF-8 text size"),
            ([1, 3, self.MID, 0, 1, 'a"b'], "Quotation mark or backslash"),
            ([1, 3, self.MID, 0, 1, "a\\b"], "Quotation mark or backslash"),
            ([1, 3, self.MID, 0, 1, "a​b"], "Control, format, separator, private or unassigned character"),
            ([1, 3, self.MID, 0, 1, "a b"], "Control, format, separator, private or unassigned character"),
            ([1, 3, self.MID, 0, 1, "ab"], "Control, format, separator, private or unassigned character"),
            ([1, 3, self.MID, 0, 1, "a\u0007b"], "Control, format, separator, private or unassigned character"),
            ([1, 3, self.MID, 0, 1, "a­b"], "Control, format, separator, private or unassigned character"),
            ({"a": 1}, "Expected message array"),
            ([1, 0, self.MID, 0.0, 1, 1, "a", "", 0], "Invalid integer"),
            ([1, 4, self.MID, 1, "ż" * 96 + "x"], "Invalid UTF-8 text size"),
        ]
        for value, reason in cases:
            self.assertEqual(self.sa1(value), ["err", reason], value)
        self.assertEqual(self.sa1(" " * (MAX_CONTENT + 1)), ["err", "Content too large"])

    def test_button_configuration_matches_model(self):
        self.assertEqual(self.run_harness("config", "ś" * 32, "Potrzeba ustała", "ł" * 48),
                         ["ok", str(check_button_configuration("ś" * 32, ("Potrzeba ustała", "ł" * 48)))])
        self.assertEqual(self.run_harness("config", "Testowa 10", "ł" * 49)[0], "err")
        self.assertEqual(self.run_harness("config", 'Testowa "10"')[0], "err")


CRYPTO = ROOT / "firmware" / ".pio" / "stack" / "Crypto"
WICI_UNITS = sorted(path.name for path in SRC.glob("wici_*.cpp"))


@unittest.skipUnless(shutil.which("g++") and (CRYPTO / ".wici-stamp").exists(),
                     "g++ or pinned Crypto sources unavailable")
class WiciLinkUnits(unittest.TestCase):
    """WICI-Link units: warning-free under g++ like the MCU toolchains."""

    def test_units_compile_without_gcc_warnings(self):
        # g++ adds -Wclass-memaccess to -Wall; clang has no equivalent.
        for unit in WICI_UNITS:
            built = subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{SRC}",
                                    "-isystem", str(CRYPTO), "-c", str(SRC / unit), "-o", os.devnull],
                                   capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, f"{unit}: {built.stderr[-2000:]}")


if __name__ == "__main__":
    unittest.main()
