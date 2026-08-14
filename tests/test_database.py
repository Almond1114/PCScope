import tempfile
import unittest
from pathlib import Path

from backend.database import Store


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "pcscope.db")
        self.store.initialize()
        self.hello = {
            "device_id": "pc-testdevice01",
            "name": "Test PC",
            "platform": "Windows 11",
            "agent_version": "0.1.0",
            "boot_id": "boot-1",
            "boot_time": 1_700_000_000,
            "screen_allowed": True,
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_boots_are_counted_once_per_unique_boot(self) -> None:
        first = self.store.register_device(self.hello)
        duplicate = self.store.register_device(self.hello)
        self.assertEqual(first["boot_count"], 1)
        self.assertEqual(duplicate["boot_count"], 1)
        second_hello = {**self.hello, "boot_id": "boot-2", "boot_time": 1_700_100_000}
        second = self.store.register_device(second_hello)
        self.assertEqual(second["boot_count"], 2)

    def test_telemetry_and_daily_screen_time_are_stored(self) -> None:
        self.store.register_device(self.hello)
        normalized = self.store.record_telemetry(
            self.hello["device_id"],
            {
                "cpu_percent": 23,
                "gpu_percent": 44,
                "memory_percent": 51,
                "active": True,
                "active_delta": 2.5,
                "local_day": "2026-08-14",
                "uptime_seconds": 100,
            },
        )
        self.assertEqual(normalized["cpu_percent"], 23)
        devices = self.store.list_devices()
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["latest"]["gpu_percent"], 44)
        self.assertEqual(devices[0]["daily_usage"][0]["active_seconds"], 2.5)
        self.assertEqual(devices[0]["total_active_seconds"], 2.5)

    def test_active_delta_is_capped(self) -> None:
        self.store.register_device(self.hello)
        self.store.record_telemetry(
            self.hello["device_id"],
            {"active": True, "active_delta": 1000, "local_day": "2026-08-14"},
        )
        self.assertEqual(self.store.list_devices()[0]["total_active_seconds"], 60)


if __name__ == "__main__":
    unittest.main()

