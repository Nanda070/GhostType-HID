#pragma once

#include <Arduino.h>

class EncoderInput {
public:
    void begin(uint8_t pinA, uint8_t pinB, uint8_t pinBtn);
    void update(uint32_t now);

    int32_t takeSteps();
    bool takeSingleClick();
    bool takeLongPress();
    bool takeTripleClick();

private:
    static void IRAM_ATTR isrRouter();
    void IRAM_ATTR handleEdge();

    static EncoderInput* _instance;

    uint8_t _pinA = 0;
    uint8_t _pinB = 0;
    uint8_t _pinBtn = 0;

    volatile int32_t _rawTicks = 0;
    volatile uint8_t _prevAB = 0;
    portMUX_TYPE _mux = portMUX_INITIALIZER_UNLOCKED;

    int32_t _stepRemainder = 0;

    // Button debounce & gesture state machine (active LOW)
    bool _rawBtn = false;
    bool _stableBtn = false;
    uint32_t _lastEdgeMs = 0;
    uint32_t _pressStartMs = 0;
    uint32_t _lastReleaseMs = 0;
    bool _longFired = false;
    uint8_t _clickCount = 0;

    bool _singleClickEvent = false;
    bool _longPressEvent = false;
    bool _tripleClickEvent = false;
};
