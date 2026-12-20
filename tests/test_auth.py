import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.models import LoginFailure, LoginSession, RegisterAttempt, Task, User, now_utc
from app.security import HashingSlots, hash_password, hash_token, verify_password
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


def add_failures(app, count: int, *, email: str = "lan@example.com", ip: str = "testclient", age_minutes: int = 0):
    with app.state.session_factory() as db:
        created = now_utc() - timedelta(minutes=age_minutes)
        db.add_all([LoginFailure(email=email, ip=ip, created_at=created) for _ in range(count)])
        db.commit()


def login(client, email="lan@example.com", password=PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_old_failures_leave_the_window(make_app, account):
    app = make_app(login_max_failures=3)
    client = account(app, "Lan", "lan@example.com")
    add_failures(app, 3, age_minutes=16)
    assert login(client).status_code == 200
    add_failures(app, 3, age_minutes=10)
    blocked = login(client)
    assert blocked.status_code == 429
    assert 0 < int(blocked.headers["retry-after"]) <= 5 * 60 + 1


def test_failures_from_many_ips_lock_the_account(make_app, account):
    app = make_app(login_max_failures=2)  # giới hạn rộng = 2 x 5 = 10
    client = account(app, "Lan", "lan@example.com")
    for index in range(10):
        add_failures(app, 1, ip=f"10.0.0.{index}")
    assert login(client).status_code == 429


def test_failures_on_many_emails_block_the_ip(make_app, account):
    app = make_app(login_max_failures=2)
    client = account(app, "Lan", "lan@example.com")
    for index in range(10):
        add_failures(app, 1, email=f"user{index}@example.com")
    assert login(client).status_code == 429


def test_old_failures_are_purged(make_app, account):
    app = make_app(login_max_failures=3)
    client = account(app, "Lan", "lan@example.com")
    add_failures(app, 5, email="old@example.com", age_minutes=30)
    login(client, password="incorrect")
    with app.state.session_factory() as db:
        assert db.scalar(select(func.count(LoginFailure.id))) == 1


def test_busy_password_hashing_returns_503(app):
    app.state.hashing_slots = HashingSlots(1, wait_seconds=0.05)
    app.state.hashing_slots._semaphore.acquire()
    try:
        response = login(TestClient(app))
    finally:
        app.state.hashing_slots._semaphore.release()
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert login(TestClient(app)).status_code == 401


def test_login_flood_does_not_block_other_endpoints(app, account):
    import threading
    import time

    client = account(app, "Lan", "lan@example.com")
    app.state.hashing_slots = HashingSlots(1, wait_seconds=1.5)
    app.state.hashing_slots._semaphore.acquire()  # giả lập mọi chỗ băm mật khẩu đang bận
    results = []
    waiting = [threading.Thread(target=lambda: results.append(login(TestClient(app)).status_code)) for _ in range(60)]
    try:
        for thread in waiting:
            thread.start()
        time.sleep(0.2)
        started = time.monotonic()
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/tasks").status_code == 200
        assert time.monotonic() - started < 1.0
    finally:
        app.state.hashing_slots._semaphore.release()
        for thread in waiting:
            thread.join()
    assert len(results) == 60


def test_failure_is_recorded_before_the_password_check(app, account, monkeypatch):
    import app.routers.auth as auth_router

    client = account(app, "Lan", "lan@example.com")
    seen = []

    def spy(password_hash, password):
        with app.state.session_factory() as db:
            seen.append(db.scalar(select(func.count(LoginFailure.id))))
        return verify_password(password_hash, password)

    monkeypatch.setattr(auth_router, "verify_password", spy)
    assert login(client).status_code == 200
    assert seen == [1]
    with app.state.session_factory() as db:
        assert db.scalar(select(func.count(LoginFailure.id))) == 0  # đăng nhập đúng thì xóa


def test_password_change_and_delete_are_throttled(make_app, account):
    app = make_app(login_max_failures=3)
    client = account(app, "Lan", "lan@example.com")
    wrong = secrets.token_urlsafe(12)
    for _ in range(2):
        attempt = {"current_password": wrong, "new_password": secrets.token_urlsafe(12)}
        assert client.post("/api/auth/password", json=attempt).status_code == 403
    assert client.request("DELETE", "/api/auth/me", json={"password": wrong}).status_code == 403
    blocked = client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": secrets.token_urlsafe(12)})
    assert blocked.status_code == 429
    assert client.request("DELETE", "/api/auth/me", json={"password": PASSWORD}).status_code == 429
    assert login(TestClient(app)).status_code == 429  # cùng email, cùng IP


def test_registration_is_limited_per_ip(make_app):
    app = make_app(register_max_per_hour=3)
    client = TestClient(app)
    def register(index):
        return client.post("/api/auth/register", json={"name": "Lan", "email": f"u{index}@example.com", "password": PASSWORD})
    assert [register(index).status_code for index in range(3)] == [201, 201, 201]
    blocked = register(3)
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0
    with app.state.session_factory() as db:
        db.execute(update(RegisterAttempt).values(created_at=now_utc() - timedelta(hours=2)))
        db.commit()
    assert register(4).status_code == 201


def test_registration_can_be_closed(make_app):
    app = make_app(registration_enabled=False)
    response = TestClient(app).post("/api/auth/register", json={"name": "Lan", "email": "lan@example.com", "password": PASSWORD})
    assert response.status_code == 403


def test_registration_limited_to_allowed_domains(make_app):
    app = make_app(allowed_email_domains=("@Company.vn", " partner.vn "))
    client = TestClient(app)
    def register(email):
        return client.post("/api/auth/register", json={"name": "Lan", "email": email, "password": PASSWORD})
    assert register("lan@gmail.com").status_code == 403
    assert register("lan@evilcompany.vn").status_code == 403
    assert register("lan@company.vn").status_code == 201
    assert register("minh@PARTNER.vn").status_code == 201


def test_change_password_logs_out_other_sessions(app, account):
    phone = account(app, "Lan", "lan@example.com")
    laptop = TestClient(app)
    assert login(laptop).status_code == 200
    new_password = secrets.token_urlsafe(16)
    wrong_password = secrets.token_urlsafe(16)

    def change(current, new):
        return laptop.post("/api/auth/password", json={"current_password": current, "new_password": new})

    assert change(wrong_password, new_password).status_code == 403
    assert change(PASSWORD, new_password[:5]).status_code == 422
    assert change(PASSWORD, PASSWORD).status_code == 422
    assert change(PASSWORD, new_password).status_code == 204
    assert laptop.get("/api/auth/me").status_code == 200
    assert phone.get("/api/auth/me").status_code == 401
    assert login(TestClient(app)).status_code == 401
    assert login(TestClient(app), password=new_password).status_code == 200


def test_delete_account(app, account):
    lan = account(app, "Lan", "lan@example.com")
    minh = account(app, "Minh", "minh@example.com")
    lan_id = lan.get("/api/auth/me").json()["id"]
    minh_id = minh.get("/api/auth/me").json()["id"]
    lan_own = lan.post("/api/tasks", json={"title": "Việc Lan tự tạo", "assignee_id": minh_id}).json()
    from_minh = minh.post("/api/tasks", json={"title": "Minh giao Lan", "assignee_id": lan_id}).json()
    lan.post("/api/chat", json={"message": "Xin chào"})

    assert lan.request("DELETE", "/api/auth/me", json={"password": "incorrect"}).status_code == 403
    response = lan.request("DELETE", "/api/auth/me", json={"password": PASSWORD})
    assert response.status_code == 204
    assert lan.get("/api/auth/me").status_code == 401
    assert minh.get(f"/api/tasks/{lan_own['id']}").status_code == 404
    returned = minh.get(f"/api/tasks/{from_minh['id']}").json()
    assert returned["assignee_id"] == minh_id
    with app.state.session_factory() as db:
        assert db.get(User, lan_id) is None
        assert db.scalar(select(func.count(LoginSession.id)).where(LoginSession.user_id == lan_id)) == 0
        assert db.scalar(select(func.count(Task.id))) == 1
    assert login(TestClient(app)).status_code == 401
    assert [user["name"] for user in minh.get("/api/users").json()] == ["Minh"]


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
