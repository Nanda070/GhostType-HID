#include "hid_engine.h"
#include "config.h"

#include <USB.h>

const char* hidStateName(HidState state) {
    switch (state) {
        case HidState::IDLE:   return "idle";
        case HidState::LOADED: return "loaded";
        case HidState::TYPING: return "typing";
        case HidState::PAUSED: return "paused";
        case HidState::DONE:   return "done";
    }
    return "idle";
}

char HidEngine::unshiftedAscii(char ch) {
    if (ch >= 'A' && ch <= 'Z') {
        return static_cast<char>(ch + ('a' - 'A'));
    }
    switch (ch) {
        case '!': return '1';
        case '@': return '2';
        case '#': return '3';
        case '$': return '4';
        case '%': return '5';
        case '^': return '6';
        case '&': return '7';
        case '*': return '8';
        case '(': return '9';
        case ')': return '0';
        case '_': return '-';
        case '+': return '=';
        case '{': return '[';
        case '}': return ']';
        case '|': return '\\';
        case ':': return ';';
        case '"': return '\'';
        case '<': return ',';
        case '>': return '.';
        case '?': return '/';
        case '~': return '`';
        default:  return ch;
    }
}

void HidEngine::begin(ScriptBuffer* buffer) {
    _buf = buffer;
    _wpm = WPM_DEFAULT;
    _profile = PROFILE_FAST;
    _keyboard.begin();
    USB.begin();
}

void HidEngine::onBufferLoaded() {
    if (!_buf) {
        return;
    }
    _profile = _buf->profile();
    _wpm = _buf->wpm();
    _opIndex = 0;
    _subIndex = 0;
    _unitsDone = 0;
    _lastBucket = -1;
    _phase = Phase::PRESS;
    _activeMods = 0;
    _activeKey = 0;
    _pauseRequested = false;
    _state = HidState::LOADED;
    if (_onStateChange) {
        _onStateChange();
    }
}

bool HidEngine::start(uint32_t now) {
    if (!_buf || !_buf->loaded()) {
        return false;
    }
    if (_state == HidState::TYPING) {
        _pauseRequested = false;
        return true;
    }
    if (_state == HidState::PAUSED) {
        _pauseRequested = false;
        _state = HidState::TYPING;
        _nextAt = now;
        if (_onStateChange) {
            _onStateChange();
        }
        return true;
    }
    if (_state == HidState::LOADED || _state == HidState::DONE) {
        _opIndex = 0;
        _subIndex = 0;
        _unitsDone = 0;
        _lastBucket = 0;
        _phase = Phase::PRESS;
        _activeMods = 0;
        _activeKey = 0;
        _pauseRequested = false;
        _state = HidState::TYPING;
        _nextAt = now;
        if (_onProgress) {
            _onProgress(0);
        }
        if (_onStateChange) {
            _onStateChange();
        }
        return true;
    }
    return false;
}

void HidEngine::pause() {
    if (_state == HidState::TYPING) {
        _pauseRequested = true;
    }
}

void HidEngine::stop() {
    _keyboard.releaseAll();
    _opIndex = 0;
    _subIndex = 0;
    _unitsDone = 0;
    _lastBucket = -1;
    _phase = Phase::PRESS;
    _activeMods = 0;
    _activeKey = 0;
    _pauseRequested = false;
    _state = HidState::IDLE;
    if (_onStateChange) {
        _onStateChange();
    }
}

void HidEngine::setProfile(TypingProfile profile, uint16_t wpm) {
    _profile = profile;
    _wpm = ScriptBuffer::clampWpm(wpm);
    if (_buf) {
        _buf->setSpeed(_profile, _wpm);
    }
}

uint32_t HidEngine::computeHoldMs() const {
    return (_profile == PROFILE_FAST) ? HID_FAST_HOLD_MS : HID_KEY_HOLD_MS;
}

uint32_t HidEngine::computeGapMs(uint8_t key, char ch) const {
    if (_profile == PROFILE_FAST) {
        return HID_FAST_GAP_MS;
    }
    const uint32_t interval = 60000UL / (static_cast<uint32_t>(_wpm) * 5UL);
    uint32_t gap = (interval > HID_KEY_HOLD_MS) ? (interval - HID_KEY_HOLD_MS) : HID_KEY_HOLD_MS;
    if (key == KEY_RETURN) {
        gap += SMOOTH_NEWLINE_PAUSE_MS;
    } else if (ch == ';' || ch == '{' || ch == '}') {
        gap += SMOOTH_BLOCK_PAUSE_MS;
    }
    return gap;
}

void HidEngine::pressModifiers(uint8_t mods) {
    if (mods & MOD_CTRL_BIT)  _keyboard.press(KEY_LEFT_CTRL);
    if (mods & MOD_SHIFT_BIT) _keyboard.press(KEY_LEFT_SHIFT);
    if (mods & MOD_ALT_BIT)   _keyboard.press(KEY_LEFT_ALT);
    if (mods & MOD_GUI_BIT)   _keyboard.press(KEY_LEFT_GUI);
}

void HidEngine::advanceCursor() {
    const Op& cur = _buf->op(_opIndex);
    _subIndex++;
    const uint32_t subLimit = (cur.kind == OP_TEXT) ? cur.b : cur.a;
    if (_subIndex >= subLimit) {
        _opIndex++;
        _subIndex = 0;
    }
}

void HidEngine::completeActiveUnit(uint32_t now) {
    _keyboard.releaseAll();
    _activeMods = 0;
    _activeKey = 0;
    _unitsDone++;
    maybeEmitProgress();
    advanceCursor();

    _phase = Phase::PRESS;
    _nextAt = now + _pendingGapMs;

    if (_pauseRequested) {
        _pauseRequested = false;
        _state = HidState::PAUSED;
        if (_onStateChange) {
            _onStateChange();
        }
        return;
    }
    if (_opIndex >= _buf->opCount()) {
        finishTyping();
    }
}

void HidEngine::maybeEmitProgress() {
    if (!_buf || !_onProgress) {
        return;
    }
    const uint32_t total = _buf->totalUnits();
    if (total == 0) {
        return;
    }
    const uint32_t pct = (_unitsDone * 100UL) / total;
    const int16_t bucket = static_cast<int16_t>((pct / 10UL) * 10UL);
    if (bucket > _lastBucket && bucket < 100) {
        _lastBucket = bucket;
        _onProgress(static_cast<uint8_t>(bucket));
    }
}

void HidEngine::finishTyping() {
    _keyboard.releaseAll();
    _activeMods = 0;
    _activeKey = 0;
    _state = HidState::DONE;
    _pauseRequested = false;
    _lastBucket = 100;
    if (_onProgress) {
        _onProgress(100);
    }
    if (_onDone) {
        _onDone();
    }
    if (_onStateChange) {
        _onStateChange();
    }
}

void HidEngine::update(uint32_t now) {
    if (_state != HidState::TYPING || !_buf) {
        return;
    }
    if (static_cast<int32_t>(now - _nextAt) < 0) {
        return;
    }

    if (_phase == Phase::KEY_PRESS) {
        _keyboard.press(_activeKey);
        _phase = Phase::KEY_RELEASE;
        _nextAt = now + computeHoldMs();
        return;
    }

    if (_phase == Phase::KEY_RELEASE) {
        if (_activeMods != 0) {
            // Release main key before releasing Shift/modifiers so Windows never drops or leaks Shift.
            _keyboard.release(_activeKey);
            _phase = Phase::MOD_RELEASE;
            _nextAt = now + HID_MOD_SETTLE_MS;
            return;
        }
        completeActiveUnit(now);
        return;
    }

    if (_phase == Phase::MOD_RELEASE) {
        completeActiveUnit(now);
        return;
    }

    // Phase::PRESS
    if (_pauseRequested) {
        _pauseRequested = false;
        _keyboard.releaseAll();
        _activeMods = 0;
        _activeKey = 0;
        _state = HidState::PAUSED;
        if (_onStateChange) {
            _onStateChange();
        }
        return;
    }

    while (_opIndex < _buf->opCount()) {
        const Op& cur = _buf->op(_opIndex);

        if (cur.kind == OP_DELAY) {
            _opIndex++;
            _subIndex = 0;
            _nextAt = now + cur.a;
            return;
        }

        if (cur.kind == OP_TEXT) {
            if (cur.b == 0) {
                _opIndex++;
                _subIndex = 0;
                continue;
            }
            const char ch = _buf->text(cur.a)[_subIndex];
            const char base = unshiftedAscii(ch);
            _pendingGapMs = computeGapMs(0, ch);
            if (base != ch) {
                _activeMods = MOD_SHIFT_BIT;
                _activeKey = static_cast<uint8_t>(base);
                _keyboard.press(KEY_LEFT_SHIFT);
                _phase = Phase::KEY_PRESS;
                _nextAt = now + HID_MOD_SETTLE_MS;
            } else {
                _activeMods = 0;
                _activeKey = static_cast<uint8_t>(ch);
                _keyboard.press(_activeKey);
                _phase = Phase::KEY_RELEASE;
                _nextAt = now + computeHoldMs();
            }
            return;
        }

        if (cur.kind == OP_KEY) {
            if (cur.a == 0) {
                _opIndex++;
                _subIndex = 0;
                continue;
            }
            _pendingGapMs = computeGapMs(cur.key, 0);
            _activeMods = cur.mods;
            _activeKey = cur.key;
            if (cur.mods != 0) {
                pressModifiers(cur.mods);
                _phase = Phase::KEY_PRESS;
                _nextAt = now + HID_MOD_SETTLE_MS;
            } else {
                _keyboard.press(_activeKey);
                _phase = Phase::KEY_RELEASE;
                _nextAt = now + computeHoldMs();
            }
            return;
        }

        _opIndex++;
        _subIndex = 0;
    }

    finishTyping();
}
