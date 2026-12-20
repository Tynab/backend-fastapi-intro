"""Index cho phiên hết hạn và bảng đếm đăng nhập sai.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Database tạo bằng bản trước khi có Alembic (PR #1) đã có sẵn index này qua create_all().
    existing = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("login_sessions")}
    if "ix_login_sessions_expires_at" not in existing:
        op.create_index("ix_login_sessions_expires_at", "login_sessions", ["expires_at"])
    op.create_table(
        "login_failures",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("ip", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_login_failures_email", "login_failures", ["email"])
    op.create_index("ix_login_failures_ip", "login_failures", ["ip"])
    op.create_index("ix_login_failures_created_at", "login_failures", ["created_at"])


def downgrade() -> None:
    op.drop_table("login_failures")
    op.drop_index("ix_login_sessions_expires_at", table_name="login_sessions")
