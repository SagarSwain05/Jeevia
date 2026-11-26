"""facility scoping, staff approval, rate events

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-26

* users.approval_status / approved_by / approved_at — existing accounts stay approved.
* patients.registered_facility_id — backfilled from each patient's first encounter.
* files.facility_id — backfilled from the encounter, else from the uploader's facility.
* rate_events — shared attempt log for rate limits (kiosk look-ups).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import app.db  # noqa: F401  (custom column types)

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("approval_status", sa.String(length=10), server_default="approved", nullable=False))
    op.add_column("users", sa.Column("approved_by", sa.String(length=200), nullable=True))
    op.add_column("users", sa.Column("approved_at", app.db.UTCDateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_users_approval_status"), "users", ["approval_status"], unique=False)

    op.add_column("patients", sa.Column("registered_facility_id", sa.String(length=64), nullable=True))
    op.create_index(op.f("ix_patients_registered_facility_id"), "patients", ["registered_facility_id"], unique=False)
    op.create_foreign_key("fk_patients_registered_facility", "patients", "facilities", ["registered_facility_id"], ["id"])
    op.execute(
        """
        UPDATE patients p SET registered_facility_id = (
          SELECT e.facility_id FROM encounters e WHERE e.patient_id = p.id ORDER BY e.created_at LIMIT 1)
        WHERE p.registered_facility_id IS NULL
        """
    )

    op.add_column("files", sa.Column("facility_id", sa.String(length=64), nullable=True))
    op.create_index(op.f("ix_files_facility_id"), "files", ["facility_id"], unique=False)
    op.execute("UPDATE files f SET facility_id = e.facility_id FROM encounters e WHERE f.encounter_id = e.id AND f.facility_id IS NULL")
    op.execute("UPDATE files f SET facility_id = u.facility_id FROM users u WHERE f.uploaded_by = u.id AND f.facility_id IS NULL")

    op.create_table(
        "rate_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("created_at", app.db.UTCDateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_rate_events_key"), "rate_events", ["key"], unique=False)
    op.create_index(op.f("ix_rate_events_created_at"), "rate_events", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_rate_events_created_at"), table_name="rate_events")
    op.drop_index(op.f("ix_rate_events_key"), table_name="rate_events")
    op.drop_table("rate_events")
    op.drop_index(op.f("ix_files_facility_id"), table_name="files")
    op.drop_column("files", "facility_id")
    op.drop_constraint("fk_patients_registered_facility", "patients", type_="foreignkey")
    op.drop_index(op.f("ix_patients_registered_facility_id"), table_name="patients")
    op.drop_column("patients", "registered_facility_id")
    op.drop_index(op.f("ix_users_approval_status"), table_name="users")
    op.drop_column("users", "approved_at")
    op.drop_column("users", "approved_by")
    op.drop_column("users", "approval_status")
