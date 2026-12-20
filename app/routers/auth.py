from fastapi import APIRouter, Depends, HTTPException, Request, Response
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
    revoke_login_session,
    revoke_other_sessions,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME, value=token, max_age=SESSION_DAYS * 86400,
        httponly=True, secure=request.app.state.settings.cookie_secure,
        samesite="lax", path="/api",
    )


@router.post("/register", response_model=UserOut, status_code=201)
def register(payload: RegisterIn, request: Request, db: Session = Depends(get_db)):
    settings = request.app.state.settings
    email = str(payload.email).lower()
    if not settings.registration_enabled:
        raise HTTPException(status_code=403, detail="Đăng ký tài khoản đang đóng")
    if not settings.email_allowed(email):
        raise HTTPException(status_code=403, detail="Email này không thuộc tên miền được phép đăng ký")
    user = User(name=payload.name, email=email, password_hash=hash_password(payload.password, request.app.state.hashing_slots))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email đã được đăng ký") from None
    db.refresh(user)
    return user


@router.post("/login", response_model=UserOut)
def login(payload: LoginIn, response: Response, request: Request, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    ip = client_ip(request)
    retry_after = login_retry_after(db, email, ip, request.app.state.settings.login_max_failures)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Đăng nhập sai quá nhiều lần, hãy thử lại sau",
            headers={"Retry-After": str(retry_after)},
        )

    user = db.scalar(select(User).where(User.email == email))
    slots = request.app.state.hashing_slots
    if not verify_password(user.password_hash if user else None, payload.password, slots):
        record_login_failure(db, email, ip)
        raise HTTPException(status_code=401, detail="Email hoặc mật khẩu không đúng")
    clear_login_failures(db, email, ip)

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password, slots)
    # Bỏ phiên cũ của trình duyệt này để một cookie không sống song song với phiên mới.
    revoke_login_session(db, request.cookies.get(COOKIE_NAME))
    token = create_login_session(db, user)
    set_session_cookie(response, request, token)
    return user


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    revoke_login_session(db, request.cookies.get(COOKIE_NAME))
    response.delete_cookie(COOKIE_NAME, path="/api")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.post("/password", status_code=204)
def change_password(
    payload: PasswordChangeIn, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user),
):
    """Đổi mật khẩu và đăng xuất mọi phiên khác của tài khoản."""
    slots = request.app.state.hashing_slots
    if not verify_password(user.password_hash, payload.current_password, slots):
        raise HTTPException(status_code=403, detail="Mật khẩu hiện tại không đúng")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=422, detail="Mật khẩu mới phải khác mật khẩu hiện tại")
    user.password_hash = hash_password(payload.new_password, slots)
    revoke_other_sessions(db, user, keep_token=request.cookies.get(COOKIE_NAME))
    db.commit()


@router.delete("/me", status_code=204)
def delete_account(
    payload: AccountDeleteIn, request: Request, response: Response,
    db: Session = Depends(get_db), user: User = Depends(current_user),
):
    """Xóa tài khoản: xóa việc mình tạo, trả việc người khác giao cho mình về người giao."""
    if not verify_password(user.password_hash, payload.password, request.app.state.hashing_slots):
        raise HTTPException(status_code=403, detail="Mật khẩu không đúng")
    db.execute(delete(Task).where(Task.created_by_id == user.id).execution_options(synchronize_session=False))
    db.execute(
        update(Task).where(Task.assignee_id == user.id).values(assignee_id=Task.created_by_id)
        .execution_options(synchronize_session=False)
    )
    db.delete(user)
    db.commit()
    response.delete_cookie(COOKIE_NAME, path="/api")
