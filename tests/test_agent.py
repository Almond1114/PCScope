import json
import tempfile
from pathlib import Path

import pytest

from agent.pcscope_agent import Config, load_or_create_device_id


def test_config_requires_https_by_default():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.json"
        path.write_text(
            json.dumps({"server_url": "http://192.168.1.2:8787", "agent_key": "a" * 24}),
            encoding="utf-8",
        )
        with pytest.raises(RuntimeError, match="HTTP is disabled"):
            Config.load(path)


def test_config_builds_websocket_url_and_clamps_values():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.json"
        path.write_text(
            json.dumps(
                {
                    "server_url": "https://example.test/pcscope/",
                    "agent_key": "a" * 24,
                    "screen_fps": 99,
                    "screen_quality": 100,
                    "max_screen_width": 9000,
                }
            ),
            encoding="utf-8",
        )
        config = Config.load(path)
        assert config.websocket_url == "wss://example.test/pcscope"
        assert config.screen_fps == 5
        assert config.screen_quality == 85
        assert config.max_screen_width == 1920


def test_device_id_is_stable():
    with tempfile.TemporaryDirectory() as directory:
        data = Path(directory)
        first = load_or_create_device_id(data)
        second = load_or_create_device_id(data)
        assert first == second
        assert first.startswith("pc-")

