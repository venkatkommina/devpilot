"""Create the Iteration 1 tables.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-11
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[Any]:
    return sa.Column("id", sa.Uuid, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _timestamp(name: str) -> sa.Column[Any]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _nullable_timestamp(name: str) -> sa.Column[Any]:
    return sa.Column(name, sa.DateTime(timezone=True))


def _foreign_key(
    table: str, column: str, target: str, *, ondelete: str | None = None
) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=f"fk_{table}_{column}", ondelete=ondelete
    )


def upgrade() -> None:
    op.create_table(
        "repositories",
        _id(),
        sa.Column("owner", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("default_branch", sa.Text, nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("html_url", sa.Text, nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.UniqueConstraint("owner", "name", name="uq_repositories_owner_name"),
    )

    op.create_table(
        "repository_snapshots",
        _id(),
        sa.Column("repository_id", sa.Uuid, nullable=False),
        sa.Column("commit_sha", sa.CHAR(40), nullable=False),
        sa.Column("ref", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("error", sa.Text),
        sa.Column("file_count", sa.Integer),
        sa.Column("total_bytes", sa.Integer),
        sa.Column("skipped_file_count", sa.Integer),
        _timestamp("created_at"),
        _nullable_timestamp("ingested_at"),
        _foreign_key("repository_snapshots", "repository_id", "repositories", ondelete="CASCADE"),
        sa.UniqueConstraint(
            "repository_id",
            "commit_sha",
            name="uq_repository_snapshots_repository_id_commit_sha",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'ingesting', 'ready', 'failed')",
            name=op.f("ck_repository_snapshots_status"),
        ),
    )
    op.create_index(
        "ix_repository_snapshots_latest",
        "repository_snapshots",
        ["repository_id", "status", sa.text("ingested_at DESC")],
    )

    op.create_table(
        "snapshot_files",
        _id(),
        sa.Column("snapshot_id", sa.Uuid, nullable=False),
        sa.Column("path", sa.Text, nullable=False),
        sa.Column("language", sa.Text),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("line_count", sa.Integer, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column(
            "search",
            postgresql.TSVECTOR,
            sa.Computed(
                "to_tsvector('simple', path || ' ' || left(content, 262144))", persisted=True
            ),
            nullable=False,
        ),
        _foreign_key("snapshot_files", "snapshot_id", "repository_snapshots", ondelete="CASCADE"),
        sa.UniqueConstraint("snapshot_id", "path", name="uq_snapshot_files_snapshot_id_path"),
    )
    op.create_index(
        "ix_snapshot_files_search", "snapshot_files", ["search"], postgresql_using="gin"
    )
    op.create_index(
        "ix_snapshot_files_content_trgm",
        "snapshot_files",
        ["content"],
        postgresql_using="gin",
        postgresql_ops={"content": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_snapshot_files_path_prefix",
        "snapshot_files",
        ["snapshot_id", "path"],
        postgresql_ops={"path": "text_pattern_ops"},
    )

    op.create_table(
        "conversations",
        _id(),
        sa.Column("repository_id", sa.Uuid, nullable=False),
        sa.Column("snapshot_id", sa.Uuid, nullable=False),
        sa.Column("title", sa.Text),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        _foreign_key("conversations", "repository_id", "repositories"),
        _foreign_key("conversations", "snapshot_id", "repository_snapshots"),
    )

    op.create_table(
        "messages",
        _id(),
        sa.Column("conversation_id", sa.Uuid, nullable=False),
        sa.Column("role", sa.Text, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("citations", postgresql.JSONB),
        sa.Column("run_id", sa.Uuid),
        _timestamp("created_at"),
        _foreign_key("messages", "conversation_id", "conversations", ondelete="CASCADE"),
        sa.CheckConstraint("role IN ('user', 'assistant')", name=op.f("ck_messages_role")),
    )
    op.create_index(
        "ix_messages_conversation_id_created_at", "messages", ["conversation_id", "created_at"]
    )

    op.create_table(
        "agent_runs",
        _id(),
        sa.Column("conversation_id", sa.Uuid, nullable=False),
        sa.Column("user_message_id", sa.Uuid, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="queued"),
        sa.Column("provider", sa.Text, nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("input_tokens", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("output_tokens", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("tool_call_count", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("idempotency_key", sa.Text),
        sa.Column("error_code", sa.Text),
        sa.Column("error_message", sa.Text),
        _timestamp("created_at"),
        _nullable_timestamp("started_at"),
        _nullable_timestamp("finished_at"),
        _foreign_key("agent_runs", "conversation_id", "conversations", ondelete="CASCADE"),
        _foreign_key("agent_runs", "user_message_id", "messages"),
        sa.UniqueConstraint(
            "conversation_id",
            "idempotency_key",
            name="uq_agent_runs_conversation_id_idempotency_key",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'timed_out')",
            name=op.f("ck_agent_runs_status"),
        ),
    )
    op.create_index(
        "uq_agent_runs_one_active_per_conversation",
        "agent_runs",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_foreign_key("fk_messages_run_id", "messages", "agent_runs", ["run_id"], ["id"])

    op.create_table(
        "run_events",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("run_id", sa.Uuid, nullable=False),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        _timestamp("created_at"),
        _foreign_key("run_events", "run_id", "agent_runs", ondelete="CASCADE"),
    )
    op.create_index("ix_run_events_run_id_id", "run_events", ["run_id", "id"])

    op.create_table(
        "tool_calls",
        _id(),
        sa.Column("run_id", sa.Uuid, nullable=False),
        sa.Column("tool_name", sa.Text, nullable=False),
        sa.Column("arguments", postgresql.JSONB, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="running"),
        sa.Column("result_preview", sa.Text),
        sa.Column("error_code", sa.Text),
        sa.Column("latency_ms", sa.Integer),
        _timestamp("started_at"),
        _nullable_timestamp("finished_at"),
        _foreign_key("tool_calls", "run_id", "agent_runs", ondelete="CASCADE"),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')", name=op.f("ck_tool_calls_status")
        ),
    )


def downgrade() -> None:
    op.drop_constraint("fk_messages_run_id", "messages", type_="foreignkey")
    for table in (
        "tool_calls",
        "run_events",
        "agent_runs",
        "messages",
        "conversations",
        "snapshot_files",
        "repository_snapshots",
        "repositories",
    ):
        op.drop_table(table)
