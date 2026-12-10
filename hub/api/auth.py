"""Hub PIN authentication backed by server-side sessions."""

import hashlib
import hmac
import math
import secrets
import sqlite3
import time
from pathlib import Path
from threading import Lock

from runtime import state

PIN_FILE = Path("/etc/pianobox/pin")
COOKIE = "pianobox_session"
COOKIE_PATH = "/"
SESSION_SECONDS = 7 * 24 * 60 * 60
ATTEMPT_LIMIT = 5
ATTEMPT_WINDOW = 60
UNREADABLE = "\0"

_attempts = []
_attempt_lock = Lock()


def read_pin():
    """Return the configured PIN, "" when disabled, or UNREADABLE."""
    try:
        value = PIN_FILE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    except OSError:
        # Fail closed: a configured but unreadable PIN must not open the Hub.
        return UNREADABLE
    return value


def required():
    return bool(read_pin())


def verify(value):
    expected = read_pin()
    if not value or not expected or expected == UNREADABLE:
        return False
    return hmac.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))


def pin_digest(pin):
    return hashlib.sha256(pin.encode("utf-8")).hexdigest()


def token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(pin):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    expires = now + SESSION_SECONDS
    with state.database(write=True) as db:
        db.execute("DELETE FROM auth_sessions WHERE expires <= ?", (now,))
        db.execute(
            "INSERT INTO auth_sessions (token, pin_digest, expires) VALUES (?,?,?)",
            (token_digest(token), pin_digest(pin), expires))
    return token


def session_valid(token):
    pin = read_pin()
    if not token or not pin or pin == UNREADABLE:
        return False
    try:
        with state.database() as db:
            row = db.execute(
                "SELECT pin_digest, expires FROM auth_sessions WHERE token=?",
                (token_digest(token),)).fetchone()
    except (OSError, sqlite3.Error):
        return False
    if row is None or int(row["expires"]) <= int(time.time()):
        return False
    return hmac.compare_digest(row["pin_digest"], pin_digest(pin))


def destroy_session(token):
    if not token:
        return
    try:
        with state.database(write=True) as db:
            db.execute("DELETE FROM auth_sessions WHERE token=?", (token_digest(token),))
    except (OSError, sqlite3.Error):
        # Clearing the cookie still signs this browser out; a failed row delete
        # only leaves a token that will expire with the session.
        pass


def retry_after():
    with _attempt_lock:
        now = time.monotonic()
        cutoff = now - ATTEMPT_WINDOW
        while _attempts and _attempts[0] <= cutoff:
            _attempts.pop(0)
        if len(_attempts) < ATTEMPT_LIMIT:
            return 0
        return max(1, math.ceil(_attempts[0] + ATTEMPT_WINDOW - now))


def record_failure():
    with _attempt_lock:
        _attempts.append(time.monotonic())


def reset_attempts():
    with _attempt_lock:
        _attempts.clear()
