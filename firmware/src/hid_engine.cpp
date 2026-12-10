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

    if (_phase == Phase::RELEASE) {
        _keyboard.releaseAll();
        _unitsDone++;
        maybeEmitProgress();

        // Advance cursor after releasing the key
        const Op& cur = _buf->op(_opIndex);
        _subIndex++;
        const uint32_t subLimit = (cur.kind == OP_TEXT) ? cur.b : cur.a;
        if (_subIndex >= subLimit) {
            _opIndex++;
            _subIndex = 0;
        }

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
        return;
    }

    // Phase::PRESS
    if (_pauseRequested) {
        _pauseRequested = false;
        _keyboard.releaseAll();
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
            _keyboard.press(static_cast<uint8_t>(ch));
            _pendingGapMs = computeGapMs(0, ch);
            _phase = Phase::RELEASE;
            _nextAt = now + computeHoldMs();
            return;
        }

        if (cur.kind == OP_KEY) {
            if (cur.a == 0) {
                _opIndex++;
                _subIndex = 0;
                continue;
            }
            pressModifiers(cur.mods);
            _keyboard.press(cur.key);
            _pendingGapMs = computeGapMs(cur.key, 0);
            _phase = Phase::RELEASE;
            _nextAt = now + computeHoldMs();
            return;
        }

        _opIndex++;
        _subIndex = 0;
    }

    finishTyping();
}
