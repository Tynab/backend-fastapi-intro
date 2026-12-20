"""Đăng ký, đăng nhập và quản lý tài khoản.

Các endpoint ở đây đều băm hoặc kiểm tra mật khẩu bằng Argon2 (chậm và tốn RAM có chủ đích).
Chúng là `async def`: trước tiên giành một chỗ trong `HashingSlots` ngay trong event loop, rồi
mới chạy phần việc đồng bộ (database + Argon2) trong thread pool. Nhờ vậy một đợt dồn đăng nhập
chỉ chiếm vài thread, các API khác vẫn trả lời bình thường, và khi quá tải thì trả 503.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..dependencies import current_user, get_db
from ..models import Task, User
from ..schemas import AccountDeleteIn, LoginIn, PasswordChangeIn, RegisterIn, UserOut
from ..security import (
    COOKIE_NAME,
    SESSION_DAYS,
    clear_login_failures,
    create_login_session,
    hash_password,
    login_retry_after,
    needs_rehash,
    record_login_failure,
    record_register_attempt,
    register_retry_after,
    revoke_login_session,
    revoke_other_sessions,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def too_many(detail: str, retry_after: int) -> HTTPException:
    return HTTPException(status_code=429, detail=detail, headers={"Retry-After": str(retry_after)})


def check_password_with_throttle(db: Session, request: Request, email: str, password_hash: str | None, password: str) -> bool:
    """Kiểm tra mật khẩu có giới hạn số lần sai theo email và IP (dùng chung cho đăng nhập,
    đổi mật khẩu và xóa tài khoản, để không có lối nào dò mật khẩu không giới hạn)."""
    ip = client_ip(request)
    retry_after = login_retry_after(db, email, ip, request.app.state.settings.login_max_failures)
    if retry_after:
        raise too_many("Nhập sai mật khẩu quá nhiều lần, hãy thử lại sau", retry_after)
    record_login_failure(db, email, ip)
    if not verify_password(password_hash, password):
        return False
    clear_login_failures(db, email, ip)
    db.commit()
    return True


def set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME, value=token, max_age=SESSION_DAYS * 86400,
        httponly=True, secure=request.app.state.settings.cookie_secure,
        samesite="lax", path="/api",
    )


def _register(payload: RegisterIn, request: Request, db: Session) -> User:
    settings = request.app.state.settings
    email = str(payload.email).lower()
    if not settings.registration_enabled:
        raise HTTPException(status_code=403, detail="Đăng ký tài khoản đang đóng")
    if not settings.email_allowed(email):
        raise HTTPException(status_code=403, detail="Email này không thuộc tên miền được phép đăng ký")
    ip = client_ip(request)
    retry_after = register_retry_after(db, ip, settings.register_max_per_hour)
    if retry_after:
        raise too_many("Đăng ký quá nhiều lần từ địa chỉ này, hãy thử lại sau", retry_after)
    record_register_attempt(db, ip)
    user = User(name=payload.name, email=email, password_hash=hash_password(payload.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email đã được đăng ký") from None
    db.refresh(user)
    return user


@router.post("/register", response_model=UserOut, status_code=201)
async def register(payload: RegisterIn, request: Request, db: Session = Depends(get_db)):
    async with request.app.state.hashing_slots.reserve():
        return await run_in_threadpool(_register, payload, request, db)


def _login(payload: LoginIn, response: Response, request: Request, db: Session) -> User:
    email = str(payload.email).lower()
    user = db.scalar(select(User).where(User.email == email))
    if not check_password_with_throttle(db, request, email, user.password_hash if user else None, payload.password):
        raise HTTPException(status_code=401, detail="Email hoặc mật khẩu không đúng")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
    # Bỏ phiên cũ của trình duyệt này để một cookie không sống song song với phiên mới.
    revoke_login_session(db, request.cookies.get(COOKIE_NAME))
    token = create_login_session(db, user)
    set_session_cookie(response, request, token)
    return user


@router.post("/login", response_model=UserOut)
async def login(payload: LoginIn, response: Response, request: Request, db: Session = Depends(get_db)):
    async with request.app.state.hashing_slots.reserve():
        return await run_in_threadpool(_login, payload, response, request, db)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    revoke_login_session(db, request.cookies.get(COOKIE_NAME))
    response.delete_cookie(COOKIE_NAME, path="/api")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


def _change_password(payload: PasswordChangeIn, request: Request, db: Session, user: User) -> None:
    if not check_password_with_throttle(db, request, user.email, user.password_hash, payload.current_password):
        raise HTTPException(status_code=403, detail="Mật khẩu hiện tại không đúng")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=422, detail="Mật khẩu mới phải khác mật khẩu hiện tại")
    user.password_hash = hash_password(payload.new_password)
    revoke_other_sessions(db, user, keep_token=request.cookies.get(COOKIE_NAME))
    db.commit()


@router.post("/password", status_code=204)
async def change_password(
    payload: PasswordChangeIn, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user),
):
    """Đổi mật khẩu và đăng xuất mọi phiên khác của tài khoản."""
    async with request.app.state.hashing_slots.reserve():
        await run_in_threadpool(_change_password, payload, request, db, user)


def _delete_account(payload: AccountDeleteIn, request: Request, response: Response, db: Session, user: User) -> None:
    if not check_password_with_throttle(db, request, user.email, user.password_hash, payload.password):
        raise HTTPException(status_code=403, detail="Mật khẩu không đúng")
    db.execute(delete(Task).where(Task.created_by_id == user.id).execution_options(synchronize_session=False))
    db.execute(
        update(Task).where(Task.assignee_id == user.id).values(assignee_id=Task.created_by_id)
        .execution_options(synchronize_session=False)
    )
    db.delete(user)
    db.commit()
    response.delete_cookie(COOKIE_NAME, path="/api")


@router.delete("/me", status_code=204)
async def delete_account(
    payload: AccountDeleteIn, request: Request, response: Response,
    db: Session = Depends(get_db), user: User = Depends(current_user),
):
    """Xóa tài khoản: xóa việc mình tạo, trả việc người khác giao cho mình về người giao."""
    async with request.app.state.hashing_slots.reserve():
        await run_in_threadpool(_delete_account, payload, request, response, db, user)
