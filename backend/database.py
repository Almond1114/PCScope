from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Store:
    """Thread-safe-enough SQLite store with idempotent schema migrations."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._migration_lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def initialize(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._migration_lock, self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if version < 1:
                db.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS devices (
                        device_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        platform TEXT NOT NULL,
                        agent_version TEXT NOT NULL DEFAULT 'unknown',
                        screen_allowed INTEGER NOT NULL DEFAULT 0,
                        created_at INTEGER NOT NULL,
                        last_seen INTEGER NOT NULL,
                        current_boot_id TEXT,
                        boot_time INTEGER,
                        boot_count INTEGER NOT NULL DEFAULT 0,
                        total_active_seconds REAL NOT NULL DEFAULT 0
                    );

                    CREATE TABLE IF NOT EXISTS boots (
                        device_id TEXT NOT NULL,
                        boot_id TEXT NOT NULL,
                        boot_time INTEGER NOT NULL,
                        first_seen INTEGER NOT NULL,
                        PRIMARY KEY (device_id, boot_id),
                        FOREIGN KEY (device_id) REFERENCES devices(device_id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS telemetry (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        device_id TEXT NOT NULL,
                        ts INTEGER NOT NULL,
                        cpu_percent REAL,
                        memory_percent REAL,
                        gpu_percent REAL,
                        gpu_memory_percent REAL,
                        gpu_temperature REAL,
                        disk_read_bps REAL,
                        disk_write_bps REAL,
                        wifi_rx_bps REAL,
                        wifi_tx_bps REAL,
                        wifi_signal REAL,
                        wifi_name TEXT,
                        active INTEGER NOT NULL DEFAULT 0,
                        idle_seconds REAL,
                        uptime_seconds REAL,
                        FOREIGN KEY (device_id) REFERENCES devices(device_id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_telemetry_device_ts
                        ON telemetry(device_id, ts DESC);

                    CREATE TABLE IF NOT EXISTS daily_usage (
                        device_id TEXT NOT NULL,
                        day TEXT NOT NULL,
                        active_seconds REAL NOT NULL DEFAULT 0,
                        PRIMARY KEY (device_id, day),
                        FOREIGN KEY (device_id) REFERENCES devices(device_id) ON DELETE CASCADE
                    );

                    PRAGMA user_version = 1;
                    """
                )

    def register_device(self, hello: Mapping[str, Any]) -> dict[str, Any]:
        now_ms = int(time.time() * 1000)
        device_id = str(hello["device_id"])
        boot_id = str(hello["boot_id"])
        boot_time = int(float(hello.get("boot_time", 0)))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """
                INSERT INTO devices (
                    device_id, name, platform, agent_version, screen_allowed,
                    created_at, last_seen, current_boot_id, boot_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    name = excluded.name,
                    platform = excluded.platform,
                    agent_version = excluded.agent_version,
                    screen_allowed = excluded.screen_allowed,
                    last_seen = excluded.last_seen,
                    current_boot_id = excluded.current_boot_id,
                    boot_time = excluded.boot_time
                """,
                (
                    device_id,
                    str(hello.get("name", "Windows PC"))[:100],
                    str(hello.get("platform", "Windows"))[:100],
                    str(hello.get("agent_version", "unknown"))[:32],
                    int(bool(hello.get("screen_allowed", False))),
                    now_ms,
                    now_ms,
                    boot_id,
                    boot_time,
                ),
            )
            cursor = db.execute(
                "INSERT OR IGNORE INTO boots(device_id, boot_id, boot_time, first_seen) VALUES (?, ?, ?, ?)",
                (device_id, boot_id, boot_time, now_ms),
            )
            if cursor.rowcount:
                db.execute(
                    "UPDATE devices SET boot_count = boot_count + 1 WHERE device_id = ?",
                    (device_id,),
                )
            row = db.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        return dict(row) if row else {}

    @staticmethod
    def _number(payload: Mapping[str, Any], key: str) -> float | None:
        value = payload.get(key)
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        return number

    def record_telemetry(self, device_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        now_ms = int(time.time() * 1000)
        supplied_ts = int(self._number(payload, "ts") or now_ms)
        ts = supplied_ts if abs(supplied_ts - now_ms) < 10 * 60 * 1000 else now_ms
        active_delta = max(0.0, min(self._number(payload, "active_delta") or 0.0, 60.0))
        local_day = str(payload.get("local_day", ""))
        if not DAY_RE.fullmatch(local_day):
            local_day = datetime.fromtimestamp(ts / 1000, tz=UTC).date().isoformat()
        values = {
            "cpu_percent": self._number(payload, "cpu_percent"),
            "memory_percent": self._number(payload, "memory_percent"),
            "gpu_percent": self._number(payload, "gpu_percent"),
            "gpu_memory_percent": self._number(payload, "gpu_memory_percent"),
            "gpu_temperature": self._number(payload, "gpu_temperature"),
            "disk_read_bps": self._number(payload, "disk_read_bps"),
            "disk_write_bps": self._number(payload, "disk_write_bps"),
            "wifi_rx_bps": self._number(payload, "wifi_rx_bps"),
            "wifi_tx_bps": self._number(payload, "wifi_tx_bps"),
            "wifi_signal": self._number(payload, "wifi_signal"),
            "idle_seconds": self._number(payload, "idle_seconds"),
            "uptime_seconds": self._number(payload, "uptime_seconds"),
        }
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """
                INSERT INTO telemetry (
                    device_id, ts, cpu_percent, memory_percent, gpu_percent,
                    gpu_memory_percent, gpu_temperature, disk_read_bps,
                    disk_write_bps, wifi_rx_bps, wifi_tx_bps, wifi_signal,
                    wifi_name, active, idle_seconds, uptime_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    device_id,
                    ts,
                    values["cpu_percent"],
                    values["memory_percent"],
                    values["gpu_percent"],
                    values["gpu_memory_percent"],
                    values["gpu_temperature"],
                    values["disk_read_bps"],
                    values["disk_write_bps"],
                    values["wifi_rx_bps"],
                    values["wifi_tx_bps"],
                    values["wifi_signal"],
                    str(payload.get("wifi_name") or "")[:128] or None,
                    int(bool(payload.get("active", False))),
                    values["idle_seconds"],
                    values["uptime_seconds"],
                ),
            )
            db.execute(
                "UPDATE devices SET last_seen = ?, total_active_seconds = total_active_seconds + ? WHERE device_id = ?",
                (now_ms, active_delta, device_id),
            )
            db.execute(
                """
                INSERT INTO daily_usage(device_id, day, active_seconds) VALUES (?, ?, ?)
                ON CONFLICT(device_id, day) DO UPDATE SET
                    active_seconds = active_seconds + excluded.active_seconds
                """,
                (device_id, local_day, active_delta),
            )
        result = {"device_id": device_id, "ts": ts, **values}
        result.update(
            wifi_name=str(payload.get("wifi_name") or "")[:128] or None,
            active=bool(payload.get("active", False)),
        )
        return result

    def get_device(self, device_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        return dict(row) if row else None

    def list_devices(self, usage_days: int = 14) -> list[dict[str, Any]]:
        with self._connect() as db:
            devices = [dict(row) for row in db.execute("SELECT * FROM devices ORDER BY name")]
            for device in devices:
                latest = db.execute(
                    "SELECT * FROM telemetry WHERE device_id = ? ORDER BY ts DESC LIMIT 1",
                    (device["device_id"],),
                ).fetchone()
                usage = db.execute(
                    "SELECT day, active_seconds FROM daily_usage WHERE device_id = ? ORDER BY day DESC LIMIT ?",
                    (device["device_id"], usage_days),
                ).fetchall()
                device["latest"] = dict(latest) if latest else None
                device["daily_usage"] = [dict(row) for row in reversed(usage)]
                device["screen_allowed"] = bool(device["screen_allowed"])
        return devices

    def history(self, device_id: str, minutes: int = 60, limit: int = 1200) -> list[dict[str, Any]]:
        cutoff = int(time.time() * 1000) - max(1, min(minutes, 24 * 60)) * 60 * 1000
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT * FROM (
                    SELECT * FROM telemetry
                    WHERE device_id = ? AND ts >= ?
                    ORDER BY ts DESC LIMIT ?
                ) ORDER BY ts ASC
                """,
                (device_id, cutoff, max(10, min(limit, 5000))),
            ).fetchall()
        return [dict(row) for row in rows]

    def prune(self, retention_days: int) -> int:
        cutoff = int(time.time() * 1000) - max(1, retention_days) * 86_400_000
        with self._connect() as db:
            cursor = db.execute("DELETE FROM telemetry WHERE ts < ?", (cutoff,))
        return cursor.rowcount

    def debug_snapshot(self) -> str:
        """Useful for tests and local diagnostics; contains no secrets."""
        return json.dumps(self.list_devices(), ensure_ascii=False, sort_keys=True)
