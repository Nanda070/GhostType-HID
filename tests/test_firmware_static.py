"""Static verification tests for ESP32-S3 PlatformIO firmware."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIRMWARE_DIR = ROOT / "firmware"
BACKEND_ENV = ROOT / "backend" / ".env"

_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)


def _strip_comments(source: str) -> str:
    return _COMMENT_RE.sub("", source)


def _firmware_sources() -> list[Path]:
    files = sorted((FIRMWARE_DIR / "src").glob("*.cpp")) + sorted(
        (FIRMWARE_DIR / "include").glob("*.h")
    )
    assert files, "No firmware source files found"
    return files


def test_firmware_no_blocking_delays():
    forbidden = [
        re.compile(r"\bdelay\s*\("),
        re.compile(r"\bdelayMicroseconds\s*\("),
        re.compile(r"\bvTaskDelay\s*\("),
    ]
    for path in _firmware_sources():
        code = _strip_comments(path.read_text(encoding="utf-8"))
        for pattern in forbidden:
            assert not pattern.search(code), (
                f"Blocking call matching {pattern.pattern!r} found in {path.name}"
            )


def test_main_uses_millis_and_keepalive():
    main_cpp = (FIRMWARE_DIR / "src" / "main.cpp").read_text(encoding="utf-8")
    assert "millis()" in main_cpp
    assert "KEEPALIVE_INTERVAL_MS" in main_cpp


def test_platformio_ini_flags_and_deps():
    ini = (FIRMWARE_DIR / "platformio.ini").read_text(encoding="utf-8")
    required = [
        "esp32-s3-devkitc-1",
        "qio_opi",
        "-DBOARD_HAS_PSRAM",
        "-DARDUINO_USB_MODE=0",
        "-DARDUINO_USB_CDC_ON_BOOT=0",
        "ArduinoJson",
        "WebSockets",
    ]
    for token in required:
        assert token in ini, f"Missing {token!r} in platformio.ini"


def test_config_h_macros_and_hotspot_values():
    cfg = (FIRMWARE_DIR / "include" / "config.h").read_text(encoding="utf-8")
    required_macros = [
        "WIFI_SSID",
        "WIFI_PASS",
        "WS_HOST",
        "WS_PORT",
        "WS_PATH",
        "DEVICE_AUTH_TOKEN",
        "PIN_VIBRO",
        "PIN_ENC_BTN",
        "PIN_ENC_A",
        "PIN_ENC_B",
    ]
    for macro in required_macros:
        assert re.search(rf"#define\s+{macro}\b", cfg), (
            f"Missing macro {macro} in config.h"
        )

    assert re.search(r"#define\s+KEEPALIVE_INTERVAL_MS\s+15000\b", cfg)
    assert re.search(r"#define\s+WIFI_RECONNECT_INTERVAL_MS\s+\d+\b", cfg)
    assert re.search(r"#define\s+HID_FAST_HOLD_MS\s+8\b", cfg)
    assert re.search(r"#define\s+HID_FAST_GAP_MS\s+8\b", cfg)
    assert re.search(r"#define\s+HID_MOD_SETTLE_MS\s+8\b", cfg)
    assert '"YOUR_WIFI_PASSWORD"' in cfg
    assert '"YOUR_SERVER_IP"' in cfg


def test_config_h_device_auth_token_matches_backend_env():
    secrets_h = FIRMWARE_DIR / "include" / "secrets.h"
    cfg_path = secrets_h if secrets_h.is_file() else (FIRMWARE_DIR / "include" / "config.h")
    cfg = cfg_path.read_text(encoding="utf-8")
    match = re.search(r'#define\s+DEVICE_AUTH_TOKEN\s+"([^"]+)"', cfg)
    assert match is not None, "DEVICE_AUTH_TOKEN not found"
    fw_token = match.group(1)

    if secrets_h.is_file():
        assert re.fullmatch(r"[0-9a-f]{64}", fw_token), (
            f"DEVICE_AUTH_TOKEN in secrets.h must be 64 lowercase hex chars, got {fw_token!r}"
        )
        if BACKEND_ENV.is_file():
            env_token = None
            for line in BACKEND_ENV.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith("DEVICE_AUTH_TOKEN="):
                    env_token = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                    break
            assert env_token == fw_token, (
                "DEVICE_AUTH_TOKEN mismatch between backend/.env and firmware/include/secrets.h"
            )


def test_ws_link_ios_hotspot_keepalive_and_fast_reconnect():
    ws_cpp = (FIRMWARE_DIR / "src" / "ws_link.cpp").read_text(encoding="utf-8")
    assert "setSleep(false)" in ws_cpp
    assert "WIFI_POWER_19_5dBm" in ws_cpp
    assert "WiFi.disconnect(false)" in ws_cpp
    assert "WIFI_RECONNECT_INTERVAL_MS" in ws_cpp
    assert "WIFI_EXTRA_NETWORKS" in ws_cpp
    assert "kWifiNetworks" in ws_cpp


def test_firmware_uses_psram_and_usbhidkeyboard():
    combined = "\n".join(p.read_text(encoding="utf-8") for p in _firmware_sources())
    assert ("ps_malloc" in combined) or ("heap_caps_malloc" in combined)
    assert "USBHIDKeyboard" in combined


def test_boot_button_gpio0_single_click_and_long_press_cancel():
    cfg = (FIRMWARE_DIR / "include" / "config.h").read_text(encoding="utf-8")
    assert re.search(r"#define\s+PIN_ENC_BTN\s+0\b", cfg)
    assert re.search(r"#define\s+ENABLE_ROTARY_ENCODER\s+0\b", cfg)
    assert re.search(r"#define\s+ENABLE_HAPTICS\s+0\b", cfg)

    enc_cpp = (FIRMWARE_DIR / "src" / "encoder.cpp").read_text(encoding="utf-8")
    assert "pinMode(_pinBtn, INPUT_PULLUP)" in enc_cpp
    assert "takeSingleClick" in enc_cpp
    assert "takeLongPress" in enc_cpp

    main_cpp = (FIRMWARE_DIR / "src" / "main.cpp").read_text(encoding="utf-8")
    assert "encoder.takeSingleClick()" in main_cpp
    assert "encoder.takeLongPress()" in main_cpp


def test_hid_engine_staged_modifier_timings():
    hid_cpp = (FIRMWARE_DIR / "src" / "hid_engine.cpp").read_text(encoding="utf-8")
    assert "unshiftedAscii" in hid_cpp
    assert "Phase::KEY_PRESS" in hid_cpp
    assert "Phase::KEY_RELEASE" in hid_cpp
    assert "Phase::MOD_RELEASE" in hid_cpp
    assert "HID_MOD_SETTLE_MS" in hid_cpp
