import hashlib
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import LoginSession, User, now_utc

SESSION_DAYS = 7
COOKIE_NAME = "task_session"
LOGIN_WINDOW_SECONDS = 15 * 60
password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return password_hasher.hash(secrets.token_urlsafe(16))


def verify_password(password_hash: str | None, password: str) -> bool:
    """Kiểm tra mật khẩu. Khi không có tài khoản vẫn chạy Argon2 để thời gian phản hồi như nhau."""
    try:
        return password_hasher.verify(password_hash or _dummy_hash(), password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return password_hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_login_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= now_utc()))
    db.add(LoginSession(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=now_utc() + timedelta(days=SESSION_DAYS),
    ))
    db.commit()
    return token


def revoke_login_session(db: Session, token: str | None) -> None:
    if not token:
        return
    login_session = db.scalar(select(LoginSession).where(LoginSession.token_hash == hash_token(token)))
    if login_session:
        db.delete(login_session)
        db.commit()


class LoginThrottle:
    """Đếm lần đăng nhập sai theo cặp (email, IP) trong bộ nhớ của một tiến trình.

    Khóa theo cặp thay vì chỉ theo email để người khác không thể cố tình nhập sai
    mà khóa tài khoản của nạn nhân ở mọi nơi.
    """

    def __init__(self, max_failures: int, window_seconds: int = LOGIN_WINDOW_SECONDS, clock=time.monotonic):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._clock = clock
        self._failures: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: tuple[str, str]) -> deque[float]:
        attempts = self._failures[key]
        cutoff = self._clock() - self.window_seconds
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if not attempts:
            del self._failures[key]
        return attempts

    def retry_after(self, key: tuple[str, str]) -> int:
        with self._lock:
            attempts = self._prune(key)
            if len(attempts) < self.max_failures:
                return 0
            return max(1, int(attempts[0] + self.window_seconds - self._clock()) + 1)

    def record_failure(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._prune(key)
            self._failures[key].append(self._clock())

    def reset(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._failures.pop(key, None)
