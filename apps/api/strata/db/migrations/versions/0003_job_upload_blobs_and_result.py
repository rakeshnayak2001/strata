"""job upload blobs and result

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30 16:27:26.249736
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("documents", "content_hash", existing_type=sa.VARCHAR(length=64), nullable=True)
    op.add_column("jobs", sa.Column("input_blob", sa.LargeBinary(), nullable=True))
    op.add_column(
        "jobs",
        sa.Column(
            "result", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"
        ),
    )


def downgrade() -> None:
    op.drop_column("jobs", "result")
    op.drop_column("jobs", "input_blob")
    op.alter_column(
        "documents", "content_hash", existing_type=sa.VARCHAR(length=64), nullable=False
    )
