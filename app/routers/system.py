from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

router = APIRouter(tags=["system"])
STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


@router.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@router.get("/api/health")
def health(request: Request):
    """Dùng cho Docker/load balancer: trả 503 khi không kết nối được database."""
    ai_mode = request.app.state.settings.ai_mode
    try:
        with request.app.state.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(status_code=503, content={"status": "error", "database": "unavailable", "ai_mode": ai_mode})
    return {"status": "ok", "database": "ok", "ai_mode": ai_mode}
