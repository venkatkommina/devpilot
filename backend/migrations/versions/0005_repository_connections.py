"""Record who connected which repository, and backfill it from conversations.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repository_connections",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column(
            "last_connected_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "repository_id"),
    )
    # Nothing recorded who connected a repository, but whoever asked a question about one used it.
    # Every conversation has an owner since 0004 (the stand-in user's included), so this is one
    # statement over the conversations table and works the same on an empty database.
    op.execute(
        """
        INSERT INTO repository_connections (user_id, repository_id, last_connected_at)
        SELECT user_id, repository_id, max(created_at)
        FROM conversations
        GROUP BY user_id, repository_id
        """
    )


def downgrade() -> None:
    op.drop_table("repository_connections")
