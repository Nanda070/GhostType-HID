#pragma once

#include <Arduino.h>

class Haptics {
public:
    void begin(uint8_t pin);
    void pulse(uint8_t count, uint16_t onMs, uint16_t offMs = 100);
    void update(uint32_t now);

    void signalLoaded();
    void signalCleared();
    void signalDone();
    void signalError();

private:
    struct Pattern {
        uint8_t count;
        uint16_t onMs;
        uint16_t offMs;
    };

    enum class Phase : uint8_t {
        IDLE,
        ON,
        OFF,
    };

    static constexpr uint8_t QUEUE_CAP = 4;

    void setMotor(bool on);
    bool popNext();

    uint8_t _pin = 0;
    bool _initialized = false;

    Pattern _queue[QUEUE_CAP]{};
    uint8_t _qHead = 0;
    uint8_t _qTail = 0;
    uint8_t _qCount = 0;

    Phase _phase = Phase::IDLE;
    uint8_t _remaining = 0;
    uint16_t _onMs = 0;
    uint16_t _offMs = 0;
    uint32_t _phaseStart = 0;
};
