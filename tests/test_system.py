import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from app import config
from app.config import Settings, get_settings
from app.database import Base, make_session_factory, normalize_database_url
from app.main import create_app
from app.migrate import alembic_config, upgrade_database


def test_static_page_and_security_headers(app):
    client = TestClient(app)
    page = client.get("/")
    assert "TaskFlow AI" in page.text
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert client.get("/static/app.js").status_code == 200
    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "content-security-policy" not in docs.headers


def test_origin_check_blocks_cross_site_writes(app):
    client = TestClient(app)
    blocked = client.post("/api/auth/logout", headers={"Origin": "https://other.example"})
    assert blocked.status_code == 403
    assert blocked.json() == {"detail": "Nguồn yêu cầu không hợp lệ"}
    assert blocked.headers["x-content-type-options"] == "nosniff"
    assert client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/auth/logout", headers={"Origin": "http://testserver"}).status_code == 204
    assert client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 204
    assert client.get("/api/health", headers={"Origin": "https://other.example"}).status_code == 200


def test_health_reports_database(app):
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "ai_mode": "demo"}


def test_health_returns_503_when_database_is_down(app, tmp_path):
    app.state.engine = create_engine(f"sqlite:///{tmp_path / 'missing' / 'nowhere.db'}")
    response = TestClient(app).get("/api/health")
    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"


def test_settings_file_is_read_lazily(clean_env, tmp_path):
    (tmp_path / ".env").write_text("AI_MODE=demo\nLOGIN_MAX_FAILURES=7\n")
    assert get_settings().login_max_failures == 7


def test_app_is_not_created_at_import(clean_env, tmp_path):
    import app.main as main_module

    clean_env.setattr(main_module, "_app", None)
    clean_env.setenv("AI_MODE", "demo")
    clean_env.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'lazy.db'}")
    created = main_module.app
    assert created is main_module.app
    assert created.state.settings.ai_mode == "demo"
    with pytest.raises(AttributeError):
        main_module.not_there  # noqa: B018
    created.state.engine.dispose()


def test_startup_creates_tables(tmp_path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'startup.db'}", ai_mode="demo"))
    with TestClient(app) as client:
        response = client.post(
            "/api/auth/register",
            json={"name": "Lan", "email": "lan@example.com", "password": "password1234"},
        )
        assert response.status_code == 201


def test_sqlite_enforces_foreign_keys(tmp_path):
    engine, _ = make_session_factory(f"sqlite:///{tmp_path / 'fk.db'}")
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1
    finally:
        engine.dispose()


@pytest.mark.parametrize("url", [
    "postgresql://postgres.ref:password@pooler.example.com:5432/postgres?sslmode=require",
    "postgres://postgres.ref:password@pooler.example.com:5432/postgres?sslmode=require",
])
def test_supabase_url_uses_psycopg_driver_without_connecting(url):
    engine, _ = make_session_factory(url)
    try:
        assert engine.url.drivername == "postgresql+psycopg"
        assert engine.url.query["sslmode"] == "require"
    finally:
        engine.dispose()


def test_other_urls_are_left_alone():
    assert normalize_database_url("sqlite:///./x.db") == "sqlite:///./x.db"
    assert normalize_database_url("postgresql+psycopg://u@h/db") == "postgresql+psycopg://u@h/db"


ENV_NAMES = (
    "DATABASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_MAX_OUTPUT_TOKENS", "AI_MODE", "COOKIE_SECURE",
    "AI_MAX_REQUESTS_PER_HOUR", "LOGIN_MAX_FAILURES", "REGISTRATION_ENABLED", "ALLOWED_EMAIL_DOMAINS",
    "PASSWORD_HASH_CONCURRENCY", "AUTO_MIGRATE", "REGISTER_MAX_PER_HOUR", "TRUSTED_ORIGINS",
)


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # không đọc .env của máy đang chạy test
    return monkeypatch


def test_settings_defaults(clean_env):
    settings = get_settings()
    assert settings == Settings()


def test_settings_parse_env(clean_env):
    clean_env.setenv("AI_MODE", " Demo ")
    clean_env.setenv("COOKIE_SECURE", "yes")
    clean_env.setenv("AI_MAX_REQUESTS_PER_HOUR", "5")
    clean_env.setenv("OPENAI_MODEL", "")
    clean_env.setenv("ALLOWED_EMAIL_DOMAINS", "Company.vn, @partner.vn,")
    clean_env.setenv("REGISTRATION_ENABLED", "false")
    clean_env.setenv("TRUSTED_ORIGINS", "https://a.example.com/, http://localhost:3000")
    settings = get_settings()
    assert settings.trusted_origins == ("https://a.example.com", "http://localhost:3000")
    assert settings.allowed_email_domains == ("company.vn", "partner.vn")
    assert settings.registration_enabled is False
    assert settings.email_allowed("a@COMPANY.vn") and not settings.email_allowed("a@gmail.com")
    assert settings.ai_mode == "demo"
    assert settings.cookie_secure is True
    assert settings.ai_max_requests_per_hour == 5
    assert settings.openai_model == "gpt-5-mini"


@pytest.mark.parametrize(("name", "value"), [
    ("AI_MODE", "gpt"),
    ("COOKIE_SECURE", "maybe"),
    ("AI_MAX_REQUESTS_PER_HOUR", "many"),
    ("AI_MAX_REQUESTS_PER_HOUR", "0"),
    ("LOGIN_MAX_FAILURES", "-1"),
    ("PASSWORD_HASH_CONCURRENCY", "0"),
    ("OPENAI_MAX_OUTPUT_TOKENS", "5"),
    ("REGISTRATION_ENABLED", "sometimes"),
    ("REGISTER_MAX_PER_HOUR", "0"),
    ("TRUSTED_ORIGINS", "taskflow.example.com"),
    ("TRUSTED_ORIGINS", "https://taskflow.example.com/app"),
])
def test_settings_reject_bad_values(clean_env, name, value):
    clean_env.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        config.get_settings()


def schema_diff(engine):
    with engine.connect() as connection:
        return compare_metadata(MigrationContext.configure(connection), Base.metadata)


@pytest.fixture
def empty_engine(database_url):
    """Database trống: file SQLite mới, hoặc TEST_DATABASE_URL đã xóa sạch bảng."""
    engine, _ = make_session_factory(database_url)

    def wipe():
        Base.metadata.drop_all(engine)
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE IF EXISTS alembic_version"))

    wipe()
    yield engine
    wipe()
    engine.dispose()


def test_migrations_match_models(empty_engine):
    upgrade_database(empty_engine)
    assert schema_diff(empty_engine) == []
    upgrade_database(empty_engine)  # chạy lại không lỗi


def test_database_created_before_alembic_is_upgraded(empty_engine):
    engine = empty_engine
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        connection.execute(text("DROP TABLE alembic_version"))
        connection.execute(text(
            "INSERT INTO users (name, email, password_hash, created_at) VALUES ('Lan', 'lan@example.com', 'x', '2026-01-01')"
        ))
    upgrade_database(engine)
    tables = set(inspect(engine).get_table_names())
    assert {"login_failures", "alembic_version"} <= tables
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0003"
        assert connection.execute(text("SELECT count(*) FROM users")).scalar() == 1
    assert schema_diff(engine) == []


def test_database_created_by_the_first_polished_release_is_upgraded(empty_engine):
    """Bản PR #1 (trước Alembic) đã tạo sẵn index ix_login_sessions_expires_at bằng create_all()."""
    engine = empty_engine
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        connection.execute(text("DROP TABLE alembic_version"))
        connection.execute(text("CREATE INDEX ix_login_sessions_expires_at ON login_sessions (expires_at)"))
    upgrade_database(engine)
    assert schema_diff(engine) == []


def test_concurrent_startups_migrate_once(empty_engine):
    import threading

    errors = []

    def start():
        try:
            upgrade_database(empty_engine)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    if empty_engine.dialect.name != "postgresql":
        pytest.skip("Khóa migration giữa các worker chỉ áp dụng cho PostgreSQL")
    threads = [threading.Thread(target=start) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert schema_diff(empty_engine) == []


def test_trusted_origins_allow_writes_behind_a_proxy(make_app):
    app = make_app(trusted_origins=("https://TaskFlow.example.com/",))
    client = TestClient(app)
    assert client.post("/api/auth/logout", headers={"Origin": "https://taskflow.example.com"}).status_code == 204
    assert client.post("/api/auth/logout", headers={"Origin": "https://other.example.com"}).status_code == 403


def test_startup_can_skip_migrations(tmp_path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'manual.db'}", ai_mode="demo", auto_migrate=False))
    with TestClient(app):
        assert inspect(app.state.engine).get_table_names() == []
