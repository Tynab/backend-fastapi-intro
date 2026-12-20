import os
from dataclasses import dataclass

from dotenv import dotenv_values, find_dotenv

AI_MODES = {"openai", "demo"}
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./task_manager.db"
    openai_api_key: str = ""
    openai_model: str = "gpt-5-mini"
    openai_max_output_tokens: int = 2000
    ai_mode: str = "openai"
    cookie_secure: bool = False
    ai_max_requests_per_hour: int = 30
    login_max_failures: int = 10
    registration_enabled: bool = True
    allowed_email_domains: tuple[str, ...] = ()
    password_hash_concurrency: int = 4
    register_max_per_hour: int = 20
    trusted_origins: tuple[str, ...] = ()
    auto_migrate: bool = True

    def __post_init__(self) -> None:
        if self.ai_mode not in AI_MODES:
            raise ValueError(f"AI_MODE phải là một trong {sorted(AI_MODES)}, nhận được {self.ai_mode!r}")
        for name in ("ai_max_requests_per_hour", "login_max_failures", "password_hash_concurrency", "register_max_per_hour"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name.upper()} phải lớn hơn 0")
        if self.openai_max_output_tokens < 16:
            raise ValueError("OPENAI_MAX_OUTPUT_TOKENS phải từ 16 trở lên")
        object.__setattr__(
            self, "allowed_email_domains",
            tuple(domain.strip().lower().lstrip("@") for domain in self.allowed_email_domains if domain.strip()),
        )

        origins = []
        for origin in self.trusted_origins:
            origin = origin.strip().rstrip("/").lower()
            if not origin:
                continue
            if not origin.startswith(("http://", "https://")) or origin.count("/") != 2:
                raise ValueError(f"TRUSTED_ORIGINS phải có dạng https://ten-mien[:cổng], nhận được {origin!r}")
            origins.append(origin)
        object.__setattr__(self, "trusted_origins", tuple(origins))

    def email_allowed(self, email: str) -> bool:
        if not self.allowed_email_domains:
            return True
        return email.rsplit("@", 1)[-1].lower() in self.allowed_email_domains


def _env_bool(env: dict[str, str], name: str, default: str = "false") -> bool:
    value = env.get(name, default).strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"{name} phải là true hoặc false, nhận được {value!r}")


def _env_int(env: dict[str, str], name: str, default: int) -> int:
    value = env.get(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise ValueError(f"{name} phải là số nguyên, nhận được {value!r}") from None


def get_settings() -> Settings:
    """Đọc cấu hình từ file .env ở thư mục đang chạy (nếu có) và biến môi trường; biến môi trường được ưu tiên."""
    env = {key: value or "" for key, value in dotenv_values(find_dotenv(usecwd=True)).items()}
    env.update(os.environ)
    return Settings(
        database_url=env.get("DATABASE_URL", "").strip() or "sqlite:///./task_manager.db",
        openai_api_key=env.get("OPENAI_API_KEY", "").strip(),
        openai_model=env.get("OPENAI_MODEL", "").strip() or "gpt-5-mini",
        openai_max_output_tokens=_env_int(env, "OPENAI_MAX_OUTPUT_TOKENS", 2000),
        ai_mode=env.get("AI_MODE", "openai").strip().lower() or "openai",
        cookie_secure=_env_bool(env, "COOKIE_SECURE"),
        ai_max_requests_per_hour=_env_int(env, "AI_MAX_REQUESTS_PER_HOUR", 30),
        login_max_failures=_env_int(env, "LOGIN_MAX_FAILURES", 10),
        registration_enabled=_env_bool(env, "REGISTRATION_ENABLED", "true"),
        allowed_email_domains=tuple(env.get("ALLOWED_EMAIL_DOMAINS", "").split(",")),
        password_hash_concurrency=_env_int(env, "PASSWORD_HASH_CONCURRENCY", 4),
        register_max_per_hour=_env_int(env, "REGISTER_MAX_PER_HOUR", 20),
        trusted_origins=tuple(env.get("TRUSTED_ORIGINS", "").split(",")),
        auto_migrate=_env_bool(env, "AUTO_MIGRATE", "true"),
    )
