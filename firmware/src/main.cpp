#include <Arduino.h>
#include <ArduinoJson.h>
#include <WiFi.h>
#include <cstring>

#include "config.h"
#include "encoder.h"
#include "haptics.h"
#include "hid_engine.h"
#include "json_alloc.h"
#include "script_buffer.h"
#include "ws_link.h"

static Haptics haptics;
static EncoderInput encoder;
static ScriptBuffer scriptBuf;
static HidEngine hid;
static WsLink wsLink;

static uint32_t lastKeepaliveMs = 0;

static const char* currentStateStr() {
    if (scriptBuf.loading()) {
        return "loading";
    }
    return hidStateName(hid.state());
}

static const char* profileName(TypingProfile profile) {
    return (profile == PROFILE_SMOOTH) ? "smooth" : "fast";
}

static void sendTelemetry(uint32_t now) {
    if (!wsLink.connected()) {
        return;
    }
    JsonDocument doc(&spiRamAllocator);
    doc["type"] = "telemetry";
    doc["fw"] = FW_VERSION;
    doc["uptime_ms"] = now;
    doc["free_psram"] = ESP.getFreePsram();
    doc["psram_size"] = ESP.getPsramSize();
    doc["free_heap"] = ESP.getFreeHeap();
    doc["rssi"] = WiFi.RSSI();
    doc["state"] = currentStateStr();
    doc["buffer_id"] = scriptBuf.bufferId();
    doc["profile"] = profileName(hid.profile());
    doc["wpm"] = hid.wpm();
    doc["units_total"] = scriptBuf.totalUnits();
    doc["units_done"] = hid.unitsDone();
    if (wsLink.send(doc)) {
        lastKeepaliveMs = now;
    }
}

static void sendProgress(uint8_t percent) {
    if (!wsLink.connected()) {
        return;
    }
    JsonDocument doc(&spiRamAllocator);
    doc["type"] = "progress";
    doc["buffer_id"] = scriptBuf.bufferId();
    doc["percent"] = percent;
    doc["state"] = currentStateStr();
    wsLink.send(doc);
}

static void sendAck(
    const char* ref,
    const char* cmd,
    bool ok,
    const char* errMsg = nullptr,
    bool includeBufferStats = false,
    bool includeTs = false,
    int64_t ts = 0
) {
    if (!wsLink.connected()) {
        return;
    }
    JsonDocument doc(&spiRamAllocator);
    doc["type"] = "ack";
    doc["ref"] = ref ? ref : "";
    doc["cmd"] = cmd ? cmd : "";
    doc["ok"] = ok;
    if (errMsg) {
        doc["error"] = errMsg;
    } else {
        doc["error"] = nullptr;
    }
    doc["state"] = currentStateStr();
    if (includeBufferStats) {
        doc["ops"] = scriptBuf.opCount();
        doc["units"] = scriptBuf.totalUnits();
    }
    if (includeTs) {
        doc["ts"] = ts;
    }
    wsLink.send(doc);
}

static void handleCommand(JsonDocument& doc) {
    const uint32_t now = millis();
    const char* type = doc["type"] | "";
    const char* id = doc["id"] | "";

    if (strcmp(type, "load_buffer") == 0) {
        const HidState st = hid.state();
        if (st == HidState::TYPING || st == HidState::PAUSED) {
            sendAck(id, "load_buffer", false, "busy");
            return;
        }

        const int32_t chunkIndex = doc["chunk_index"] | 0;
        const int32_t chunkCount = doc["chunk_count"] | 1;
        if (!doc["commands"].is<JsonArrayConst>()) {
            sendAck(id, "load_buffer", false, "bad_command");
            return;
        }

        if (chunkIndex == 0) {
            const char* bufferId = doc["buffer_id"] | "";
            const char* profStr = doc["profile"] | "fast";
            const TypingProfile prof =
                (strcmp(profStr, "smooth") == 0) ? PROFILE_SMOOTH : PROFILE_FAST;
            const uint16_t wpm = static_cast<uint16_t>(doc["wpm"] | WPM_DEFAULT);
            const char* fmt = doc["format"] | "ide";
            const uint32_t totalUnits = doc["total_units"] | 0U;
            scriptBuf.beginLoad(bufferId, prof, wpm, fmt, totalUnits);
        }

        const char* err = nullptr;
        JsonArrayConst cmds = doc["commands"].as<JsonArrayConst>();
        if (!scriptBuf.append(cmds, err)) {
            scriptBuf.clear();
            hid.stop();
            sendAck(id, "load_buffer", false, err ? err : "bad_command");
            return;
        }

        if (chunkIndex >= chunkCount - 1) {
            scriptBuf.finishLoad();
            hid.onBufferLoaded();
            haptics.signalLoaded();
            sendAck(id, "load_buffer", true, nullptr, true, false, 0);
            sendTelemetry(now);
        } else {
            sendAck(id, "load_buffer", true);
        }
        return;
    }

    if (strcmp(type, "start") == 0) {
        const HidState before = hid.state();
        if (!hid.start(now)) {
            sendAck(id, "start", false, "empty");
            return;
        }
        if (before != HidState::TYPING) {
            haptics.signalLoaded();
        }
        sendAck(id, "start", true);
        sendTelemetry(now);
        return;
    }

    if (strcmp(type, "pause") == 0) {
        hid.pause();
        sendAck(id, "pause", true);
        return;
    }

    if (strcmp(type, "clear") == 0) {
        scriptBuf.clear();
        hid.stop();
        haptics.signalCleared();
        sendAck(id, "clear", true);
        sendTelemetry(now);
        return;
    }

    if (strcmp(type, "set_speed") == 0) {
        const char* profStr = doc["profile"] | profileName(hid.profile());
        TypingProfile prof = hid.profile();
        if (strcmp(profStr, "fast") == 0) {
            prof = PROFILE_FAST;
        } else if (strcmp(profStr, "smooth") == 0) {
            prof = PROFILE_SMOOTH;
        } else {
            sendAck(id, "set_speed", false, "bad_command");
            return;
        }
        const int32_t reqWpm = doc["wpm"] | static_cast<int32_t>(hid.wpm());
        hid.setProfile(prof, static_cast<uint16_t>(reqWpm));
        sendAck(id, "set_speed", true);
        sendTelemetry(now);
        return;
    }

    if (strcmp(type, "ping") == 0) {
        const int64_t ts = doc["ts"] | 0LL;
        sendAck(id, "ping", true, nullptr, false, true, ts);
        return;
    }

    sendAck(id, type, false, "bad_command");
}

void setup() {
    neopixelWrite(48, 0, 0, 0);
    neopixelWrite(38, 0, 0, 0);

    Serial.begin(115200);
    Serial.printf("\n[boot] ESP32-HID-Bridge fw=%s PSRAM=%lu bytes\n",
                  FW_VERSION,
                  static_cast<unsigned long>(ESP.getPsramSize()));

    haptics.begin(PIN_VIBRO);
    encoder.begin(PIN_ENC_A, PIN_ENC_B, PIN_ENC_BTN);
    scriptBuf.begin();
    hid.begin(&scriptBuf);

    hid.setProgressCallback([](uint8_t percent) {
        sendProgress(percent);
    });
    hid.setDoneCallback([]() {
        haptics.signalDone();
        Serial.println("[hid] Typing complete");
    });
    hid.setStateChangeCallback([]() {
        sendTelemetry(millis());
    });

    wsLink.setConnectedCallback([]() {
        sendTelemetry(millis());
    });
    wsLink.setMessageCallback([](JsonDocument& doc) {
        handleCommand(doc);
    });
    wsLink.setNetErrorCallback([]() {
        haptics.signalError();
    });
    wsLink.setAuthErrorCallback([]() {
        haptics.signalError();
    });

    wsLink.begin();
    lastKeepaliveMs = millis();
}

void loop() {
    const uint32_t now = millis();

    wsLink.update(now);
    encoder.update(now);

    // Single click (BOOT / button): start / pause / resume HID typing
    if (encoder.takeSingleClick()) {
        const HidState st = hid.state();
        if (st == HidState::TYPING) {
            hid.pause();
            Serial.println("[btn] Single click -> pause");
        } else if (st == HidState::LOADED || st == HidState::DONE || st == HidState::PAUSED) {
            if (hid.start(now)) {
                haptics.signalLoaded();
                Serial.println("[btn] Single click -> start/resume");
            }
        } else {
            Serial.println("[btn] Single click ignored (buffer empty)");
        }
    }

    // Long press (>= 1500 ms): cancel/stop typing and clear buffer
    if (encoder.takeLongPress()) {
        scriptBuf.clear();
        hid.stop();
        haptics.signalCleared();
        sendTelemetry(now);
        Serial.println("[btn] Long press -> cancel/clear");
    }

    // Triple click (< 400 ms): clear PSRAM buffer + 2 haptic pulses
    if (encoder.takeTripleClick()) {
        scriptBuf.clear();
        hid.stop();
        haptics.signalCleared();
        sendTelemetry(now);
        Serial.println("[btn] Triple click -> buffer cleared");
    }

    // Rotary steps during typing/paused: adjust target smooth WPM (40..180, step 10)
    const int32_t steps = encoder.takeSteps();
    if (steps != 0) {
        const HidState st = hid.state();
        if (st == HidState::TYPING || st == HidState::PAUSED) {
            const int32_t target = static_cast<int32_t>(hid.wpm()) + (steps * WPM_STEP);
            hid.setProfile(PROFILE_SMOOTH, ScriptBuffer::clampWpm(target));
            sendTelemetry(now);
            Serial.printf("[enc] Speed -> smooth %u WPM\n", hid.wpm());
        }
    }

    hid.update(now);
    haptics.update(now);

    // iOS Personal Hotspot keep-alive: send application-level telemetry every 15s
    if (wsLink.connected() &&
        static_cast<uint32_t>(now - lastKeepaliveMs) >= KEEPALIVE_INTERVAL_MS) {
        sendTelemetry(now);
    }
}
