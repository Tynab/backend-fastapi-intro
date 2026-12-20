"""Bảng đếm lượt hỏi chatbot và lượt đăng ký theo IP.

Lượt hỏi trước đây được đếm từ lịch sử chat, nên xóa lịch sử là được hỏi lại từ đầu.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_usage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_chat_usage_user_id", "chat_usage", ["user_id"])
    op.create_index("ix_chat_usage_created_at", "chat_usage", ["created_at"])
    op.create_table(
        "register_attempts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ip", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_register_attempts_ip", "register_attempts", ["ip"])
    op.create_index("ix_register_attempts_created_at", "register_attempts", ["created_at"])


def downgrade() -> None:
    op.drop_table("register_attempts")
    op.drop_table("chat_usage")
