"""conversations and query route

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30 17:55:51.366590
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("collection_id", sa.UUID(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("turns", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["collection_id"], ["collections.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_conversations_collection_id"), "conversations", ["collection_id"], unique=False
    )
    op.create_index(op.f("ix_conversations_user_id"), "conversations", ["user_id"], unique=False)
    op.add_column("queries", sa.Column("route", sa.String(length=16), nullable=True))
    op.add_column("queries", sa.Column("status", sa.String(length=16), nullable=True))
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth') THEN
            EXECUTE 'ALTER TABLE conversations ENABLE ROW LEVEL SECURITY';
            EXECUTE 'CREATE POLICY conversations_owner ON conversations FOR ALL '
                    'USING (user_id = auth.uid()) WITH CHECK (user_id = auth.uid())';
          END IF;
        END $$;
        """
    )
    op.create_foreign_key(
        "fk_queries_conversation_id",
        "queries",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_queries_conversation_id", "queries", type_="foreignkey")
    op.drop_column("queries", "status")
    op.drop_column("queries", "route")
    op.drop_index(op.f("ix_conversations_user_id"), table_name="conversations")
    op.drop_index(op.f("ix_conversations_collection_id"), table_name="conversations")
    op.drop_table("conversations")
