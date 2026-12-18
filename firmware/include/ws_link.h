#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <WebSocketsClient.h>
#include <functional>

class WsLink {
public:
    using MessageCb = std::function<void(JsonDocument& doc)>;
    using VoidCb = std::function<void()>;

    void begin();
    void update(uint32_t now);

    bool connected() const { return _wifiUp && _wsConnected; }
    bool wifiConnected() const { return _wifiUp; }
    bool send(JsonDocument& doc);

    void setMessageCallback(MessageCb cb) { _onMessage = std::move(cb); }
    void setConnectedCallback(VoidCb cb) { _onConnected = std::move(cb); }
    void setNetErrorCallback(VoidCb cb) { _onNetError = std::move(cb); }
    void setAuthErrorCallback(VoidCb cb) { _onAuthError = std::move(cb); }

private:
    void startWebSocket();
    void handleWsEvent(WStype_t type, uint8_t* payload, size_t length);

    WebSocketsClient _ws;
    bool _wifiUp = false;
    bool _wsConnected = false;
    size_t _netIndex = 0;
    uint32_t _lastWifiAttempt = 0;
    uint32_t _wsBackoff = 1000;

    MessageCb _onMessage;
    VoidCb _onConnected;
    VoidCb _onNetError;
    VoidCb _onAuthError;
};
