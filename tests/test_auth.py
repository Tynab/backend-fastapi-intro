from datetime import timedelta

from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.models import LoginSession, User, now_utc
from app.security import LoginThrottle, hash_password, hash_token, verify_password
from tests.conftest import PASSWORD


def session_count(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(func.count(LoginSession.id)))


def test_register_login_me_logout(app, account):
    client = account(app, "Lan", "lan@example.com")
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "lan@example.com"
    assert "password_hash" not in me.json()
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    assert session_count(app) == 0


def test_session_cookie_flags(app):
    client = TestClient(app)
    client.post("/api/auth/register", json={"name": "Lan", "email": "lan@example.com", "password": PASSWORD})
    response = client.post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD})
    cookie = response.headers["set-cookie"].lower()
    assert "task_session=" in cookie
    assert "httponly" in cookie
    assert "path=/api" in cookie
    assert "samesite=lax" in cookie
    assert "max-age=604800" in cookie
    assert "secure" not in cookie


def test_secure_cookie_when_enabled(make_app):
    app = make_app(cookie_secure=True)
    client = TestClient(app)
    client.post("/api/auth/register", json={"name": "Lan", "email": "lan@example.com", "password": PASSWORD})
    response = client.post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD})
    assert "secure" in response.headers["set-cookie"].lower()


def test_validation_errors(app):
    client = TestClient(app)
    assert client.post("/api/auth/register", json={"name": "  ", "email": "lan@example.com", "password": PASSWORD}).status_code == 422
    assert client.post("/api/auth/register", json={"name": "Lan", "email": "wrong", "password": PASSWORD}).status_code == 422
    assert client.post("/api/auth/register", json={"name": "Lan", "email": "lan@example.com", "password": "short"}).status_code == 422
    assert client.post("/api/auth/login", json={"email": "lan@example.com", "password": "x" * 129}).status_code == 422
    assert client.post("/api/auth/login", json={"email": "lan@example.com", "password": ""}).status_code == 422


def test_name_is_trimmed_and_email_is_case_insensitive(app, account):
    client = TestClient(app)
    created = client.post("/api/auth/register", json={"name": "  Lan  ", "email": "Lan@Example.com", "password": PASSWORD})
    assert created.status_code == 201
    assert created.json() == {"id": created.json()["id"], "name": "Lan", "email": "lan@example.com"}
    duplicate = client.post("/api/auth/register", json={"name": "Lan", "email": "LAN@example.com", "password": PASSWORD})
    assert duplicate.status_code == 409
    assert client.post("/api/auth/login", json={"email": "LAN@EXAMPLE.COM", "password": PASSWORD}).status_code == 200


def test_wrong_password_and_unknown_email_look_the_same(app, account):
    client = account(app, "Lan", "lan@example.com")
    wrong = client.post("/api/auth/login", json={"email": "lan@example.com", "password": "incorrect"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "incorrect"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_expired_session_is_rejected(app, account):
    client = account(app, "Lan", "lan@example.com")
    with app.state.session_factory() as db:
        db.execute(update(LoginSession).values(expires_at=now_utc() - timedelta(seconds=1)))
        db.commit()
    assert client.get("/api/auth/me").status_code == 401


def test_login_replaces_session_of_same_browser(app, account):
    client = account(app, "Lan", "lan@example.com")
    old_token = client.cookies.get("task_session")
    assert client.post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD}).status_code == 200
    assert client.cookies.get("task_session") != old_token
    assert session_count(app) == 1
    stale = TestClient(app, cookies={"task_session": old_token})
    assert stale.get("/api/auth/me").status_code == 401


def test_other_browsers_keep_their_sessions(app, account):
    first = account(app, "Lan", "lan@example.com")
    second = TestClient(app)
    assert second.post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD}).status_code == 200
    assert first.get("/api/auth/me").status_code == 200
    assert second.get("/api/auth/me").status_code == 200


def test_expired_sessions_are_purged_on_login(app, account):
    account(app, "Lan", "lan@example.com")
    with app.state.session_factory() as db:
        db.add(LoginSession(user_id=1, token_hash=hash_token("old"), expires_at=now_utc() - timedelta(days=1)))
        db.commit()
    assert session_count(app) == 2
    TestClient(app).post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD})
    assert session_count(app) == 2  # phiên hết hạn bị xóa, phiên mới được thêm


def test_unknown_session_cookie(app):
    client = TestClient(app, cookies={"task_session": "not-a-real-token"})
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/logout").status_code == 204


def test_login_is_throttled_after_repeated_failures(make_app, account):
    app = make_app(login_max_failures=3)
    client = account(app, "Lan", "lan@example.com")
    for _ in range(3):
        assert client.post("/api/auth/login", json={"email": "lan@example.com", "password": "incorrect"}).status_code == 401
    blocked = client.post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD})
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0
    # Email khác từ cùng máy không bị ảnh hưởng.
    assert client.post("/api/auth/login", json={"email": "minh@example.com", "password": "incorrect"}).status_code == 401


def test_successful_login_resets_failures(make_app, account):
    app = make_app(login_max_failures=3)
    client = account(app, "Lan", "lan@example.com")
    for _ in range(2):
        client.post("/api/auth/login", json={"email": "lan@example.com", "password": "incorrect"})
    assert client.post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD}).status_code == 200
    for _ in range(2):
        client.post("/api/auth/login", json={"email": "lan@example.com", "password": "incorrect"})
    assert client.post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD}).status_code == 200


def test_login_throttle_window_expires():
    now = [1000.0]
    throttle = LoginThrottle(max_failures=2, window_seconds=60, clock=lambda: now[0])
    key = ("lan@example.com", "10.0.0.1")
    throttle.record_failure(key)
    throttle.record_failure(key)
    assert throttle.retry_after(key) == 61
    assert throttle.retry_after(("lan@example.com", "10.0.0.2")) == 0
    now[0] += 30
    assert 0 < throttle.retry_after(key) <= 31
    now[0] += 31
    assert throttle.retry_after(key) == 0


def test_old_password_hash_is_upgraded_on_login(app):
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    with app.state.session_factory() as db:
        db.add(User(name="Lan", email="lan@example.com", password_hash=weak))
        db.commit()
    response = TestClient(app).post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD})
    assert response.status_code == 200
    with app.state.session_factory() as db:
        upgraded = db.scalar(select(User.password_hash))
    assert upgraded != weak
    assert verify_password(upgraded, PASSWORD)


def test_corrupted_password_hash_does_not_crash(app):
    with app.state.session_factory() as db:
        db.add(User(name="Lan", email="lan@example.com", password_hash="not-a-hash"))
        db.commit()
    response = TestClient(app).post("/api/auth/login", json={"email": "lan@example.com", "password": PASSWORD})
    assert response.status_code == 401


def test_verify_password_without_hash_is_false():
    assert verify_password(None, PASSWORD) is False
    assert verify_password(hash_password(PASSWORD), PASSWORD) is True
