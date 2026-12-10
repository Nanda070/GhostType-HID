"""Tests for FastAPI HTTP endpoints and WebSocket Bearer authentication."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app


def test_ws_rejects_missing_auth_header_with_1008(test_settings):
    app = create_app(test_settings, enable_bot=False)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            err = ws.receive_json()
            assert err["type"] == "error"
            assert err["code"] == "unauthorized"
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_text()
            assert exc_info.value.code == 1008


def test_ws_rejects_wrong_token_with_1008(test_settings):
    app = create_app(test_settings, enable_bot=False)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws", headers={"Authorization": "Bearer wrong-token"}
        ) as ws:
            err = ws.receive_json()
            assert err["code"] == "unauthorized"
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_text()
            assert exc_info.value.code == 1008


def test_ws_valid_token_and_health(test_settings):
    app = create_app(test_settings, enable_bot=False)
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok", "device_online": False}
        with client.websocket_connect(
            "/ws", headers={"Authorization": "Bearer secret-device-token"}
        ) as ws:
            ws.send_json(
                {
                    "type": "telemetry",
                    "fw": "1.0.0",
                    "uptime_ms": 1000,
                    "free_psram": 8000000,
                    "psram_size": 8388608,
                    "state": "idle",
                }
            )
            resp = client.get("/health")
            assert resp.status_code == 200
            assert resp.json() == {"status": "ok", "device_online": True}
        assert client.get("/health").json()["device_online"] is False


def test_rest_auth_and_offline_errors(test_settings):
    app = create_app(test_settings, enable_bot=False)
    with TestClient(app) as client:
        # Missing Bearer -> 401
        assert client.get("/api/device").status_code == 401
        assert (
            client.post("/api/snippet", json={"text": "print(1)"}).status_code == 401
        )

        headers = {"Authorization": "Bearer secret-device-token"}
        dev = client.get("/api/device", headers=headers)
        assert dev.status_code == 200
        assert dev.json()["online"] is False

        # Device offline -> 503
        res = client.post("/api/snippet", json={"text": "print(1)"}, headers=headers)
        assert res.status_code == 503

        act = client.post("/api/device/start", headers=headers)
        assert act.status_code == 503
