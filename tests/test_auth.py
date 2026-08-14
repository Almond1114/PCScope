import unittest

from backend.auth import (
    AuthManager,
    ConfigurationError,
    LoginLimiter,
    validate_runtime_secrets,
)


class AuthManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.auth = AuthManager(
            "correct-horse-battery-staple",
            "agent-key-with-more-than-24-characters",
            "session-secret-with-more-than-32-characters-total",
            session_ttl_seconds=60,
        )

    def test_password_and_agent_key_are_checked(self) -> None:
        self.assertTrue(self.auth.verify_password("correct-horse-battery-staple"))
        self.assertFalse(self.auth.verify_password("wrong"))
        self.assertTrue(self.auth.verify_agent_key("agent-key-with-more-than-24-characters"))
        self.assertFalse(self.auth.verify_agent_key("wrong"))

    def test_session_round_trip_tamper_and_expiry(self) -> None:
        token = self.auth.issue_session(now=1_000)
        session = self.auth.verify_session(token, now=1_030)
        self.assertIsNotNone(session)
        self.assertEqual(session.subject, "viewer")
        self.assertIsNone(self.auth.verify_session(token + "x", now=1_030))
        self.assertIsNone(self.auth.verify_session(token, now=1_060))

    def test_runtime_secret_validation(self) -> None:
        validate_runtime_secrets("long-password", "a" * 24, "b" * 32)
        with self.assertRaises(ConfigurationError):
            validate_runtime_secrets("short", "a" * 24, "b" * 32)

    def test_login_limiter_resets_after_success(self) -> None:
        limiter = LoginLimiter(attempts=2, window_seconds=10)
        limiter.failure("client", now=1)
        self.assertTrue(limiter.allowed("client", now=2))
        limiter.failure("client", now=2)
        self.assertFalse(limiter.allowed("client", now=3))
        limiter.success("client")
        self.assertTrue(limiter.allowed("client", now=3))


if __name__ == "__main__":
    unittest.main()

