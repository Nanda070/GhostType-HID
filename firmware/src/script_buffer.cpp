#include "script_buffer.h"
#include "config.h"
#include "json_alloc.h"

#include <USBHIDKeyboard.h>
#include <cstring>

SpiRamAllocator spiRamAllocator;

uint16_t ScriptBuffer::clampWpm(int32_t wpm) {
    int32_t rounded = ((wpm + (WPM_STEP / 2)) / WPM_STEP) * WPM_STEP;
    if (rounded < WPM_MIN) {
        rounded = WPM_MIN;
    } else if (rounded > WPM_MAX) {
        rounded = WPM_MAX;
    }
    return static_cast<uint16_t>(rounded);
}

bool ScriptBuffer::begin() {
    _opsCap = SCRIPT_MAX_OPS;
    _textCap = SCRIPT_MAX_TEXT_BYTES;

    _ops = static_cast<Op*>(ps_malloc(static_cast<size_t>(_opsCap) * sizeof(Op)));
    _textPool = static_cast<char*>(ps_malloc(static_cast<size_t>(_textCap)));

    if (!_ops || !_textPool) {
        if (_ops) {
            free(_ops);
            _ops = nullptr;
        }
        if (_textPool) {
            free(_textPool);
            _textPool = nullptr;
        }
        // Fallback to reduced internal heap buffers if PSRAM is unavailable.
        _opsCap = SCRIPT_MAX_OPS / 16;
        _textCap = SCRIPT_MAX_TEXT_BYTES / 16;
        _ops = static_cast<Op*>(malloc(static_cast<size_t>(_opsCap) * sizeof(Op)));
        _textPool = static_cast<char*>(malloc(static_cast<size_t>(_textCap)));
        Serial.printf(
            "[buf] PSRAM unavailable, fallback heap ops=%lu text=%lu\n",
            static_cast<unsigned long>(_opsCap),
            static_cast<unsigned long>(_textCap)
        );
    } else {
        Serial.printf(
            "[buf] PSRAM allocated ops=%lu text=%lu bytes\n",
            static_cast<unsigned long>(_opsCap),
            static_cast<unsigned long>(_textCap)
        );
    }

    clear();
    return (_ops != nullptr && _textPool != nullptr);
}

void ScriptBuffer::clear() {
    _opCount = 0;
    _textUsed = 0;
    _totalUnits = 0;
    _loading = false;
    _loaded = false;
    _bufferId[0] = '\0';
}

void ScriptBuffer::beginLoad(
    const char* bufferId,
    TypingProfile profile,
    uint16_t wpm,
    const char* fmt,
    uint32_t totalUnits
) {
    clear();
    if (bufferId != nullptr) {
        strncpy(_bufferId, bufferId, sizeof(_bufferId) - 1);
        _bufferId[sizeof(_bufferId) - 1] = '\0';
    }
    if (fmt != nullptr) {
        strncpy(_format, fmt, sizeof(_format) - 1);
        _format[sizeof(_format) - 1] = '\0';
    }
    _profile = profile;
    _wpm = clampWpm(wpm);
    _totalUnits = totalUnits;
    _loading = true;
    _loaded = false;
}

void ScriptBuffer::finishLoad() {
    _loading = false;
    _loaded = true;
}

void ScriptBuffer::setSpeed(TypingProfile profile, uint16_t wpm) {
    _profile = profile;
    _wpm = clampWpm(wpm);
}

uint8_t ScriptBuffer::mapKeyName(const char* name) {
    if (!name) {
        return 0;
    }
    if (strcmp(name, "ENTER") == 0) return KEY_RETURN;
    if (strcmp(name, "TAB") == 0) return KEY_TAB;
    if (strcmp(name, "BACKSPACE") == 0) return KEY_BACKSPACE;
    if (strcmp(name, "ESC") == 0) return KEY_ESC;
    if (strcmp(name, "DELETE") == 0) return KEY_DELETE;
    if (strcmp(name, "HOME") == 0) return KEY_HOME;
    if (strcmp(name, "END") == 0) return KEY_END;
    if (strcmp(name, "UP") == 0) return KEY_UP_ARROW;
    if (strcmp(name, "DOWN") == 0) return KEY_DOWN_ARROW;
    if (strcmp(name, "LEFT") == 0) return KEY_LEFT_ARROW;
    if (strcmp(name, "RIGHT") == 0) return KEY_RIGHT_ARROW;
    if (strcmp(name, "SPACE") == 0) return static_cast<uint8_t>(' ');
    return 0;
}

bool ScriptBuffer::append(JsonArrayConst cmds, const char*& err) {
    err = nullptr;
    if (!_ops || !_textPool) {
        err = "buffer_full";
        return false;
    }

    for (JsonVariantConst item : cmds) {
        if (!item.is<JsonObjectConst>()) {
            err = "bad_command";
            return false;
        }
        JsonObjectConst obj = item.as<JsonObjectConst>();
        const char* kind = obj["c"] | "";

        if (_opCount >= _opsCap) {
            err = "buffer_full";
            return false;
        }

        if (strcmp(kind, "type_text") == 0) {
            const char* v = obj["v"] | static_cast<const char*>(nullptr);
            if (!v) {
                err = "bad_command";
                return false;
            }
            const size_t len = strlen(v);
            if (len > 512) {
                err = "bad_command";
                return false;
            }
            for (size_t i = 0; i < len; ++i) {
                const uint8_t ch = static_cast<uint8_t>(v[i]);
                if (ch < 0x20 || ch > 0x7E) {
                    err = "bad_command";
                    return false;
                }
            }
            if (_textUsed + len > _textCap) {
                err = "buffer_full";
                return false;
            }
            const uint32_t offset = _textUsed;
            if (len > 0) {
                memcpy(_textPool + offset, v, len);
                _textUsed += static_cast<uint32_t>(len);
            }
            _ops[_opCount++] = Op{
                OP_TEXT,
                0,
                0,
                0,
                offset,
                static_cast<uint32_t>(len),
            };
        } else if (strcmp(kind, "key_press") == 0) {
            const char* keyName = obj["k"] | "";
            const uint8_t keyCode = mapKeyName(keyName);
            const int32_t mods = obj["m"] | 0;
            const int32_t count = obj["n"] | 1;
            if (keyCode == 0 || mods < 0 || mods > 15 || count < 1) {
                err = "bad_command";
                return false;
            }
            _ops[_opCount++] = Op{
                OP_KEY,
                static_cast<uint8_t>(mods),
                keyCode,
                0,
                static_cast<uint32_t>(count),
                0,
            };
        } else if (strcmp(kind, "delay") == 0) {
            const int32_t ms = obj["ms"] | -1;
            if (ms < 0 || ms > 10000) {
                err = "bad_command";
                return false;
            }
            _ops[_opCount++] = Op{
                OP_DELAY,
                0,
                0,
                0,
                static_cast<uint32_t>(ms),
                0,
            };
        } else {
            err = "bad_command";
            return false;
        }
    }

    return true;
}
