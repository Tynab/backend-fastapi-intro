"""Fixture dùng chung cho test.

Mặc định mỗi test chạy trên một file SQLite riêng. Đặt TEST_DATABASE_URL để chạy
cùng bộ test trên PostgreSQL thật (CI làm vậy); bảng được xóa và tạo lại cho mỗi test.
"""

import os

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Base
from app.main import create_app

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()
PASSWORD = "password1234"


@pytest.fixture
def database_url(tmp_path):
    return TEST_DATABASE_URL or f"sqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def make_app(database_url):
    apps = []

    def factory(**overrides):
        settings = Settings(**{"database_url": database_url, "ai_mode": "demo", **overrides})
        app = create_app(settings)
        if not apps:
            Base.metadata.drop_all(app.state.engine)
            Base.metadata.create_all(app.state.engine)
        apps.append(app)
        return app

    yield factory
    for app in apps:
        app.state.engine.dispose()
    if TEST_DATABASE_URL and apps:
        cleanup = create_app(Settings(database_url=database_url, ai_mode="demo"))
        Base.metadata.drop_all(cleanup.state.engine)
        cleanup.state.engine.dispose()


@pytest.fixture
def app(make_app):
    return make_app(ai_max_requests_per_hour=2)


@pytest.fixture
def account():
    def signup(app, name: str, email: str, password: str = PASSWORD) -> TestClient:
        client = TestClient(app)
        response = client.post("/api/auth/register", json={"name": name, "email": email, "password": password})
        assert response.status_code == 201, response.text
        response = client.post("/api/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        return client

    return signup
