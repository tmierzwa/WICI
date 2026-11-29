// SPDX-License-Identifier: MIT
#include "converter.h"

#include <string.h>

namespace converter {

namespace {

// Czas do chwili at [ms]; minęła albo jest teraz: 0. Różnica odporna na przejście millis() przez zero.
uint32_t until(uint32_t now, uint32_t at) {
    const int32_t left = static_cast<int32_t>(at - now);
    return left > 0 ? static_cast<uint32_t>(left) : 0;
}

}  // namespace

const char* modeName(Mode mode) {
    switch (mode) {
        case Mode::PWM: return "pwm";
        case Mode::BURST: return "burst";
        default: return "auto";
    }
}

bool parseMode(const char* word, Mode& mode) {
    const Mode modes[] = {Mode::AUTO, Mode::PWM, Mode::BURST};
    for (Mode m : modes)
        if (!strcmp(word, modeName(m))) {
            mode = m;
            return true;
        }
    return false;
}

void Supply::sound(uint32_t now, uint32_t ms) {
    // Kolejny dźwięk zaczyna się po końcu bieżącego (kolejka zadania tone()).
    const uint32_t start = sounding_ && until(now, soundEndMs_) > 0 ? soundEndMs_ : now;
    if (!ms && start == now) return;  // noTone bez dźwięku: nic do zakończenia
    soundEndMs_ = start + ms;
    sounding_ = true;
}

bool Supply::expire(uint32_t now) {
    if (!sounding_ || until(now, soundEndMs_ + SOUND_MARGIN_MS) > 0) return false;
    sounding_ = false;
    return true;
}

uint32_t Supply::untilMs(uint32_t now) const {
    return sounding_ ? until(now, soundEndMs_ + SOUND_MARGIN_MS) : NEVER;
}

}  // namespace converter
