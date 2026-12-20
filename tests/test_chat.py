import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError

from app import ai_service
from app.models import ChatMessage, Task, User


def test_chat_only_receives_visible_tasks_and_has_limit(app, account):
    lan = account(app, "Lan", "lan@example.com")
    minh = account(app, "Minh", "minh@example.com")
    lan.post("/api/tasks", json={"title": "Việc của Lan"})
    minh.post("/api/tasks", json={"title": "Việc của Minh"})
    seen = []

    def fake_provider(message, history, tasks, **kwargs):
        seen.append(([task.title for task in tasks], [item.content for item in history], [task.assignee.name for task in tasks]))
        return f"Đã nhận: {message}"

    app.state.chat_provider = fake_provider
    assert lan.post("/api/chat", json={"message": "Việc nào gấp?"}).json()["reply"] == "Đã nhận: Việc nào gấp?"
    assert seen[0][0] == ["Việc của Lan"]
    assert seen[0][2] == ["Lan"]
    assert len(lan.get("/api/chat/history").json()) == 2
    assert minh.get("/api/chat/history").json() == []
    assert lan.post("/api/chat", json={"message": "Còn gì nữa?"}).status_code == 200
    assert seen[1][1] == ["Việc nào gấp?", "Đã nhận: Việc nào gấp?"]
    limited = lan.post("/api/chat", json={"message": "Lần ba"})
    assert limited.status_code == 429
    assert "giới hạn" in limited.json()["detail"]


def test_chat_requires_login_and_validates_message(app, account):
    assert TestClient(app).post("/api/chat", json={"message": "Xin chào"}).status_code == 401
    lan = account(app, "Lan", "lan@example.com")
    assert lan.post("/api/chat", json={"message": ""}).status_code == 422
    assert lan.post("/api/chat", json={"message": "x" * 2001}).status_code == 422


def test_chat_needs_key_in_openai_mode(make_app, account):
    app = make_app(ai_mode="openai")
    user = account(app, "Lan", "lan@example.com")
    response = user.post("/api/chat", json={"message": "Xin chào"})
    assert response.status_code == 503
    assert "OPENAI_API_KEY" in response.json()["detail"]


def test_provider_error_returns_502_and_saves_nothing(app, account):
    lan = account(app, "Lan", "lan@example.com")

    def broken_provider(*args, **kwargs):
        raise APIConnectionError(request=None)

    app.state.chat_provider = broken_provider
    response = lan.post("/api/chat", json={"message": "Xin chào"})
    assert response.status_code == 502
    assert lan.get("/api/chat/history").json() == []
    # Lỗi không bị tính vào giới hạn mỗi giờ.
    app.state.chat_provider = ai_service.ask_demo
    assert lan.post("/api/chat", json={"message": "Thử lại"}).status_code == 200


def test_one_question_at_a_time_per_user(app, account):
    lan = account(app, "Lan", "lan@example.com")
    minh = account(app, "Minh", "minh@example.com")
    lan_id = lan.get("/api/auth/me").json()["id"]
    locks = app.state.chat_locks
    assert locks.acquire(lan_id)
    try:
        busy = lan.post("/api/chat", json={"message": "Xin chào"})
        assert busy.status_code == 429
        assert minh.post("/api/chat", json={"message": "Xin chào"}).status_code == 200
    finally:
        locks.release(lan_id)
    assert lan.post("/api/chat", json={"message": "Xin chào"}).status_code == 200


def test_lock_is_released_after_errors(app, account):
    lan = account(app, "Lan", "lan@example.com")

    def failing_provider(*args, **kwargs):
        raise RuntimeError("empty")

    app.state.chat_provider = failing_provider
    assert lan.post("/api/chat", json={"message": "Một"}).status_code == 502
    assert lan.post("/api/chat", json={"message": "Hai"}).status_code == 502


def test_demo_provider_summarises_open_high_priority_tasks():
    owner = User(name="Lan", email="lan@example.com", password_hash="x")
    tasks = [
        Task(title="Gấp", status="todo", priority="high", assignee=owner),
        Task(title="Xong rồi", status="done", priority="high", assignee=owner),
        Task(title="Thường", status="doing", priority="medium", assignee=owner),
    ]
    reply = ai_service.ask_demo("Việc nào gấp?", [], tasks)
    assert "2 công việc chưa hoàn thành" in reply
    assert "1 việc ưu tiên cao: Gấp" in reply
    assert "Chưa có" not in reply
    assert "chưa có công việc" in ai_service.ask_demo("?", [], []).lower()


def test_task_context_is_bounded():
    owner = User(name="Lan", email="lan@example.com", password_hash="x")
    task = Task(id=1, title="t" * 500, description="d" * 900, status="todo", priority="low", assignee=owner)
    context = ai_service.task_context([task])
    assert "t" * 160 in context and "t" * 161 not in context
    assert "d" * 300 in context and "d" * 301 not in context
    assert '"assignee": "Lan"' in context


class FakeClientFactory:
    def __init__(self, output_text):
        self.output_text = output_text
        self.captured = {}

    def __call__(self, **kwargs):
        self.captured["client"] = kwargs
        factory = self

        class Responses:
            def create(self, **kwargs):
                factory.captured.update(kwargs)
                return type("Result", (), {"output_text": factory.output_text})()

        return type("Client", (), {"responses": Responses()})()


def test_openai_adapter_uses_responses_api_and_bounded_context(monkeypatch):
    fake = FakeClientFactory("  Gợi ý hoàn thành việc.  ")
    monkeypatch.setattr(ai_service, "OpenAI", fake)
    history = [ChatMessage(role="user", content="Trước đó"), ChatMessage(role="assistant", content="Trả lời")]
    reply = ai_service.ask_openai("Hôm nay làm gì?", history, [], api_key="test-key", model="test-model")
    assert reply == "Gợi ý hoàn thành việc."
    assert fake.captured["model"] == "test-model"
    assert fake.captured["store"] is False
    assert fake.captured["instructions"] == ai_service.INSTRUCTIONS
    assert fake.captured["client"]["api_key"] == "test-key"
    assert fake.captured["client"]["timeout"] == 20.0
    assert [item["role"] for item in fake.captured["input"]] == ["user", "assistant", "user"]
    assert "Chưa có công việc nào" in fake.captured["input"][-1]["content"]


def test_openai_adapter_rejects_empty_reply(monkeypatch):
    monkeypatch.setattr(ai_service, "OpenAI", FakeClientFactory("   "))
    with pytest.raises(RuntimeError):
        ai_service.ask_openai("Xin chào", [], [], api_key="k", model="m")
