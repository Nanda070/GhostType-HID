#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>

enum OpKind : uint8_t {
    OP_TEXT = 0,
    OP_KEY = 1,
    OP_DELAY = 2,
};

enum TypingProfile : uint8_t {
    PROFILE_FAST = 0,
    PROFILE_SMOOTH = 1,
};

static constexpr uint8_t MOD_CTRL_BIT = 1;
static constexpr uint8_t MOD_SHIFT_BIT = 2;
static constexpr uint8_t MOD_ALT_BIT = 4;
static constexpr uint8_t MOD_GUI_BIT = 8;

struct Op {
    uint8_t kind;
    uint8_t mods;
    uint8_t key;
    uint8_t _reserved;
    uint32_t a;  // OP_TEXT: text offset | OP_KEY: repeat count | OP_DELAY: ms
    uint32_t b;  // OP_TEXT: text length
};

class ScriptBuffer {
public:
    bool begin();
    void clear();

    void beginLoad(
        const char* bufferId,
        TypingProfile profile,
        uint16_t wpm,
        const char* fmt,
        uint32_t totalUnits
    );
    bool append(JsonArrayConst cmds, const char*& err);
    void finishLoad();

    uint32_t opCount() const { return _opCount; }
    const Op& op(uint32_t idx) const { return _ops[idx]; }
    const char* text(uint32_t offset) const { return _textPool + offset; }
    uint32_t totalUnits() const { return _totalUnits; }
    bool loaded() const { return _loaded; }
    bool loading() const { return _loading; }
    const char* bufferId() const { return _bufferId; }
    TypingProfile profile() const { return _profile; }
    uint16_t wpm() const { return _wpm; }

    void setSpeed(TypingProfile profile, uint16_t wpm);

    static uint16_t clampWpm(int32_t wpm);

private:
    static uint8_t mapKeyName(const char* name);

    Op* _ops = nullptr;
    uint32_t _opsCap = 0;
    uint32_t _opCount = 0;

    char* _textPool = nullptr;
    uint32_t _textCap = 0;
    uint32_t _textUsed = 0;

    char _bufferId[40]{};
    char _format[8] = "ide";
    TypingProfile _profile = PROFILE_FAST;
    uint16_t _wpm = 80;
    uint32_t _totalUnits = 0;
    bool _loading = false;
    bool _loaded = false;
};
