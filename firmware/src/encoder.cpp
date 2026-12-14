#include "encoder.h"
#include "config.h"
#include <driver/gpio.h>

EncoderInput* EncoderInput::_instance = nullptr;

// Gray-code quadrature transition table indexed by (prevAB << 2) | curAB
static const int8_t kQuadTable[16] = {
    0, -1,  1,  0,
    1,  0,  0, -1,
   -1,  0,  0,  1,
    0,  1, -1,  0,
};

void IRAM_ATTR EncoderInput::isrRouter() {
    if (_instance != nullptr) {
        _instance->handleEdge();
    }
}

void IRAM_ATTR EncoderInput::handleEdge() {
    const uint8_t a = static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(_pinA)));
    const uint8_t b = static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(_pinB)));
    const uint8_t cur = static_cast<uint8_t>((a << 1) | b);
    const uint8_t idx = static_cast<uint8_t>(((_prevAB & 0x03) << 2) | cur);

    portENTER_CRITICAL_ISR(&_mux);
    _rawTicks += kQuadTable[idx];
    _prevAB = cur;
    portEXIT_CRITICAL_ISR(&_mux);
}

void EncoderInput::begin(uint8_t pinA, uint8_t pinB, uint8_t pinBtn) {
    _pinA = pinA;
    _pinB = pinB;
    _pinBtn = pinBtn;
    _instance = this;

    // Configure push button (e.g. onboard BOOT button on GPIO 0, active LOW -> GND)
    pinMode(_pinBtn, INPUT_PULLUP);
    const bool pressed = (digitalRead(_pinBtn) == LOW);
    _rawBtn = pressed;
    _stableBtn = pressed;
    _lastEdgeMs = millis();

#if ENABLE_ROTARY_ENCODER
    pinMode(_pinA, INPUT_PULLUP);
    pinMode(_pinB, INPUT_PULLUP);

    const uint8_t a = static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(_pinA)));
    const uint8_t b = static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(_pinB)));
    _prevAB = static_cast<uint8_t>((a << 1) | b);

    attachInterrupt(digitalPinToInterrupt(_pinA), EncoderInput::isrRouter, CHANGE);
    attachInterrupt(digitalPinToInterrupt(_pinB), EncoderInput::isrRouter, CHANGE);
#endif
}

void EncoderInput::update(uint32_t now) {
    // Active LOW push button with non-blocking debounce
    const bool reading = (digitalRead(_pinBtn) == LOW);
    if (reading != _rawBtn) {
        _rawBtn = reading;
        _lastEdgeMs = now;
    }

    if (static_cast<uint32_t>(now - _lastEdgeMs) >= BTN_DEBOUNCE_MS) {
        if (_stableBtn != _rawBtn) {
            _stableBtn = _rawBtn;
            if (_stableBtn) {
                // Button pressed
                _pressStartMs = now;
                _longFired = false;
                if (_clickCount > 0 &&
                    static_cast<uint32_t>(now - _lastReleaseMs) >= BTN_MULTI_CLICK_GAP_MS) {
                    _clickCount = 0;
                }
            } else {
                // Button released
                _lastReleaseMs = now;
                if (!_longFired) {
                    _singleClickEvent = true;
                    _clickCount++;
                    if (_clickCount >= 3) {
                        _tripleClickEvent = true;
                        _clickCount = 0;
                    }
                }
            }
        }
    }

    // Long press detection while held down
    if (_stableBtn && !_longFired) {
        if (static_cast<uint32_t>(now - _pressStartMs) >= BTN_LONG_PRESS_MS) {
            _longFired = true;
            _clickCount = 0;
            _longPressEvent = true;
        }
    }

    // Expire pending multi-click series when idle beyond gap window
    if (!_stableBtn && _clickCount > 0) {
        if (static_cast<uint32_t>(now - _lastReleaseMs) >= BTN_MULTI_CLICK_GAP_MS) {
            _clickCount = 0;
        }
    }
}

int32_t EncoderInput::takeSteps() {
#if !ENABLE_ROTARY_ENCODER
    return 0;
#else
    int32_t ticks = 0;
    portENTER_CRITICAL(&_mux);
    ticks = _rawTicks;
    _rawTicks = 0;
    portEXIT_CRITICAL(&_mux);

    _stepRemainder += ticks;
    const int32_t detents = _stepRemainder / ENC_STEPS_PER_DETENT;
    _stepRemainder -= detents * ENC_STEPS_PER_DETENT;
    return detents;
#endif
}

bool EncoderInput::takeSingleClick() {
    const bool val = _singleClickEvent;
    _singleClickEvent = false;
    return val;
}

bool EncoderInput::takeLongPress() {
    const bool val = _longPressEvent;
    _longPressEvent = false;
    return val;
}

bool EncoderInput::takeTripleClick() {
    const bool val = _tripleClickEvent;
    _tripleClickEvent = false;
    return val;
}
