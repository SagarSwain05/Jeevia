"""report text (PDF text layer / on-device OCR) for the ontology summariser

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import app.db  # noqa: F401  (custom column types)

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("files") as b:
        b.add_column(sa.Column("text", sa.Text(), nullable=True))
        b.add_column(sa.Column("text_source", sa.String(40), nullable=True))
        b.add_column(sa.Column("text_at", app.db.UTCDateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("files") as b:
        b.drop_column("text_at")
        b.drop_column("text_source")
        b.drop_column("text")
