import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

AI_MODES = {"openai", "demo"}
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./task_manager.db"
    openai_api_key: str = ""
    openai_model: str = "gpt-5-mini"
    ai_mode: str = "openai"
    cookie_secure: bool = False
    ai_max_requests_per_hour: int = 30
    login_max_failures: int = 10

    def __post_init__(self) -> None:
        if self.ai_mode not in AI_MODES:
            raise ValueError(f"AI_MODE phải là một trong {sorted(AI_MODES)}, nhận được {self.ai_mode!r}")
        if self.ai_max_requests_per_hour < 1:
            raise ValueError("AI_MAX_REQUESTS_PER_HOUR phải lớn hơn 0")
        if self.login_max_failures < 1:
            raise ValueError("LOGIN_MAX_FAILURES phải lớn hơn 0")


def _env_bool(name: str, default: str = "false") -> bool:
    value = os.getenv(name, default).strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"{name} phải là true hoặc false, nhận được {value!r}")


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise ValueError(f"{name} phải là số nguyên, nhận được {value!r}") from None


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL", "").strip() or "sqlite:///./task_manager.db",
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_model=os.getenv("OPENAI_MODEL", "").strip() or "gpt-5-mini",
        ai_mode=os.getenv("AI_MODE", "openai").strip().lower() or "openai",
        cookie_secure=_env_bool("COOKIE_SECURE"),
        ai_max_requests_per_hour=_env_int("AI_MAX_REQUESTS_PER_HOUR", 30),
        login_max_failures=_env_int("LOGIN_MAX_FAILURES", 10),
    )
