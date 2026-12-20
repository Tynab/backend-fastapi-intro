import hashlib
import secrets
import threading
from datetime import timedelta
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .models import LoginFailure, LoginSession, User, now_utc

SESSION_DAYS = 7
COOKIE_NAME = "task_session"
LOGIN_WINDOW = timedelta(minutes=15)
# Ngoài giới hạn cho từng cặp (email, IP), một IP hay một tài khoản bị chặn khi tổng số lần sai
# gấp nhiều lần giới hạn đó: chặn dò mật khẩu rải trên nhiều email hoặc nhiều IP.
WIDE_LIMIT_FACTOR = 5
HASH_WAIT_SECONDS = 10
password_hasher = PasswordHasher()


class PasswordHashBusy(Exception):
    """Đang có quá nhiều yêu cầu băm mật khẩu cùng lúc."""


class HashingSlots:
    """Giới hạn số phép Argon2 chạy song song.

    Mỗi phép băm dùng khoảng 64 MB RAM. Không giới hạn thì vài chục yêu cầu đăng nhập
    cùng lúc (dù sai mật khẩu) đủ làm server hết bộ nhớ.
    """

    def __init__(self, size: int):
        self._semaphore = threading.BoundedSemaphore(size)

    def __enter__(self):
        if not self._semaphore.acquire(timeout=HASH_WAIT_SECONDS):
            raise PasswordHashBusy
        return self

    def __exit__(self, *exc) -> None:
        self._semaphore.release()


def hash_password(password: str, slots: HashingSlots) -> str:
    with slots:
        return password_hasher.hash(password)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return password_hasher.hash(secrets.token_urlsafe(16))


def verify_password(password_hash: str | None, password: str, slots: HashingSlots) -> bool:
    """Kiểm tra mật khẩu. Khi không có tài khoản vẫn chạy Argon2 để thời gian phản hồi như nhau."""
    with slots:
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


def revoke_other_sessions(db: Session, user: User, keep_token: str | None) -> None:
    query = delete(LoginSession).where(LoginSession.user_id == user.id)
    if keep_token:
        query = query.where(LoginSession.token_hash != hash_token(keep_token))
    db.execute(query)


def login_retry_after(db: Session, email: str, ip: str, max_failures: int) -> int:
    """Số giây phải chờ trước khi được thử đăng nhập tiếp; 0 nếu không bị chặn."""
    now = now_utc()
    since = now - LOGIN_WINDOW
    recent = select(LoginFailure.created_at).where(LoginFailure.created_at > since)
    checks = (
        (recent.where(LoginFailure.email == email, LoginFailure.ip == ip), max_failures),
        (recent.where(LoginFailure.ip == ip), max_failures * WIDE_LIMIT_FACTOR),
        (recent.where(LoginFailure.email == email), max_failures * WIDE_LIMIT_FACTOR),
    )
    wait = 0
    for query, limit in checks:
        count = db.scalar(select(func.count()).select_from(query.subquery()))
        if count >= limit:
            # Được thử lại khi lần sai cũ nhất trong nhóm `limit` lần gần nhất ra khỏi cửa sổ.
            oldest = db.scalar(query.order_by(LoginFailure.created_at.desc()).offset(limit - 1).limit(1))
            wait = max(wait, int((oldest + LOGIN_WINDOW - now).total_seconds()) + 1)
    return wait


def record_login_failure(db: Session, email: str, ip: str) -> None:
    db.execute(delete(LoginFailure).where(LoginFailure.created_at <= now_utc() - LOGIN_WINDOW))
    db.add(LoginFailure(email=email, ip=ip))
    db.commit()


def clear_login_failures(db: Session, email: str, ip: str) -> None:
    db.execute(delete(LoginFailure).where(LoginFailure.email == email, LoginFailure.ip == ip))
