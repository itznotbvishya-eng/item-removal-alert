"""Password hashing (Argon2id), session tokens, CSRF tokens, and rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# Argon2id with safe, modern parameters
_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
)

# Pre-computed dummy hash to mitigate user-enumeration timing differences
_DUMMY_HASH = _hasher.hash("dummy-timing-equalizer-never-matches")


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_password_dummy(password: str) -> None:
    """Perform a dummy verification so failed logins take similar time."""
    verify_password(password, _DUMMY_HASH)


def needs_rehash(password_hash: str) -> bool:
    """Return True if the stored hash should be upgraded."""
    try:
        return _hasher.check_needs_rehash(password_hash)
    except (InvalidHashError, VerificationError):
        return False


def validate_password_policy(password: str) -> str | None:
    """Validate password strength; return an error message or None if acceptable."""
    if len(password) < 10:
        return "Password must be at least 10 characters long."
    if len(password) > 128:
        return "Password must be at most 128 characters long."
    has_letter = any(ch.isalpha() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    if not (has_letter and has_digit):
        return "Password must contain at least one letter and one number."
    return None


def generate_session_token() -> str:
    """Generate a cryptographically secure opaque session token."""
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    """Hash a session token with SHA-256 before storing or querying in SQLite."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_csrf_token() -> str:
    """Generate a per-session CSRF token."""
    return secrets.token_urlsafe(32)


def constant_time_equal(a: str, b: str) -> bool:
    """Constant-time string comparison for CSRF tokens."""
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(UTC)


def session_expiry(ttl_minutes: int) -> datetime:
    """Return UTC expiry datetime for a new session."""
    return utc_now() + timedelta(minutes=ttl_minutes)


class LoginRateLimiter:
    """Thread-safe sliding-window rate limiter keyed by IP and/or username."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._attempts[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def is_limited(self, key: str) -> bool:
        """Return True if key has reached or exceeded max_attempts in the window."""
        now = time.monotonic()
        with self._lock:
            bucket = self._prune(key, now)
            return len(bucket) >= self.max_attempts

    def record_failure(self, key: str) -> None:
        """Record a failed login attempt."""
        now = time.monotonic()
        with self._lock:
            bucket = self._prune(key, now)
            bucket.append(now)

    def reset(self, key: str) -> None:
        """Clear recorded failures on successful login."""
        with self._lock:
            self._attempts.pop(key, None)
