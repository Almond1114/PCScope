import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("PCSCOPE_VIEWER_PASSWORD", "test-viewer-password")
os.environ.setdefault("PCSCOPE_AGENT_KEY", "test-agent-key-with-24-characters")
os.environ.setdefault("PCSCOPE_SESSION_SECRET", "test-session-secret-with-more-than-32-characters")

from fastapi.testclient import TestClient

from backend.app import create_app


def test_login_agent_telemetry_and_screen_relay():
    with tempfile.TemporaryDirectory() as directory:
        settings = SimpleNamespace(
            viewer_password="test-viewer-password",
            agent_key="test-agent-key-with-24-characters",
            session_secret="test-session-secret-with-more-than-32-characters",
            db_path=str(Path(directory) / "app.db"),
            cookie_secure=False,
            retention_days=14,
            version="test",
        )
        with TestClient(create_app(settings)) as client:
            assert client.get("/api/devices").status_code == 401
            assert client.post("/api/login", json={"password": "bad"}).status_code == 401
            assert client.post("/api/login", json={"password": "test-viewer-password"}).status_code == 200

            headers = {"x-agent-key": settings.agent_key}
            with client.websocket_connect("/ws/agent/pc-testdevice01", headers=headers) as agent:
                agent.send_json(
                    {
                        "type": "hello",
                        "protocol": 1,
                        "device_id": "pc-testdevice01",
                        "name": "Test PC",
                        "platform": "Windows 11",
                        "agent_version": "test",
                        "boot_id": "boot-one",
                        "boot_time": 1_700_000_000,
                        "screen_allowed": True,
                    }
                )
                assert agent.receive_json()["type"] == "hello.ack"
                agent.send_json(
                    {
                        "type": "telemetry",
                        "cpu_percent": 12,
                        "memory_percent": 34,
                        "active": True,
                        "active_delta": 2,
                        "local_day": "2026-08-14",
                    }
                )
                devices = client.get("/api/devices").json()["devices"]
                assert devices[0]["online"] is True

                viewer_headers = {"origin": "http://testserver"}
                with client.websocket_connect("/ws/viewer", headers=viewer_headers) as viewer:
                    assert viewer.receive_json()["type"] == "hello"
                    viewer.send_json({"type": "screen.start", "device_id": "pc-testdevice01"})
                    assert agent.receive_json()["type"] == "screen.start"
                    agent.send_json(
                        {
                            "type": "screen.frame",
                            "jpeg": "dGVzdA==",
                            "width": 10,
                            "height": 10,
                            "ts": 1,
                        }
                    )
                    frame = viewer.receive_json()
                    if frame["type"] == "telemetry":
                        frame = viewer.receive_json()
                    assert frame["type"] == "screen.frame"
                    assert frame["jpeg"] == "dGVzdA=="
