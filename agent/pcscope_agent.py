from __future__ import annotations

import asyncio
import base64
import contextlib
import ctypes
import io
import json
import locale
import logging
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import mss
import psutil
import websockets
from PIL import Image, ImageDraw


def read_version() -> str:
    script = Path(__file__).resolve()
    for candidate in (script.with_name("VERSION"), script.parent.parent / "VERSION"):
        if candidate.exists():
            value = candidate.read_text(encoding="utf-8").strip()
            if re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", value):
                return value
    return "0.0.0-dev"


VERSION = read_version()
PROTOCOL_VERSION = 1
LOG = logging.getLogger("pcscope-agent")


def configure_logging(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handlers: list[logging.Handler] = [logging.FileHandler(data_dir / "agent.log", encoding="utf-8")]
    if sys.stdout:
        handlers.append(logging.StreamHandler())
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=handlers)


@dataclass(frozen=True)
class Config:
    server_url: str
    agent_key: str
    device_name: str
    sample_interval: float = 2.0
    idle_threshold_seconds: float = 300.0
    allow_screen_stream: bool = False
    allow_insecure_http: bool = False
    screen_fps: float = 2.0
    screen_quality: int = 62
    max_screen_width: int = 1280

    @classmethod
    def load(cls, path: Path) -> Config:
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError as exc:
            raise RuntimeError(f"Config not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Config is not valid JSON: {path}") from exc
        server_url = str(raw.get("server_url", "")).strip().rstrip("/")
        parts = urlsplit(server_url)
        allow_insecure = bool(raw.get("allow_insecure_http", False))
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise RuntimeError("server_url must be a complete http(s) URL")
        if parts.scheme != "https" and not allow_insecure:
            raise RuntimeError(
                "HTTP is disabled. Use HTTPS, or set allow_insecure_http only on a trusted private LAN."
            )
        agent_key = str(raw.get("agent_key", ""))
        if len(agent_key) < 24 or agent_key.startswith("CHANGE_ME"):
            raise RuntimeError("agent_key is missing or unsafe")
        return cls(
            server_url=server_url,
            agent_key=agent_key,
            device_name=str(raw.get("device_name") or socket.gethostname())[:100],
            sample_interval=max(1.0, min(float(raw.get("sample_interval", 2.0)), 30.0)),
            idle_threshold_seconds=max(
                30.0, min(float(raw.get("idle_threshold_seconds", 300.0)), 3600.0)
            ),
            allow_screen_stream=bool(raw.get("allow_screen_stream", False)),
            allow_insecure_http=allow_insecure,
            screen_fps=max(0.5, min(float(raw.get("screen_fps", 2.0)), 5.0)),
            screen_quality=max(35, min(int(raw.get("screen_quality", 62)), 85)),
            max_screen_width=max(640, min(int(raw.get("max_screen_width", 1280)), 1920)),
        )

    @property
    def websocket_url(self) -> str:
        parts = urlsplit(self.server_url)
        scheme = "wss" if parts.scheme == "https" else "ws"
        return urlunsplit((scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def config_path() -> Path:
    override = os.getenv("PCSCOPE_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).with_name("config.json")


def data_directory() -> Path:
    base = os.getenv("LOCALAPPDATA")
    if base:
        return Path(base) / "PCScope"
    return Path.home() / ".pcscope"


def load_or_create_device_id(data_dir: Path) -> str:
    state_path = data_dir / "state.json"
    if state_path.exists():
        try:
            value = str(json.loads(state_path.read_text(encoding="utf-8"))["device_id"])
            if re.fullmatch(r"[a-zA-Z0-9_-]{8,80}", value):
                return value
        except (KeyError, ValueError, json.JSONDecodeError):
            LOG.warning("Ignoring damaged state file")
    device_id = f"pc-{uuid.uuid4().hex}"
    state_path.write_text(json.dumps({"device_id": device_id}, indent=2), encoding="utf-8")
    return device_id


class LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds() -> float:
    if sys.platform != "win32":
        return 0.0
    info = LastInputInfo()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    tick = ctypes.c_uint(ctypes.windll.kernel32.GetTickCount()).value
    elapsed_ms = (tick - info.dwTime) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def hidden_subprocess_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


class MetricsCollector:
    def __init__(self, idle_threshold: float) -> None:
        self.idle_threshold = idle_threshold
        self.last_time = time.monotonic()
        self.last_disk = psutil.disk_io_counters()
        self.wifi_interface: str | None = None
        self.last_net = self._network_totals()
        self.last_wifi_refresh = 0.0
        self.last_gpu_refresh = 0.0
        self.gpu_cache: tuple[float | None, float | None, float | None] = (None, None, None)
        psutil.cpu_percent(interval=None)

    def _netsh_info(self) -> tuple[str | None, str | None, float | None]:
        if sys.platform != "win32":
            return None, None, None
        try:
            result = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                check=False,
                capture_output=True,
                text=True,
                encoding=locale.getpreferredencoding(False),
                errors="replace",
                timeout=4,
                **hidden_subprocess_kwargs(),
            )
        except (OSError, subprocess.SubprocessError):
            return None, None, None
        interface_names = set(psutil.net_io_counters(pernic=True))
        found_interface: str | None = None
        ssid: str | None = None
        signal: float | None = None
        for line in result.stdout.splitlines():
            if ":" not in line:
                continue
            key, value = (part.strip() for part in line.split(":", 1))
            if value in interface_names:
                found_interface = value
            if key.upper() == "SSID" and value:
                ssid = value
            match = re.fullmatch(r"(\d{1,3})\s*%", value)
            if match:
                signal = float(max(0, min(int(match.group(1)), 100)))
        return found_interface, ssid, signal

    def _network_totals(self) -> tuple[int, int]:
        counters = psutil.net_io_counters(pernic=True)
        if self.wifi_interface and self.wifi_interface in counters:
            selected = counters[self.wifi_interface]
            return selected.bytes_recv, selected.bytes_sent
        candidates = []
        stats = psutil.net_if_stats()
        for name, value in counters.items():
            lowered = name.lower()
            if not stats.get(name) or not stats[name].isup:
                continue
            if any(token in lowered for token in ("loopback", "isatap", "teredo")):
                continue
            candidates.append(value)
        return sum(item.bytes_recv for item in candidates), sum(item.bytes_sent for item in candidates)

    @staticmethod
    def _gpu_metrics() -> tuple[float | None, float | None, float | None]:
        try:
            result = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                **hidden_subprocess_kwargs(),
            )
            first = result.stdout.strip().splitlines()[0]
            usage, used, total, temperature = [float(item.strip()) for item in first.split(",")]
            memory_percent = used / total * 100 if total else None
            return usage, memory_percent, temperature
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return None, None, None

    def sample(self) -> dict[str, Any]:
        now = time.monotonic()
        elapsed = max(0.001, now - self.last_time)
        if now - self.last_wifi_refresh >= 30 or self.wifi_interface is None:
            interface, ssid, signal = self._netsh_info()
            if interface:
                self.wifi_interface = interface
            self.last_wifi_refresh = now
            self._ssid = ssid
            self._signal = signal
        net_recv, net_sent = self._network_totals()
        previous_recv, previous_sent = self.last_net
        disk = psutil.disk_io_counters()
        disk_read = 0.0
        disk_write = 0.0
        if disk and self.last_disk:
            disk_read = max(0.0, (disk.read_bytes - self.last_disk.read_bytes) / elapsed)
            disk_write = max(0.0, (disk.write_bytes - self.last_disk.write_bytes) / elapsed)
        if now - self.last_gpu_refresh >= 4:
            self.gpu_cache = self._gpu_metrics()
            self.last_gpu_refresh = now
        gpu, gpu_memory, gpu_temp = self.gpu_cache
        idle = idle_seconds()
        active = idle < self.idle_threshold
        payload = {
            "type": "telemetry",
            "ts": int(time.time() * 1000),
            "local_day": time.strftime("%Y-%m-%d"),
            "cpu_percent": psutil.cpu_percent(interval=None),
            "memory_percent": psutil.virtual_memory().percent,
            "gpu_percent": gpu,
            "gpu_memory_percent": gpu_memory,
            "gpu_temperature": gpu_temp,
            "disk_read_bps": disk_read,
            "disk_write_bps": disk_write,
            "wifi_rx_bps": max(0.0, (net_recv - previous_recv) / elapsed),
            "wifi_tx_bps": max(0.0, (net_sent - previous_sent) / elapsed),
            "wifi_signal": getattr(self, "_signal", None),
            "wifi_name": getattr(self, "_ssid", None),
            "active": active,
            "active_delta": min(elapsed, 60.0) if active else 0.0,
            "idle_seconds": idle,
            "uptime_seconds": max(0.0, time.time() - psutil.boot_time()),
        }
        self.last_time = now
        self.last_net = (net_recv, net_sent)
        self.last_disk = disk
        return payload


class ScreenIndicator:
    """Mandatory local indicator. Streaming is refused if this cannot be shown."""

    def __init__(self) -> None:
        self.ready = threading.Event()
        self.stop_requested = threading.Event()
        self.close_requested = threading.Event()
        self.failed: str | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> bool:
        self.ready.clear()
        self.stop_requested.clear()
        self.close_requested.clear()
        self.failed = None
        self.thread = threading.Thread(target=self._run, name="screen-indicator", daemon=True)
        self.thread.start()
        if not self.ready.wait(timeout=5):
            self.failed = "Indicator timed out"
            return False
        return self.failed is None

    def _run(self) -> None:
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("PCScope - 画面共有中")
            root.attributes("-topmost", True)
            root.configure(bg="#b91c1c")
            root.resizable(False, False)
            root.geometry("350x112+24+24")
            label = tk.Label(
                root,
                text="● PCScopeで画面共有中",
                bg="#b91c1c",
                fg="white",
                font=("Yu Gothic UI", 14, "bold"),
            )
            label.pack(padx=18, pady=(16, 8))

            def local_stop() -> None:
                self.stop_requested.set()
                root.destroy()

            button = tk.Button(root, text="共有を停止", command=local_stop, width=16)
            button.pack(pady=(0, 12))
            root.protocol("WM_DELETE_WINDOW", local_stop)

            def poll_close() -> None:
                if self.close_requested.is_set():
                    root.destroy()
                else:
                    root.after(200, poll_close)

            root.after(200, poll_close)
            self.ready.set()
            root.mainloop()
        except Exception as exc:  # noqa: BLE001 - any UI failure must block streaming.
            self.failed = str(exc)
            self.ready.set()

    def stop(self) -> None:
        self.close_requested.set()


class TrayController:
    def __init__(self, stop_event: threading.Event) -> None:
        self.stop_event = stop_event
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="tray", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            import pystray

            image = Image.new("RGB", (64, 64), "#07111f")
            draw = ImageDraw.Draw(image)
            draw.ellipse((10, 10, 54, 54), fill="#43e6c4")
            draw.ellipse((23, 23, 41, 41), fill="#07111f")

            def quit_agent(icon: Any, _: Any) -> None:
                self.stop_event.set()
                icon.stop()

            menu = pystray.Menu(
                pystray.MenuItem("PCScope は動作中です", None, enabled=False),
                pystray.MenuItem("終了", quit_agent),
            )
            pystray.Icon("PCScope", image, "PCScope monitoring agent", menu).run()
        except Exception as exc:  # noqa: BLE001 - tray backends raise platform-specific errors.
            LOG.warning("Tray icon unavailable: %s", exc)


def capture_primary_screen(max_width: int, quality: int) -> tuple[str, int, int]:
    with mss.mss() as capture:
        monitor = capture.monitors[1]
        shot = capture.grab(monitor)
        image = Image.frombytes("RGB", shot.size, shot.rgb)
    if image.width > max_width:
        height = round(image.height * max_width / image.width)
        image = image.resize((max_width, height), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(output.getvalue()).decode("ascii"), image.width, image.height


class AgentRuntime:
    def __init__(self, config: Config, device_id: str, stop_event: threading.Event) -> None:
        self.config = config
        self.device_id = device_id
        self.stop_event = stop_event
        self.collector = MetricsCollector(config.idle_threshold_seconds)
        self.send_lock = asyncio.Lock()
        self.stream_task: asyncio.Task[None] | None = None
        self.indicator: ScreenIndicator | None = None

    async def send(self, websocket: Any, payload: dict[str, Any]) -> None:
        async with self.send_lock:
            await websocket.send(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))

    async def telemetry_loop(self, websocket: Any) -> None:
        while not self.stop_event.is_set():
            started = time.monotonic()
            payload = await asyncio.to_thread(self.collector.sample)
            await self.send(websocket, payload)
            remaining = max(0.05, self.config.sample_interval - (time.monotonic() - started))
            await asyncio.sleep(remaining)

    async def screen_loop(self, websocket: Any) -> None:
        indicator = ScreenIndicator()
        self.indicator = indicator
        if not await asyncio.to_thread(indicator.start):
            await self.send(
                websocket,
                {
                    "type": "screen.status",
                    "active": False,
                    "message": "Local sharing indicator could not be displayed; streaming was blocked.",
                },
            )
            self.indicator = None
            return
        await self.send(
            websocket,
            {"type": "screen.status", "active": True, "message": "Screen sharing is active"},
        )
        interval = 1.0 / self.config.screen_fps
        try:
            while not self.stop_event.is_set() and not indicator.stop_requested.is_set():
                started = time.monotonic()
                jpeg, width, height = await asyncio.to_thread(
                    capture_primary_screen,
                    self.config.max_screen_width,
                    self.config.screen_quality,
                )
                await self.send(
                    websocket,
                    {
                        "type": "screen.frame",
                        "ts": int(time.time() * 1000),
                        "width": width,
                        "height": height,
                        "jpeg": jpeg,
                    },
                )
                await asyncio.sleep(max(0.01, interval - (time.monotonic() - started)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - capture drivers have varied exception types.
            LOG.warning("Screen stream stopped: %s", exc)
        finally:
            indicator.stop()
            self.indicator = None
            try:
                await self.send(
                    websocket,
                    {"type": "screen.status", "active": False, "message": "Screen sharing stopped"},
                )
            except Exception as exc:  # noqa: BLE001 - connection may already be gone.
                LOG.debug("Could not send final screen status: %s", exc)

    async def stop_stream(self) -> None:
        if self.stream_task:
            self.stream_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.stream_task
            self.stream_task = None
        if self.indicator:
            self.indicator.stop()
            self.indicator = None

    async def handle_commands(self, websocket: Any) -> None:
        async for raw in websocket:
            payload = json.loads(raw)
            command = payload.get("type")
            if command == "screen.start":
                if not self.config.allow_screen_stream:
                    await self.send(
                        websocket,
                        {
                            "type": "screen.status",
                            "active": False,
                            "message": "Screen sharing is disabled in the agent configuration",
                        },
                    )
                elif not self.stream_task or self.stream_task.done():
                    self.stream_task = asyncio.create_task(self.screen_loop(websocket))
            elif command == "screen.stop":
                await self.stop_stream()

    async def one_connection(self) -> None:
        ws_url = f"{self.config.websocket_url}/ws/agent/{self.device_id}"
        headers = {"X-Agent-Key": self.config.agent_key}
        async with websockets.connect(
            ws_url,
            additional_headers=headers,
            max_size=3_000_000,
            ping_interval=20,
            ping_timeout=20,
            close_timeout=5,
        ) as websocket:
            LOG.info("Connected to %s", self.config.server_url)
            boot_time = int(psutil.boot_time())
            await self.send(
                websocket,
                {
                    "type": "hello",
                    "protocol": PROTOCOL_VERSION,
                    "device_id": self.device_id,
                    "name": self.config.device_name,
                    "platform": f"{platform.system()} {platform.release()}",
                    "agent_version": VERSION,
                    "boot_id": f"{boot_time}-{self.device_id[-8:]}",
                    "boot_time": boot_time,
                    "screen_allowed": self.config.allow_screen_stream,
                },
            )
            telemetry = asyncio.create_task(self.telemetry_loop(websocket))
            commands = asyncio.create_task(self.handle_commands(websocket))
            stopper = asyncio.create_task(asyncio.to_thread(self.stop_event.wait))
            done, pending = await asyncio.wait(
                {telemetry, commands, stopper}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await self.stop_stream()
            for task in done:
                if task is not stopper:
                    task.result()

    async def run(self) -> None:
        delay = 1.0
        while not self.stop_event.is_set():
            try:
                await self.one_connection()
                delay = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reconnect on any transport failure.
                LOG.warning("Connection lost: %s; retrying in %.0fs", exc, delay)
            if not self.stop_event.is_set():
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)


async def async_main() -> None:
    path = config_path()
    data_dir = data_directory()
    configure_logging(data_dir)
    config = Config.load(path)
    device_id = load_or_create_device_id(data_dir)
    stop_event = threading.Event()
    tray = TrayController(stop_event)
    tray.start()
    LOG.info("PCScope agent %s starting as %s", VERSION, device_id)
    await AgentRuntime(config, device_id, stop_event).run()


if __name__ == "__main__":
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        pass
    except Exception:
        LOG.exception("Fatal agent error")
        raise
