#include "haptics.h"
#include "config.h"

void Haptics::begin(uint8_t pin) {
    _pin = pin;
#if !ENABLE_HAPTICS
    _initialized = false;
    return;
#else
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcAttach(_pin, VIBRO_PWM_FREQ_HZ, VIBRO_PWM_RES_BITS);
#else
    ledcSetup(VIBRO_LEDC_CHANNEL, VIBRO_PWM_FREQ_HZ, VIBRO_PWM_RES_BITS);
    ledcAttachPin(_pin, VIBRO_LEDC_CHANNEL);
#endif
    _initialized = true;
    setMotor(false);
#endif
}

void Haptics::setMotor(bool on) {
    if (!_initialized) {
        return;
    }
    const uint32_t duty = on ? VIBRO_DUTY : 0;
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcWrite(_pin, duty);
#else
    ledcWrite(VIBRO_LEDC_CHANNEL, duty);
#endif
}

void Haptics::pulse(uint8_t count, uint16_t onMs, uint16_t offMs) {
    if (count == 0 || onMs == 0) {
        return;
    }
    if (_qCount >= QUEUE_CAP) {
        // Drop oldest queued pattern to keep latest feedback responsive.
        _qHead = static_cast<uint8_t>((_qHead + 1) % QUEUE_CAP);
        _qCount--;
    }
    _queue[_qTail] = Pattern{count, onMs, offMs};
    _qTail = static_cast<uint8_t>((_qTail + 1) % QUEUE_CAP);
    _qCount++;
}

bool Haptics::popNext() {
    if (_qCount == 0) {
        return false;
    }
    const Pattern p = _queue[_qHead];
    _qHead = static_cast<uint8_t>((_qHead + 1) % QUEUE_CAP);
    _qCount--;
    _remaining = p.count;
    _onMs = p.onMs;
    _offMs = p.offMs;
    return true;
}

void Haptics::update(uint32_t now) {
    if (!_initialized) {
        return;
    }

    switch (_phase) {
        case Phase::IDLE:
            if (popNext()) {
                setMotor(true);
                _phase = Phase::ON;
                _phaseStart = now;
            }
            break;

        case Phase::ON:
            if (static_cast<uint32_t>(now - _phaseStart) >= _onMs) {
                setMotor(false);
                if (_remaining > 0) {
                    _remaining--;
                }
                if (_remaining > 0) {
                    _phase = Phase::OFF;
                    _phaseStart = now;
                } else if (_qCount > 0) {
                    // Brief inter-pattern gap before next queued signal.
                    _phase = Phase::OFF;
                    _phaseStart = now;
                } else {
                    _phase = Phase::IDLE;
                }
            }
            break;

        case Phase::OFF:
            if (static_cast<uint32_t>(now - _phaseStart) >= _offMs) {
                if (_remaining > 0) {
                    setMotor(true);
                    _phase = Phase::ON;
                    _phaseStart = now;
                } else if (popNext()) {
                    setMotor(true);
                    _phase = Phase::ON;
                    _phaseStart = now;
                } else {
                    _phase = Phase::IDLE;
                }
            }
            break;
    }
}

void Haptics::signalLoaded() {
    pulse(1, 120, 100);
}

void Haptics::signalCleared() {
    pulse(2, 100, 100);
}

void Haptics::signalDone() {
    pulse(2, 100, 100);
}

void Haptics::signalError() {
    pulse(3, 80, 100);
}
