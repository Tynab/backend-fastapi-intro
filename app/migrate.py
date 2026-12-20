"""Nâng cấp schema database bằng Alembic.

Database tạo bằng create_all() trước khi dự án có Alembic không có bảng alembic_version.
Khi gặp trường hợp đó, đánh dấu nó đang ở bản 0001 (schema gốc) rồi nâng cấp tiếp.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
BASELINE_REVISION = "0001"
# Số bất kỳ, cố định: mọi worker dùng cùng khóa này để chỉ một worker chạy migration tại một thời điểm.
MIGRATION_LOCK_ID = 7_302_415_116


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def upgrade_database(engine: Engine) -> None:
    config = alembic_config()
    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            # Nhiều worker/container khởi động cùng lúc: worker sau chờ worker trước xong,
            # rồi thấy schema đã ở bản mới nhất và không làm gì. Khóa tự nhả khi transaction kết thúc.
            connection.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": MIGRATION_LOCK_ID})
        config.attributes["connection"] = connection
        tables = set(inspect(connection).get_table_names())
        if "alembic_version" not in tables and "users" in tables:
            command.stamp(config, BASELINE_REVISION)
        command.upgrade(config, "head")
