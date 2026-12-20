from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .ai_service import ask_demo, ask_openai
from .config import Settings, get_settings
from .database import make_session_factory
from .middleware import add_security_headers, check_request_origin
from .migrate import upgrade_database
from .routers import auth, chat, system, tasks
from .security import HashingSlots, PasswordHashBusy

STATIC_DIR = Path(__file__).parent / "static"


async def password_hash_busy(_: Request, __: PasswordHashBusy) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "Server đang bận xử lý đăng nhập, hãy thử lại sau ít giây"},
        headers={"Retry-After": "5"},
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    if app.state.settings.auto_migrate:
        upgrade_database(app.state.engine)
    yield
    app.state.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="TaskFlow AI", version="1.2.0", lifespan=lifespan)
    engine, session_factory = make_session_factory(settings.database_url)
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.settings = settings
    app.state.chat_provider = ask_demo if settings.ai_mode == "demo" else ask_openai
    app.state.hashing_slots = HashingSlots(settings.password_hash_concurrency)

    app.add_exception_handler(PasswordHashBusy, password_hash_busy)
    app.middleware("http")(check_request_origin)
    app.middleware("http")(add_security_headers)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(system.router)
    app.include_router(auth.router)
    app.include_router(tasks.router)
    app.include_router(chat.router)
    return app


_app: FastAPI | None = None


def __getattr__(name: str):
    # `uvicorn app.main:app` vẫn chạy như cũ, nhưng app chỉ được tạo (và cấu hình chỉ được đọc)
    # khi thật sự cần, chứ không phải ngay khi import module, nên test không bị .env của máy ảnh hưởng.
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
