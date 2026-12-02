"""Shared private helpers for domain command modules."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from psycopg import Connection


def _ensure_service_id(
    conn: Connection,
    *,
    service_key: str,
    environment: str = "local",
) -> UUID:
    key = service_key.strip()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.service (key, display_name, environment)
            VALUES (%s, %s, %s)
            ON CONFLICT (key, environment) DO UPDATE
                SET display_name = EXCLUDED.display_name,
                    updated_at = now()
            RETURNING id
            """,
            (key, key, environment),
        )
        row = cur.fetchone()
        assert row is not None
        return UUID(str(row[0]))
