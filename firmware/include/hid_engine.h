#pragma once

#include <Arduino.h>
#include <USBHIDKeyboard.h>
#include <functional>

#include "script_buffer.h"

enum class HidState : uint8_t {
    IDLE,
    LOADED,
    TYPING,
    PAUSED,
    DONE,
};

const char* hidStateName(HidState state);

class HidEngine {
public:
    using ProgressCb = std::function<void(uint8_t percent)>;
    using VoidCb = std::function<void()>;

    void begin(ScriptBuffer* buffer);
    void update(uint32_t now);

    void onBufferLoaded();
    bool start(uint32_t now);
    void pause();
    void stop();

    void setProfile(TypingProfile profile, uint16_t wpm);

    HidState state() const { return _state; }
    TypingProfile profile() const { return _profile; }
    uint16_t wpm() const { return _wpm; }
    uint32_t unitsDone() const { return _unitsDone; }

    void setProgressCallback(ProgressCb cb) { _onProgress = std::move(cb); }
    void setDoneCallback(VoidCb cb) { _onDone = std::move(cb); }
    void setStateChangeCallback(VoidCb cb) { _onStateChange = std::move(cb); }

private:
    enum class Phase : uint8_t {
        PRESS,
        KEY_PRESS,
        KEY_RELEASE,
        MOD_RELEASE,
    };

    uint32_t computeHoldMs() const;
    uint32_t computeGapMs(uint8_t key, char ch) const;
    void pressModifiers(uint8_t mods);
    static char unshiftedAscii(char ch);
    void advanceCursor();
    void completeActiveUnit(uint32_t now);
    void maybeEmitProgress();
    void finishTyping();

    USBHIDKeyboard _keyboard;
    ScriptBuffer* _buf = nullptr;

    HidState _state = HidState::IDLE;
    TypingProfile _profile = PROFILE_FAST;
    uint16_t _wpm = 80;

    uint32_t _opIndex = 0;
    uint32_t _subIndex = 0;
    uint32_t _unitsDone = 0;
    int16_t _lastBucket = -1;

    Phase _phase = Phase::PRESS;
    uint32_t _nextAt = 0;
    uint32_t _pendingGapMs = 8;
    uint8_t _activeMods = 0;
    uint8_t _activeKey = 0;
    bool _pauseRequested = false;

    ProgressCb _onProgress;
    VoidCb _onDone;
    VoidCb _onStateChange;
};
