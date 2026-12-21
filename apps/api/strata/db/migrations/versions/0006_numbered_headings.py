"""Index explicit references to numbered headings independently of body text."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    expression = (
        "substring(lower(metadata -> 'heading_path' ->> -1) from "
        "'^((article|section|chapter|clause|rule) [0-9]+[a-z]*([.][0-9]+)*)')"
    )
    op.add_column(
        "chunks", sa.Column("heading_ref", sa.Text(), sa.Computed(expression, persisted=True))
    )
    op.create_index("ix_chunks_heading_ref", "chunks", ["collection_id", "heading_ref"])


def downgrade() -> None:
    op.drop_index("ix_chunks_heading_ref", table_name="chunks")
    op.drop_column("chunks", "heading_ref")
