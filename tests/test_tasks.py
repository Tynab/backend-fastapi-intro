from fastapi.testclient import TestClient


def user_id(client) -> int:
    return client.get("/api/auth/me").json()["id"]


def test_registration_login_and_task_permissions(app, account):
    owner = account(app, "Lan", "lan@example.com")
    worker = account(app, "Minh", "minh@example.com")
    outsider = account(app, "Hoa", "hoa@example.com")
    created = owner.post("/api/tasks", json={"title": "Báo cáo tuần", "assignee_id": user_id(worker), "priority": "high"})
    assert created.status_code == 201
    task_id = created.json()["id"]

    assert worker.get("/api/tasks").json()[0]["title"] == "Báo cáo tuần"
    assert outsider.get("/api/tasks").json() == []
    assert outsider.get(f"/api/tasks/{task_id}").status_code == 404
    assert outsider.patch(f"/api/tasks/{task_id}", json={"status": "done"}).status_code == 404
    assert outsider.delete(f"/api/tasks/{task_id}").status_code == 404
    assert worker.patch(f"/api/tasks/{task_id}", json={"title": "Sửa lén"}).status_code == 403
    assert worker.patch(f"/api/tasks/{task_id}", json={"status": "doing", "priority": "low"}).status_code == 403
    assert worker.patch(f"/api/tasks/{task_id}", json={"status": "doing"}).json()["status"] == "doing"
    assert worker.delete(f"/api/tasks/{task_id}").status_code == 403
    assert owner.delete(f"/api/tasks/{task_id}").status_code == 204
    assert worker.get(f"/api/tasks/{task_id}").status_code == 404


def test_task_endpoints_require_login(app):
    anonymous = TestClient(app)
    assert anonymous.get("/api/tasks").status_code == 401
    assert anonymous.post("/api/tasks", json={"title": "x"}).status_code == 401
    assert anonymous.get("/api/users").status_code == 401


def test_users_list_hides_email(app, account):
    lan = account(app, "Lan", "lan@example.com")
    account(app, "Minh", "minh@example.com")
    users = lan.get("/api/users").json()
    assert [user["name"] for user in users] == ["Lan", "Minh"]
    assert all(set(user) == {"id", "name"} for user in users)


def test_create_defaults_to_self_and_validates_input(app, account):
    lan = account(app, "Lan", "lan@example.com")
    created = lan.post("/api/tasks", json={"title": "  Viết tài liệu  "})
    assert created.status_code == 201
    body = created.json()
    assert body["title"] == "Viết tài liệu"
    assert body["assignee_id"] == body["created_by_id"] == user_id(lan)
    assert body["status"] == "todo"
    assert body["priority"] == "medium"
    assert body["due_date"] is None

    assert lan.post("/api/tasks", json={"title": "   "}).status_code == 422
    assert lan.post("/api/tasks", json={"title": "x" * 161}).status_code == 422
    assert lan.post("/api/tasks", json={"title": "x", "priority": "urgent"}).status_code == 422
    assert lan.post("/api/tasks", json={"title": "x", "due_date": "31/12/2026"}).status_code == 422
    assert lan.post("/api/tasks", json={"title": "x", "assignee_id": 9999}).status_code == 422


def test_creator_can_edit_every_field(app, account):
    lan = account(app, "Lan", "lan@example.com")
    minh = account(app, "Minh", "minh@example.com")
    task = lan.post("/api/tasks", json={"title": "Báo cáo", "due_date": "2026-12-31"}).json()
    updated = lan.patch(f"/api/tasks/{task['id']}", json={
        "title": "Báo cáo quý", "description": "Thêm số liệu", "priority": "high",
        "status": "done", "assignee_id": user_id(minh),
    })
    assert updated.status_code == 200
    body = updated.json()
    assert (body["title"], body["description"], body["priority"], body["status"]) == ("Báo cáo quý", "Thêm số liệu", "high", "done")
    assert body["assignee_id"] == user_id(minh)
    assert body["updated_at"] >= task["updated_at"]
    assert minh.get(f"/api/tasks/{task['id']}").status_code == 200

    cleared = lan.patch(f"/api/tasks/{task['id']}", json={"due_date": None})
    assert cleared.json()["due_date"] is None
    assert lan.patch(f"/api/tasks/{task['id']}", json={"title": None}).status_code == 422
    assert lan.patch(f"/api/tasks/{task['id']}", json={"status": None}).status_code == 422
    assert lan.patch(f"/api/tasks/{task['id']}", json={"assignee_id": 9999}).status_code == 422
    assert lan.patch(f"/api/tasks/{task['id']}", json={"title": "  "}).status_code == 422


def test_reassigned_task_leaves_old_assignee(app, account):
    lan = account(app, "Lan", "lan@example.com")
    minh = account(app, "Minh", "minh@example.com")
    hoa = account(app, "Hoa", "hoa@example.com")
    task = lan.post("/api/tasks", json={"title": "Chuyển việc", "assignee_id": user_id(minh)}).json()
    lan.patch(f"/api/tasks/{task['id']}", json={"assignee_id": user_id(hoa)})
    assert minh.get(f"/api/tasks/{task['id']}").status_code == 404
    assert hoa.get(f"/api/tasks/{task['id']}").status_code == 200


def test_list_is_newest_first_and_missing_task_is_404(app, account):
    lan = account(app, "Lan", "lan@example.com")
    for title in ("Một", "Hai", "Ba"):
        lan.post("/api/tasks", json={"title": title})
    assert [task["title"] for task in lan.get("/api/tasks").json()] == ["Ba", "Hai", "Một"]
    assert lan.get("/api/tasks/9999").status_code == 404
    assert lan.patch("/api/tasks/9999", json={"status": "done"}).status_code == 404
    assert lan.delete("/api/tasks/9999").status_code == 404
