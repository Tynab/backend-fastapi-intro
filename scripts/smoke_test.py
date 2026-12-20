"""Kiểm tra nhanh một server đang chạy: health, đăng ký, đăng nhập, tạo việc, chatbot.

Cách dùng: python scripts/smoke_test.py http://127.0.0.1:8000
Chatbot cần AI_MODE=demo (hoặc có OPENAI_API_KEY) để bước cuối thành công.
"""

import json
import secrets
import sys
import urllib.request
from http.cookiejar import CookieJar


def main(base_url: str) -> None:
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(method: str, path: str, body: dict | None = None) -> dict | None:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(base_url + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        with opener.open(request, timeout=30) as response:
            raw = response.read()
            print(f"{method} {path} -> {response.status}")
            return json.loads(raw) if raw else None

    health = call("GET", "/api/health")
    assert health["status"] == "ok" and health["database"] == "ok", health
    email = f"smoke-{secrets.token_hex(4)}@example.com"
    password = secrets.token_urlsafe(16)
    call("POST", "/api/auth/register", {"name": "Smoke Test", "email": email, "password": password})
    me = call("POST", "/api/auth/login", {"email": email, "password": password})
    assert me["email"] == email, me
    task = call("POST", "/api/tasks", {"title": "Kiểm tra triển khai", "priority": "high"})
    tasks = call("GET", "/api/tasks")
    assert [item["id"] for item in tasks] == [task["id"]], tasks
    call("PATCH", f"/api/tasks/{task['id']}", {"status": "done"})
    reply = call("POST", "/api/chat", {"message": "Tôi còn việc gì?"})
    assert reply["reply"], reply
    call("POST", "/api/auth/logout")
    print("Smoke test OK")


if __name__ == "__main__":
    main(sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000")
