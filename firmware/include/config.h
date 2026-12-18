#pragma once

// Put real Wi-Fi credentials, server host, and DEVICE_AUTH_TOKEN into gitignored
// firmware/include/secrets.h (see firmware/include/secrets.h.example).
#if __has_include("secrets.h")
#include "secrets.h"
#endif

// ---- Network & WebSocket ----
#ifndef WIFI_SSID
#define WIFI_SSID "YOUR_WIFI_SSID"
#endif

#ifndef WIFI_PASS
#define WIFI_PASS "YOUR_WIFI_PASSWORD"
#endif

#ifndef WIFI_EXTRA_NETWORKS
#define WIFI_EXTRA_NETWORKS
#endif

#ifndef WS_HOST
#define WS_HOST "YOUR_SERVER_IP"
#endif

#ifndef WS_PORT
#define WS_PORT 8080
#endif

#ifndef WS_PATH
#define WS_PATH "/ws"
#endif

#ifndef DEVICE_AUTH_TOKEN
#define DEVICE_AUTH_TOKEN "CHANGE_ME_DEVICE_AUTH_TOKEN"
#endif

#ifndef WS_USE_SSL
#define WS_USE_SSL 0
#endif

// ---- iOS Personal Hotspot Keep-Alive & Fast Wi-Fi Reconnect ----
#ifndef KEEPALIVE_INTERVAL_MS
#define KEEPALIVE_INTERVAL_MS 15000
#endif

#ifndef WIFI_RECONNECT_INTERVAL_MS
#define WIFI_RECONNECT_INTERVAL_MS 6000
#endif

#ifndef WS_BACKOFF_MIN_MS
#define WS_BACKOFF_MIN_MS 1000
#endif

#ifndef WS_BACKOFF_MAX_MS
#define WS_BACKOFF_MAX_MS 10000
#endif

#ifndef WS_HEARTBEAT_INTERVAL_MS
#define WS_HEARTBEAT_INTERVAL_MS 15000
#endif

#ifndef WS_HEARTBEAT_TIMEOUT_MS
#define WS_HEARTBEAT_TIMEOUT_MS 3000
#endif

#ifndef WS_HEARTBEAT_FAILS
#define WS_HEARTBEAT_FAILS 2
#endif

// ---- Hardware Pins & Peripherals (ESP32-S3-DevKitC-1 N16R8) ----
// Bare-board mode: external rotary encoder and haptic motor are disabled by default;
// built-in BOOT button on GPIO 0 (active LOW) is used for start/pause and cancel.
#ifndef ENABLE_HAPTICS
#define ENABLE_HAPTICS 0
#endif

#ifndef ENABLE_ROTARY_ENCODER
#define ENABLE_ROTARY_ENCODER 0
#endif

#ifndef PIN_VIBRO
#define PIN_VIBRO 4
#endif

#ifndef PIN_ENC_A
#define PIN_ENC_A 5
#endif

#ifndef PIN_ENC_B
#define PIN_ENC_B 6
#endif

#ifndef PIN_ENC_BTN
#define PIN_ENC_BTN 0
#endif

// ---- Haptic Motor PWM (LEDC) ----
#ifndef VIBRO_LEDC_CHANNEL
#define VIBRO_LEDC_CHANNEL 0
#endif

#ifndef VIBRO_PWM_FREQ_HZ
#define VIBRO_PWM_FREQ_HZ 20000
#endif

#ifndef VIBRO_PWM_RES_BITS
#define VIBRO_PWM_RES_BITS 8
#endif

#ifndef VIBRO_DUTY
#define VIBRO_DUTY 255
#endif

// ---- Rotary Encoder & Button ----
#ifndef ENC_STEPS_PER_DETENT
#define ENC_STEPS_PER_DETENT 4
#endif

#ifndef BTN_DEBOUNCE_MS
#define BTN_DEBOUNCE_MS 30
#endif

#ifndef BTN_LONG_PRESS_MS
#define BTN_LONG_PRESS_MS 1500
#endif

#ifndef BTN_MULTI_CLICK_GAP_MS
#define BTN_MULTI_CLICK_GAP_MS 400
#endif

// ---- USB HID Typing Engine ----
#ifndef HID_FAST_HOLD_MS
#define HID_FAST_HOLD_MS 8
#endif

#ifndef HID_FAST_GAP_MS
#define HID_FAST_GAP_MS 8
#endif

#ifndef HID_MOD_SETTLE_MS
#define HID_MOD_SETTLE_MS 8
#endif

#ifndef HID_KEY_HOLD_MS
#define HID_KEY_HOLD_MS 8
#endif

#ifndef WPM_MIN
#define WPM_MIN 40
#endif

#ifndef WPM_MAX
#define WPM_MAX 180
#endif

#ifndef WPM_STEP
#define WPM_STEP 10
#endif

#ifndef WPM_DEFAULT
#define WPM_DEFAULT 80
#endif

#ifndef SMOOTH_NEWLINE_PAUSE_MS
#define SMOOTH_NEWLINE_PAUSE_MS 180
#endif

#ifndef SMOOTH_BLOCK_PAUSE_MS
#define SMOOTH_BLOCK_PAUSE_MS 90
#endif

// ---- PSRAM Script Buffer Limits ----
#ifndef SCRIPT_MAX_OPS
#define SCRIPT_MAX_OPS 32768
#endif

#ifndef SCRIPT_MAX_TEXT_BYTES
#define SCRIPT_MAX_TEXT_BYTES (1024 * 1024)
#endif

#ifndef FW_VERSION
#define FW_VERSION "1.0.0"
#endif
