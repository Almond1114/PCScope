from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass


class ConfigurationError(ValueError):
    """Raised when security-sensitive runtime configuration is unsafe."""


def validate_runtime_secrets(
    viewer_password: str, agent_key: str, session_secret: str
) -> None:
    if len(viewer_password) < 10:
        raise ConfigurationError("PCSCOPE_VIEWER_PASSWORD must be at least 10 characters")
    if len(agent_key) < 24:
        raise ConfigurationError("PCSCOPE_AGENT_KEY must be at least 24 characters")
    if len(session_secret) < 32:
        raise ConfigurationError("PCSCOPE_SESSION_SECRET must be at least 32 characters")
    banned = {"change-me", "changeme", "password", "secret"}
    for value in (viewer_password, agent_key, session_secret):
        if value.strip().lower() in banned or value.startswith("CHANGE_ME"):
            raise ConfigurationError("Replace all placeholder secrets before starting PCScope")


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


@dataclass(frozen=True)
class Session:
    subject: str
    issued_at: int
    expires_at: int


class AuthManager:
    def __init__(
        self,
        viewer_password: str,
        agent_key: str,
        session_secret: str,
        session_ttl_seconds: int = 12 * 60 * 60,
    ) -> None:
        self._password_digest = hashlib.sha256(viewer_password.encode("utf-8")).digest()
        self._agent_digest = hashlib.sha256(agent_key.encode("utf-8")).digest()
        self._secret = session_secret.encode("utf-8")
        self._ttl = session_ttl_seconds

    def verify_password(self, candidate: str) -> bool:
        digest = hashlib.sha256(candidate.encode("utf-8")).digest()
        return hmac.compare_digest(digest, self._password_digest)

    def verify_agent_key(self, candidate: str | None) -> bool:
        if not candidate:
            return False
        digest = hashlib.sha256(candidate.encode("utf-8")).digest()
        return hmac.compare_digest(digest, self._agent_digest)

    def issue_session(self, now: int | None = None) -> str:
        issued_at = int(time.time() if now is None else now)
        payload = {
            "sub": "viewer",
            "iat": issued_at,
            "exp": issued_at + self._ttl,
            "nonce": secrets.token_urlsafe(8),
        }
        body = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        signature = _b64encode(hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest())
        return f"{body}.{signature}"

    def verify_session(self, token: str | None, now: int | None = None) -> Session | None:
        if not token or token.count(".") != 1:
            return None
        body, supplied_signature = token.split(".", 1)
        expected_signature = _b64encode(
            hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(supplied_signature, expected_signature):
            return None
        try:
            payload = json.loads(_b64decode(body))
            issued_at = int(payload["iat"])
            expires_at = int(payload["exp"])
            subject = str(payload["sub"])
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            return None
        current = int(time.time() if now is None else now)
        if subject != "viewer" or issued_at > current + 60 or expires_at <= current:
            return None
        return Session(subject=subject, issued_at=issued_at, expires_at=expires_at)


class LoginLimiter:
    """Small in-memory limiter; a reverse proxy should add a second rate limit."""

    def __init__(self, attempts: int = 6, window_seconds: int = 300) -> None:
        self._attempts = attempts
        self._window = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> deque[float]:
        entries = self._failures[key]
        while entries and entries[0] <= now - self._window:
            entries.popleft()
        return entries

    def allowed(self, key: str, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            return len(self._trim(key, current)) < self._attempts

    def failure(self, key: str, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        with self._lock:
            self._trim(key, current).append(current)

    def success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

