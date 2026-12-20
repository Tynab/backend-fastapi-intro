from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}
# Chỉ áp dụng cho giao diện của dự án; /docs cần tải Swagger UI từ CDN.
APP_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


async def check_request_origin(request: Request, call_next):
    """Chặn yêu cầu ghi đến từ trang web khác (CSRF) dù trình duyệt có gửi kèm cookie."""
    if request.method in UNSAFE_METHODS:
        origin = request.headers.get("origin")
        if origin:
            parsed = urlsplit(origin)
            same_host = (parsed.scheme, parsed.netloc) == (request.url.scheme, request.url.netloc)
            # Sau reverse proxy, scheme/Host server nhìn thấy có thể khác địa chỉ người dùng mở;
            # TRUSTED_ORIGINS liệt kê địa chỉ công khai thật của trang.
            trusted = origin.rstrip("/").lower() in request.app.state.settings.trusted_origins
            if not (same_host or trusted):
                return JSONResponse(status_code=403, content={"detail": "Nguồn yêu cầu không hợp lệ"})
        elif request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse(status_code=403, content={"detail": "Nguồn yêu cầu không hợp lệ"})
    return await call_next(request)


async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    path = request.url.path
    if path == "/" or path.startswith("/static/"):
        response.headers.setdefault("Content-Security-Policy", APP_CSP)
    return response
