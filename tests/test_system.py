import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app import config
from app.config import Settings, get_settings
from app.database import make_session_factory, normalize_database_url
from app.main import create_app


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


@pytest.fixture
def clean_env(monkeypatch):
    for name in ("DATABASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL", "AI_MODE", "COOKIE_SECURE",
                 "AI_MAX_REQUESTS_PER_HOUR", "LOGIN_MAX_FAILURES"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_settings_defaults(clean_env):
    settings = get_settings()
    assert settings == Settings()


def test_settings_parse_env(clean_env):
    clean_env.setenv("AI_MODE", " Demo ")
    clean_env.setenv("COOKIE_SECURE", "yes")
    clean_env.setenv("AI_MAX_REQUESTS_PER_HOUR", "5")
    clean_env.setenv("OPENAI_MODEL", "")
    settings = get_settings()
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
])
def test_settings_reject_bad_values(clean_env, name, value):
    clean_env.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        config.get_settings()
