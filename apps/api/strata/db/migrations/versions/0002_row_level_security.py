"""Row-level security for Supabase

Supabase exposes Postgres to browsers through PostgREST with the anon key, so
every user-owned table gets RLS: a row is visible only to its owner
(`auth.uid()`), and public collections (the demo) are readable by anyone.

The API itself connects with the service role, which bypasses RLS, and scopes
every query by user_id in application code. RLS is the second line of defence.

Plain Postgres (docker-compose, CI) has no `auth` schema, so this migration is
a no-op there.

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNED_TABLES = ["collections", "documents", "chunks", "jobs", "queries", "traces", "api_keys"]
# Tables reached through their collection rather than an owner column.
COLLECTION_TABLES = ["semantic_cache"]
# Internal tables that browsers never need.
SERVICE_ONLY_TABLES = ["eval_runs", "eval_cases"]


def _if_supabase(sql: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth') THEN
            {sql}
          END IF;
        END $$;
        """
    )


def upgrade() -> None:
    statements: list[str] = []
    for table in OWNED_TABLES + COLLECTION_TABLES + SERVICE_ONLY_TABLES:
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
    for table in OWNED_TABLES:
        statements.append(
            f"CREATE POLICY {table}_owner ON {table} FOR ALL "
            "USING (user_id = auth.uid()) WITH CHECK (user_id = auth.uid());"
        )
    statements.append(
        "CREATE POLICY collections_public_read ON collections FOR SELECT USING (is_public);"
    )
    for table in ("documents", "chunks"):
        statements.append(
            f"CREATE POLICY {table}_public_read ON {table} FOR SELECT USING ("
            "EXISTS (SELECT 1 FROM collections c "
            f"WHERE c.id = {table}.collection_id AND c.is_public));"
        )
    statements.append(
        "CREATE POLICY semantic_cache_owner ON semantic_cache FOR ALL USING ("
        "EXISTS (SELECT 1 FROM collections c "
        "WHERE c.id = semantic_cache.collection_id AND c.user_id = auth.uid()));"
    )
    # No policies on SERVICE_ONLY_TABLES: RLS on + no policy = deny for anon/auth roles.
    _if_supabase(
        "\n            ".join(f"EXECUTE '{s.replace(chr(39), chr(39) * 2)}';" for s in statements)
    )


def downgrade() -> None:
    statements: list[str] = []
    for table in OWNED_TABLES:
        statements.append(f"DROP POLICY IF EXISTS {table}_owner ON {table};")
    statements += [
        "DROP POLICY IF EXISTS collections_public_read ON collections;",
        "DROP POLICY IF EXISTS documents_public_read ON documents;",
        "DROP POLICY IF EXISTS chunks_public_read ON chunks;",
        "DROP POLICY IF EXISTS semantic_cache_owner ON semantic_cache;",
    ]
    for table in OWNED_TABLES + COLLECTION_TABLES + SERVICE_ONLY_TABLES:
        statements.append(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    _if_supabase(
        "\n            ".join(f"EXECUTE '{s.replace(chr(39), chr(39) * 2)}';" for s in statements)
    )
