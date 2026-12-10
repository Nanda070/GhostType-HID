#include "ws_link.h"
#include "config.h"
#include "json_alloc.h"

#include <WiFi.h>

void WsLink::begin() {
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(false);
    WiFi.setSleep(false);
    WiFi.setTxPower(WIFI_POWER_19_5dBm);
    WiFi.begin(WIFI_SSID, WIFI_PASS);

    _wifiUp = false;
    _wsConnected = false;
    _lastWifiAttempt = millis();
    _wsBackoff = WS_BACKOFF_MIN_MS;

    Serial.printf("[net] Connecting to Wi-Fi SSID '%s'...\n", WIFI_SSID);
}

void WsLink::startWebSocket() {
    _ws.disconnect();
    // Note: Links2004 WebSocketsClient TCP connect can briefly block up to socket timeout;
    // this is a known limitation of the underlying library.
#if WS_USE_SSL
    _ws.beginSSL(WS_HOST, WS_PORT, WS_PATH);
#else
    _ws.begin(WS_HOST, WS_PORT, WS_PATH);
#endif
    _ws.setExtraHeaders("Authorization: Bearer " DEVICE_AUTH_TOKEN);
    _ws.setReconnectInterval(_wsBackoff);
    _ws.enableHeartbeat(
        WS_HEARTBEAT_INTERVAL_MS,
        WS_HEARTBEAT_TIMEOUT_MS,
        WS_HEARTBEAT_FAILS
    );
    _ws.onEvent([this](WStype_t type, uint8_t* payload, size_t length) {
        this->handleWsEvent(type, payload, length);
    });
    Serial.printf("[ws] Connecting to %s:%d%s\n", WS_HOST, WS_PORT, WS_PATH);
}

void WsLink::update(uint32_t now) {
    if (WiFi.status() != WL_CONNECTED) {
        if (_wifiUp) {
            _wifiUp = false;
            _wsConnected = false;
            _ws.disconnect();
            Serial.println("[net] Wi-Fi lost");
            if (_onNetError) {
                _onNetError();
            }
        }
        // Aggressive non-blocking Wi-Fi reconnect every WIFI_RECONNECT_INTERVAL_MS (no deep sleep)
        if (static_cast<uint32_t>(now - _lastWifiAttempt) >= WIFI_RECONNECT_INTERVAL_MS) {
            Serial.printf("[net] Reconnecting Wi-Fi '%s'...\n", WIFI_SSID);
            WiFi.disconnect(false);
            WiFi.begin(WIFI_SSID, WIFI_PASS);
            _lastWifiAttempt = now;
        }
        return;
    }

    // Wi-Fi transition DOWN -> UP: re-apply radio settings and immediately start WebSocket
    if (!_wifiUp) {
        _wifiUp = true;
        WiFi.setSleep(false);
        WiFi.setTxPower(WIFI_POWER_19_5dBm);
        _wsBackoff = WS_BACKOFF_MIN_MS;
        Serial.printf(
            "[net] Wi-Fi connected, IP=%s RSSI=%d dBm\n",
            WiFi.localIP().toString().c_str(),
            WiFi.RSSI()
        );
        startWebSocket();
    }

    _ws.loop();
}

void WsLink::handleWsEvent(WStype_t type, uint8_t* payload, size_t length) {
    switch (type) {
        case WStype_CONNECTED:
            _wsConnected = true;
            _wsBackoff = WS_BACKOFF_MIN_MS;
            _ws.setReconnectInterval(_wsBackoff);
            Serial.println("[ws] Connected");
            if (_onConnected) {
                _onConnected();
            }
            break;

        case WStype_DISCONNECTED: {
            const bool wasConnected = _wsConnected;
            _wsConnected = false;
            _wsBackoff = (_wsBackoff * 2 <= WS_BACKOFF_MAX_MS)
                             ? (_wsBackoff * 2)
                             : WS_BACKOFF_MAX_MS;
            _ws.setReconnectInterval(_wsBackoff);
            Serial.printf("[ws] Disconnected (next retry %lu ms)\n",
                          static_cast<unsigned long>(_wsBackoff));
            if (wasConnected && _onNetError) {
                _onNetError();
            }
            break;
        }

        case WStype_TEXT: {
            JsonDocument doc(&spiRamAllocator);
            const DeserializationError err = deserializeJson(doc, payload, length);
            if (err) {
                Serial.printf("[ws] JSON parse error: %s\n", err.c_str());
                return;
            }
            const char* msgType = doc["type"] | "";
            if (strcmp(msgType, "error") == 0) {
                const char* code = doc["code"] | "";
                Serial.printf("[ws] Server error: %s\n", code);
                if (strcmp(code, "unauthorized") == 0) {
                    _wsBackoff = WS_BACKOFF_MAX_MS;
                    _ws.setReconnectInterval(_wsBackoff);
                    if (_onAuthError) {
                        _onAuthError();
                    }
                }
                return;
            }
            if (_onMessage) {
                _onMessage(doc);
            }
            break;
        }

        default:
            break;
    }
}

bool WsLink::send(JsonDocument& doc) {
    if (!connected()) {
        return false;
    }
    String out;
    out.reserve(384);
    serializeJson(doc, out);
    return _ws.sendTXT(out);
}
