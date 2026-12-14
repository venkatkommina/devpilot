"""Give ownerless conversations to the owner and require one from now on.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# GitHub ids start at 1, so 0 is free for the user that stands in when there is no sign-in
LOCAL_GITHUB_ID = 0


def upgrade() -> None:
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT count(*) FROM conversations WHERE user_id IS NULL")):
        _give_to_owner(connection, context.config.attributes.get("owner_github_id"))
    op.alter_column("conversations", "user_id", nullable=False)


def _give_to_owner(connection: sa.Connection, github_id: int | None) -> None:
    if github_id is None:
        raise RuntimeError(
            "Some conversations have no owner. Set OWNER_GITHUB_ID to the GitHub user id that "
            "should get them (that user must have signed in once), or to 0 without sign-in."
        )
    if github_id == LOCAL_GITHUB_ID:
        connection.execute(
            sa.text(
                "INSERT INTO users (github_id, login) VALUES (0, 'local') "
                "ON CONFLICT (github_id) DO NOTHING"
            )
        )
    owner = connection.scalar(
        sa.text("SELECT id FROM users WHERE github_id = :github_id"), {"github_id": github_id}
    )
    if owner is None:
        raise RuntimeError(
            f"OWNER_GITHUB_ID={github_id} has never signed in, so it can't be given the "
            "conversations that have no owner. Sign in once, then upgrade again."
        )
    connection.execute(
        sa.text("UPDATE conversations SET user_id = :owner WHERE user_id IS NULL"),
        {"owner": owner},
    )


def downgrade() -> None:
    # who was given what stays: there's no record of which rows had no owner
    op.alter_column("conversations", "user_id", nullable=True)
