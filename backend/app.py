from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import (
    Cookie,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

try:
    from .auth import AuthManager, LoginLimiter, validate_runtime_secrets
    from .database import Store
    from .hub import ConnectionHub
except ImportError:  # Supports `uvicorn app:app` from the backend directory.
    from auth import AuthManager, LoginLimiter, validate_runtime_secrets
    from database import Store
    from hub import ConnectionHub


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DEVICE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,80}$")
SESSION_COOKIE = "pcscope_session"


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    def __init__(self) -> None:
        self.viewer_password = os.getenv("PCSCOPE_VIEWER_PASSWORD", "")
        encoded_password = os.getenv("PCSCOPE_VIEWER_PASSWORD_B64", "")
        if encoded_password:
            try:
                self.viewer_password = base64.b64decode(encoded_password).decode("utf-8")
            except (ValueError, UnicodeDecodeError) as exc:
                raise ValueError("PCSCOPE_VIEWER_PASSWORD_B64 is invalid") from exc
        self.agent_key = os.getenv("PCSCOPE_AGENT_KEY", "")
        self.session_secret = os.getenv("PCSCOPE_SESSION_SECRET", "")
        validate_runtime_secrets(self.viewer_password, self.agent_key, self.session_secret)
        self.db_path = os.getenv("PCSCOPE_DB_PATH", str(ROOT / "data" / "pcscope.db"))
        self.cookie_secure = env_bool("PCSCOPE_COOKIE_SECURE", False)
        self.retention_days = max(1, int(os.getenv("PCSCOPE_RETENTION_DAYS", "14")))
        version_file = ROOT.parent / "VERSION"
        file_version = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else "0.0.0-dev"
        self.version = os.getenv("PCSCOPE_VERSION", file_version)


class LoginBody(BaseModel):
    password: str = Field(min_length=1, max_length=512)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    store = Store(cfg.db_path)
    auth = AuthManager(cfg.viewer_password, cfg.agent_key, cfg.session_secret)
    limiter = LoginLimiter()
    hub = ConnectionHub()
    cleanup_task: asyncio.Task[None] | None = None

    async def cleanup_loop() -> None:
        while True:
            await asyncio.sleep(6 * 60 * 60)
            await asyncio.to_thread(store.prune, cfg.retention_days)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        nonlocal cleanup_task
        store.initialize()
        cleanup_task = asyncio.create_task(cleanup_loop())
        try:
            yield
        finally:
            if cleanup_task:
                cleanup_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cleanup_task

    app = FastAPI(title="PCScope", version=cfg.version, docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.hub = hub

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; connect-src 'self' ws: wss:; frame-ancestors 'none'"
        )
        return response

    def require_session(pcscope_session: Annotated[str | None, Cookie()] = None) -> Any:
        session = auth.verify_session(pcscope_session)
        if not session:
            raise HTTPException(status_code=401, detail="Login required")
        return session

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": cfg.version}

    @app.get("/api/version")
    async def version() -> dict[str, str]:
        return {"name": "PCScope", "version": cfg.version, "protocol": "1"}

    @app.post("/api/login")
    async def login(body: LoginBody, request: Request, response: Response) -> dict[str, bool]:
        client = request.client.host if request.client else "unknown"
        if not limiter.allowed(client):
            raise HTTPException(status_code=429, detail="Too many login attempts")
        if not auth.verify_password(body.password):
            limiter.failure(client)
            raise HTTPException(status_code=401, detail="Wrong password")
        limiter.success(client)
        response.set_cookie(
            SESSION_COOKIE,
            auth.issue_session(),
            max_age=12 * 60 * 60,
            httponly=True,
            secure=cfg.cookie_secure,
            samesite="strict",
            path="/",
        )
        return {"ok": True}

    @app.post("/api/logout")
    async def logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    async def me(_: Any = Depends(require_session)) -> dict[str, bool]:  # noqa: B008
        return {"authenticated": True}

    @app.get("/api/devices")
    async def devices(_: Any = Depends(require_session)) -> dict[str, Any]:  # noqa: B008
        result = await asyncio.to_thread(store.list_devices)
        online = await hub.online_devices()
        for device in result:
            device["online"] = device["device_id"] in online
        return {"devices": result}

    @app.get("/api/devices/{device_id}/history")
    async def device_history(
        device_id: str,
        minutes: Annotated[int, Query(ge=1, le=1440)] = 60,
        _: Any = Depends(require_session),  # noqa: B008
    ) -> dict[str, Any]:
        if not DEVICE_ID_RE.fullmatch(device_id):
            raise HTTPException(status_code=400, detail="Invalid device id")
        if not await asyncio.to_thread(store.get_device, device_id):
            raise HTTPException(status_code=404, detail="Device not found")
        history = await asyncio.to_thread(store.history, device_id, minutes)
        return {"device_id": device_id, "history": history}

    @app.websocket("/ws/agent/{device_id}")
    async def agent_socket(websocket: WebSocket, device_id: str) -> None:
        if not DEVICE_ID_RE.fullmatch(device_id) or not auth.verify_agent_key(
            websocket.headers.get("x-agent-key")
        ):
            await websocket.close(code=4401, reason="Unauthorized")
            return
        await hub.connect_agent(device_id, websocket)
        registered = False
        try:
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=10)
            hello = json.loads(raw)
            if hello.get("type") != "hello" or hello.get("device_id") != device_id:
                await websocket.close(code=4400, reason="A valid hello message is required")
                return
            await asyncio.to_thread(store.register_device, hello)
            registered = True
            await hub.send_agent(device_id, {"type": "hello.ack", "protocol": 1, "version": cfg.version})
            await hub.broadcast_viewers({"type": "device.online", "device_id": device_id})
            while True:
                message = await websocket.receive_text()
                if len(message) > 3_000_000:
                    await websocket.close(code=4409, reason="Message too large")
                    return
                payload = json.loads(message)
                message_type = payload.get("type")
                if message_type == "telemetry":
                    normalized = await asyncio.to_thread(store.record_telemetry, device_id, payload)
                    await hub.forward_to_subscribers(
                        device_id, {"type": "telemetry", "device_id": device_id, "data": normalized}
                    )
                elif message_type == "screen.frame":
                    frame = payload.get("jpeg")
                    if not isinstance(frame, str) or len(frame) > 2_500_000:
                        continue
                    await hub.forward_to_subscribers(
                        device_id,
                        {
                            "type": "screen.frame",
                            "device_id": device_id,
                            "jpeg": frame,
                            "width": payload.get("width"),
                            "height": payload.get("height"),
                            "ts": payload.get("ts"),
                        },
                    )
                elif message_type == "screen.status":
                    await hub.forward_to_subscribers(
                        device_id,
                        {
                            "type": "screen.status",
                            "device_id": device_id,
                            "active": bool(payload.get("active")),
                            "message": str(payload.get("message", ""))[:200],
                        },
                    )
        except (WebSocketDisconnect, asyncio.TimeoutError, json.JSONDecodeError):
            pass
        finally:
            await hub.disconnect_agent(device_id, websocket)
            if registered:
                await hub.broadcast_viewers({"type": "device.offline", "device_id": device_id})

    @app.websocket("/ws/viewer")
    async def viewer_socket(websocket: WebSocket) -> None:
        session = auth.verify_session(websocket.cookies.get(SESSION_COOKIE))
        origin = websocket.headers.get("origin")
        host = websocket.headers.get("host")
        if not session or not origin or urlsplit(origin).netloc != host:
            await websocket.close(code=4401, reason="Unauthorized")
            return
        await hub.connect_viewer(websocket)
        await hub.send_viewer(websocket, {"type": "hello", "version": cfg.version})
        try:
            while True:
                payload = await websocket.receive_json()
                command = payload.get("type")
                device_id = str(payload.get("device_id", ""))
                if command == "subscribe":
                    if not DEVICE_ID_RE.fullmatch(device_id):
                        await hub.send_viewer(websocket, {"type": "error", "message": "Invalid device"})
                        continue
                    old, remaining = await hub.subscribe(websocket, device_id)
                    if old and old != device_id and remaining == 0:
                        await hub.send_agent(old, {"type": "screen.stop"})
                elif command == "screen.start":
                    device = await asyncio.to_thread(store.get_device, device_id)
                    if not device or not bool(device["screen_allowed"]):
                        await hub.send_viewer(
                            websocket,
                            {"type": "error", "message": "Screen sharing is disabled on this PC"},
                        )
                        continue
                    await hub.subscribe(websocket, device_id)
                    if not await hub.send_agent(device_id, {"type": "screen.start"}):
                        await hub.send_viewer(websocket, {"type": "error", "message": "PC is offline"})
                elif command == "screen.stop":
                    old, remaining = await hub.unsubscribe(websocket)
                    if old and remaining == 0:
                        await hub.send_agent(old, {"type": "screen.stop"})
                elif command == "ping":
                    await hub.send_viewer(websocket, {"type": "pong"})
        except (WebSocketDisconnect, json.JSONDecodeError):
            pass
        finally:
            device_id, remaining = await hub.disconnect_viewer(websocket)
            if device_id and remaining == 0:
                await hub.send_agent(device_id, {"type": "screen.stop"})

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> FileResponse:
        return FileResponse(STATIC / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest() -> FileResponse:
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    @app.exception_handler(404)
    async def not_found(_: Request, __: Exception) -> JSONResponse:
        return JSONResponse({"detail": "Not found"}, status_code=404)

    return app


app = create_app()
