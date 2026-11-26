"""departments, smart routing, referral IDs, AI summaries, atomic counters

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-26
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import app.db  # noqa: F401  (custom column types)

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = app.db.UTCDateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "departments",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("facility_id", sa.String(64), sa.ForeignKey("facilities.id"), nullable=False),
        sa.Column("code", sa.String(8), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("facility_id", "code", name="uq_department_code"),
    )
    op.create_index("ix_departments_facility_id", "departments", ["facility_id"])
    op.create_table(
        "assignments",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("encounter_id", sa.String(64), sa.ForeignKey("encounters.id"), nullable=False),
        sa.Column("department_id", sa.String(64)),
        sa.Column("doctor_id", sa.String(64)),
        sa.Column("nurse_id", sa.String(64)),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("by_name", sa.String(200), nullable=False),
        sa.Column("auto", sa.Boolean(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_assignments_encounter_id", "assignments", ["encounter_id"])
    op.create_table(
        "summaries",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("encounter_id", sa.String(64), sa.ForeignKey("encounters.id"), nullable=False),
        sa.Column("source_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("short", sa.String(300), nullable=False),
        sa.Column("bullets", app.db.JSONType, nullable=False),
        sa.Column("model", sa.String(80), nullable=False),
        sa.Column("batch_id", sa.String(64)),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_summaries_encounter_id", "summaries", ["encounter_id"])
    op.create_index("ix_summaries_created_at", "summaries", ["created_at"])
    op.create_table("counters", sa.Column("scope", sa.String(100), primary_key=True), sa.Column("value", sa.Integer(), nullable=False))

    op.add_column("users", sa.Column("department_id", sa.String(64), sa.ForeignKey("departments.id"), nullable=True))
    op.create_index("ix_users_department_id", "users", ["department_id"])
    op.add_column("users", sa.Column("shift_start", sa.String(5)))
    op.add_column("users", sa.Column("shift_end", sa.String(5)))
    op.add_column("users", sa.Column("last_assigned_at", TS))

    for c in ("district", "state"):
        op.add_column("patients", sa.Column(c, sa.String(100)))
    op.add_column("patients", sa.Column("pincode", sa.String(10)))

    op.add_column("encounters", sa.Column("department_id", sa.String(64), sa.ForeignKey("departments.id"), nullable=True))
    op.add_column("encounters", sa.Column("assigned_doctor_id", sa.String(64), sa.ForeignKey("users.id"), nullable=True))
    op.add_column("encounters", sa.Column("assigned_nurse_id", sa.String(64), sa.ForeignKey("users.id"), nullable=True))
    op.add_column("encounters", sa.Column("assigned_at", TS))
    op.add_column("encounters", sa.Column("source_version", sa.Integer(), server_default="1", nullable=False))
    op.add_column("encounters", sa.Column("referral_in_id", sa.String(64)))
    op.add_column("encounters", sa.Column("treatment", app.db.JSONType))
    for c in ("department_id", "assigned_doctor_id", "assigned_nurse_id", "referral_in_id"):
        op.create_index(f"ix_encounters_{c}", "encounters", [c])

    op.add_column("referrals", sa.Column("code", sa.String(16)))
    op.create_index("ix_referrals_code", "referrals", ["code"], unique=True)
    op.add_column("referrals", sa.Column("from_facility_id", sa.String(64)))
    op.create_index("ix_referrals_from_facility_id", "referrals", ["from_facility_id"])
    op.add_column("referrals", sa.Column("to_facility_id", sa.String(64), sa.ForeignKey("facilities.id"), nullable=True))
    op.create_index("ix_referrals_to_facility_id", "referrals", ["to_facility_id"])
    op.add_column("referrals", sa.Column("to_department_code", sa.String(8)))
    op.add_column("referrals", sa.Column("accepted_encounter_id", sa.String(64)))
    op.add_column("referrals", sa.Column("accepted_by", sa.String(200)))
    op.add_column("referrals", sa.Column("accepted_at", TS))
    op.execute("UPDATE referrals r SET from_facility_id = e.facility_id FROM encounters e WHERE r.encounter_id = e.id")

    # Every existing facility gets its default departments (same rules as app.departments.default_codes).
    from app.departments import SPECIALIST_TO_DEPT, STANDARD, WITH_EMERGENCY

    bind = op.get_bind()
    rows = []
    for fid, ftype, specialists in bind.execute(sa.text("SELECT id, type, specialists FROM facilities")):
        codes = (["EMER"] if ftype in WITH_EMERGENCY else []) + ["GEN"]
        for s in specialists or []:
            c = SPECIALIST_TO_DEPT.get((s or {}).get("key", ""))
            if c and c not in codes and c != "MED":
                codes.append(c)
        for c in codes:
            rows.append({"id": f"dep_{uuid.uuid4().hex[:12]}", "facility_id": fid, "code": c, "name": STANDARD[c][0], "kind": STANDARD[c][1]})
    for r in rows:
        bind.execute(
            sa.text("INSERT INTO departments (id, facility_id, code, name, kind, active, created_at) VALUES (:id, :facility_id, :code, :name, :kind, true, now())"),
            {k: r[k] for k in ("id", "facility_id", "code", "name", "kind")},
        )
    # Doctors and nurses start in their facility's General OPD; supervisors move them to a specialty.
    op.execute(
        """UPDATE users u SET department_id = d.id FROM departments d
           WHERE d.facility_id = u.facility_id AND d.code = 'GEN' AND u.role IN ('doctor', 'nurse') AND u.department_id IS NULL"""
    )


def downgrade() -> None:
    for c in ("accepted_at", "accepted_by", "accepted_encounter_id", "to_department_code"):
        op.drop_column("referrals", c)
    op.drop_index("ix_referrals_to_facility_id", table_name="referrals")
    op.drop_column("referrals", "to_facility_id")
    op.drop_index("ix_referrals_from_facility_id", table_name="referrals")
    op.drop_column("referrals", "from_facility_id")
    op.drop_index("ix_referrals_code", table_name="referrals")
    op.drop_column("referrals", "code")
    for c in ("department_id", "assigned_doctor_id", "assigned_nurse_id", "referral_in_id"):
        op.drop_index(f"ix_encounters_{c}", table_name="encounters")
    for c in ("treatment", "referral_in_id", "source_version", "assigned_at", "assigned_nurse_id", "assigned_doctor_id", "department_id"):
        op.drop_column("encounters", c)
    for c in ("pincode", "state", "district"):
        op.drop_column("patients", c)
    op.drop_index("ix_users_department_id", table_name="users")
    for c in ("last_assigned_at", "shift_end", "shift_start", "department_id"):
        op.drop_column("users", c)
    op.drop_table("counters")
    op.drop_index("ix_summaries_created_at", table_name="summaries")
    op.drop_index("ix_summaries_encounter_id", table_name="summaries")
    op.drop_table("summaries")
    op.drop_index("ix_assignments_encounter_id", table_name="assignments")
    op.drop_table("assignments")
    op.drop_index("ix_departments_facility_id", table_name="departments")
    op.drop_table("departments")
