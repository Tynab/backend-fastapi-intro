import logging
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError, APITimeoutError, BadRequestError
from sqlalchemy import func, select

from app import ai_service
from app.models import ChatMessage, ChatUsage, Task, User, now_utc
from tests.conftest import PASSWORD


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


def add_pending_question(app, user_id: int, minutes_ago: float = 0) -> None:
    with app.state.session_factory() as db:
        db.add(ChatUsage(user_id=user_id, created_at=now_utc() - timedelta(minutes=minutes_ago)))
        db.commit()


def usage_count(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(func.count(ChatUsage.id)))


def test_one_question_at_a_time_per_user(app, account):
    lan = account(app, "Lan", "lan@example.com")
    minh = account(app, "Minh", "minh@example.com")
    add_pending_question(app, lan.get("/api/auth/me").json()["id"])
    busy = lan.post("/api/chat", json={"message": "Xin chào"})
    assert busy.status_code == 429
    assert "đang được xử lý" in busy.json()["detail"]
    assert minh.post("/api/chat", json={"message": "Xin chào"}).status_code == 200


def test_stale_pending_question_does_not_block(make_app, account):
    app = make_app()
    lan = account(app, "Lan", "lan@example.com")
    add_pending_question(app, lan.get("/api/auth/me").json()["id"], minutes_ago=3)
    assert lan.post("/api/chat", json={"message": "Xin chào"}).status_code == 200


def test_question_counts_while_waiting_for_ai(app, account):
    lan = account(app, "Lan", "lan@example.com")
    seen = []

    def slow_provider(message, history, tasks, **kwargs):
        with app.state.session_factory() as db:
            seen.append(db.scalar(select(func.count(ChatUsage.id)).where(ChatUsage.completed_at.is_(None))))
        return "OK"

    app.state.chat_provider = slow_provider
    assert lan.post("/api/chat", json={"message": "Câu hỏi"}).status_code == 200
    assert seen == [1]  # lượt dùng được ghi (và tính) trước khi AI trả lời
    with app.state.session_factory() as db:
        assert db.scalar(select(ChatUsage.completed_at)) is not None


def test_clearing_history_keeps_the_hourly_limit(app, account):
    lan = account(app, "Lan", "lan@example.com")
    assert lan.post("/api/chat", json={"message": "Một"}).status_code == 200
    assert lan.post("/api/chat", json={"message": "Hai"}).status_code == 200
    assert lan.delete("/api/chat/history").status_code == 204
    assert lan.post("/api/chat", json={"message": "Ba"}).status_code == 429


def test_clearing_history_does_not_release_a_pending_question(app, account):
    lan = account(app, "Lan", "lan@example.com")
    add_pending_question(app, lan.get("/api/auth/me").json()["id"])
    assert lan.delete("/api/chat/history").status_code == 204
    assert lan.post("/api/chat", json={"message": "Xin chào"}).status_code == 429


def fail_with(app, error):
    def provider(*args, **kwargs):
        raise error

    app.state.chat_provider = provider


REQUEST = httpx.Request("POST", "https://api.openai.com/v1/responses")


@pytest.mark.parametrize(("error", "refunded"), [
    (APIConnectionError(request=REQUEST), True),
    (BadRequestError("bad", response=httpx.Response(400, request=REQUEST), body=None), True),
    (APITimeoutError(request=REQUEST), False),
    (RuntimeError("Model không trả về nội dung (status=incomplete)"), False),
])
def test_only_unbilled_failures_are_refunded(app, account, error, refunded):
    lan = account(app, "Lan", "lan@example.com")
    fail_with(app, error)
    assert lan.post("/api/chat", json={"message": "Xin chào"}).status_code == 502
    assert usage_count(app) == (0 if refunded else 1)
    assert lan.get("/api/chat/history").json() == []
    # Lượt bị tính vẫn không chặn câu hỏi tiếp theo vì nó đã kết thúc.
    app.state.chat_provider = ai_service.ask_demo
    assert lan.post("/api/chat", json={"message": "Thử lại"}).status_code == 200


def test_usage_is_removed_with_the_account(app, account):
    lan = account(app, "Lan", "lan@example.com")
    lan.post("/api/chat", json={"message": "Xin chào"})
    assert usage_count(app) == 1
    assert lan.request("DELETE", "/api/auth/me", json={"password": PASSWORD}).status_code == 204
    assert usage_count(app) == 0


def test_clear_history(app, account):
    lan = account(app, "Lan", "lan@example.com")
    minh = account(app, "Minh", "minh@example.com")
    lan.post("/api/chat", json={"message": "Một"})
    minh.post("/api/chat", json={"message": "Hai"})
    assert lan.delete("/api/chat/history").status_code == 204
    assert lan.get("/api/chat/history").json() == []
    assert len(minh.get("/api/chat/history").json()) == 2
    history = minh.get("/api/chat/history").json()
    assert history[0]["created_at"].endswith(("Z", "+00:00"))


def test_context_prefers_open_urgent_tasks(app, account, monkeypatch):
    from app.routers import chat as chat_router

    monkeypatch.setattr(chat_router, "CONTEXT_TASK_LIMIT", 3)
    lan = account(app, "Lan", "lan@example.com")
    created = {}
    for title, extra in [
        ("Xong rồi", {"priority": "high"}),
        ("Thấp", {"priority": "low"}),
        ("Cao, hạn xa", {"priority": "high", "due_date": "2027-06-01"}),
        ("Cao, hạn gần", {"priority": "high", "due_date": "2027-01-01"}),
        ("Cao, chưa hạn", {"priority": "high"}),
        ("Trung bình", {}),
    ]:
        created[title] = lan.post("/api/tasks", json={"title": title, **extra}).json()["id"]
    lan.patch(f"/api/tasks/{created['Xong rồi']}", json={"status": "done"})
    seen = {}

    def provider(message, history, tasks, **kwargs):
        seen["titles"] = [task.title for task in tasks]
        seen["kwargs"] = kwargs
        return "OK"

    app.state.chat_provider = provider
    assert lan.post("/api/chat", json={"message": "Ưu tiên?"}).status_code == 200
    assert seen["titles"] == ["Cao, hạn gần", "Cao, hạn xa", "Cao, chưa hạn"]
    assert seen["kwargs"]["total_tasks"] == 6
    assert seen["kwargs"]["max_output_tokens"] == 2000


def test_provider_failure_is_logged(app, account, caplog):
    lan = account(app, "Lan", "lan@example.com")

    def broken_provider(*args, **kwargs):
        raise RuntimeError("Model không trả về nội dung (status=incomplete)")

    app.state.chat_provider = broken_provider
    with caplog.at_level(logging.WARNING, logger="taskflow.chat"):
        assert lan.post("/api/chat", json={"message": "Xin chào"}).status_code == 502
    assert "status=incomplete" in caplog.text
    assert "Xin chào" not in caplog.text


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
    task = Task(id=1, title="t" * 500, description="d" * 900, status="todo", priority="low", assignee=owner, creator=owner)
    context = ai_service.task_context([task])
    assert "t" * 160 in context and "t" * 161 not in context
    assert "d" * 300 in context and "d" * 301 not in context
    assert '"assignee": "Lan"' in context
    assert '"created_by": "Lan"' in context
    assert "quan trọng nhất" not in context
    assert "có 120 công việc" in ai_service.task_context([task], total=120)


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
    monkeypatch.setattr(ai_service, "_clients", {})
    history = [ChatMessage(role="user", content="Trước đó"), ChatMessage(role="assistant", content="Trả lời")]
    reply = ai_service.ask_openai("Hôm nay làm gì?", history, [], api_key="test-key", model="test-model", max_output_tokens=500)
    assert reply == "Gợi ý hoàn thành việc."
    assert fake.captured["model"] == "test-model"
    assert fake.captured["store"] is False
    assert fake.captured["instructions"] == ai_service.INSTRUCTIONS
    assert fake.captured["client"]["api_key"] == "test-key"
    assert fake.captured["client"]["timeout"] == 20.0
    assert fake.captured["max_output_tokens"] == 500
    assert [item["role"] for item in fake.captured["input"]] == ["user", "assistant", "user"]
    assert "Chưa có công việc nào" in fake.captured["input"][-1]["content"]


def test_openai_adapter_rejects_empty_reply(monkeypatch):
    monkeypatch.setattr(ai_service, "OpenAI", FakeClientFactory("   "))
    monkeypatch.setattr(ai_service, "_clients", {})
    with pytest.raises(RuntimeError):
        ai_service.ask_openai("Xin chào", [], [], api_key="k", model="m")


def test_openai_client_is_reused_per_key(monkeypatch):
    created = []

    def factory(**kwargs):
        created.append(kwargs["api_key"])
        return object()

    monkeypatch.setattr(ai_service, "OpenAI", factory)
    monkeypatch.setattr(ai_service, "_clients", {})
    first = ai_service.get_client("key-a")
    assert ai_service.get_client("key-a") is first
    ai_service.get_client("key-b")
    assert created == ["key-a", "key-b"]
