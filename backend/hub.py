from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from fastapi import WebSocket


class ConnectionHub:
    def __init__(self) -> None:
        self._agents: dict[str, WebSocket] = {}
        self._agent_locks: dict[str, asyncio.Lock] = {}
        self._viewers: dict[WebSocket, str | None] = {}
        self._viewer_locks: dict[WebSocket, asyncio.Lock] = {}
        self._subscriptions: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect_agent(self, device_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        old: WebSocket | None = None
        async with self._lock:
            old = self._agents.get(device_id)
            self._agents[device_id] = websocket
            self._agent_locks[device_id] = asyncio.Lock()
        if old and old is not websocket:
            try:
                await old.close(code=4000, reason="Replaced by a newer agent connection")
            except RuntimeError:
                pass

    async def disconnect_agent(self, device_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            if self._agents.get(device_id) is websocket:
                self._agents.pop(device_id, None)
                self._agent_locks.pop(device_id, None)

    async def connect_viewer(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._viewers[websocket] = None
            self._viewer_locks[websocket] = asyncio.Lock()

    async def disconnect_viewer(self, websocket: WebSocket) -> tuple[str | None, int]:
        async with self._lock:
            device_id = self._viewers.pop(websocket, None)
            self._viewer_locks.pop(websocket, None)
            if device_id:
                self._subscriptions[device_id].discard(websocket)
                remaining = len(self._subscriptions[device_id])
                if not remaining:
                    self._subscriptions.pop(device_id, None)
            else:
                remaining = 0
        return device_id, remaining

    async def subscribe(self, websocket: WebSocket, device_id: str) -> tuple[str | None, int]:
        async with self._lock:
            old = self._viewers.get(websocket)
            old_remaining = 0
            if old:
                self._subscriptions[old].discard(websocket)
                old_remaining = len(self._subscriptions[old])
                if not old_remaining:
                    self._subscriptions.pop(old, None)
            self._viewers[websocket] = device_id
            self._subscriptions[device_id].add(websocket)
        return old, old_remaining

    async def unsubscribe(self, websocket: WebSocket) -> tuple[str | None, int]:
        async with self._lock:
            device_id = self._viewers.get(websocket)
            self._viewers[websocket] = None
            if not device_id:
                return None, 0
            self._subscriptions[device_id].discard(websocket)
            remaining = len(self._subscriptions[device_id])
            if not remaining:
                self._subscriptions.pop(device_id, None)
            return device_id, remaining

    async def is_online(self, device_id: str) -> bool:
        async with self._lock:
            return device_id in self._agents

    async def online_devices(self) -> set[str]:
        async with self._lock:
            return set(self._agents)

    async def send_agent(self, device_id: str, payload: dict[str, Any]) -> bool:
        async with self._lock:
            websocket = self._agents.get(device_id)
            send_lock = self._agent_locks.get(device_id)
        if not websocket or not send_lock:
            return False
        try:
            async with send_lock:
                await websocket.send_json(payload)
            return True
        except RuntimeError:
            return False

    async def send_viewer(self, websocket: WebSocket, payload: dict[str, Any]) -> bool:
        async with self._lock:
            send_lock = self._viewer_locks.get(websocket)
        if not send_lock:
            return False
        try:
            async with send_lock:
                await websocket.send_json(payload)
            return True
        except RuntimeError:
            return False

    async def broadcast_viewers(self, payload: dict[str, Any]) -> None:
        async with self._lock:
            viewers = list(self._viewers)
        await asyncio.gather(
            *(self.send_viewer(viewer, payload) for viewer in viewers),
            return_exceptions=True,
        )

    async def forward_to_subscribers(self, device_id: str, payload: dict[str, Any]) -> None:
        async with self._lock:
            viewers = list(self._subscriptions.get(device_id, ()))
        await asyncio.gather(
            *(self.send_viewer(viewer, payload) for viewer in viewers),
            return_exceptions=True,
        )

