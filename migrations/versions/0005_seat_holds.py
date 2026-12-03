"""Add temporary seat holds and their seat allocations."""

import sqlalchemy as sa
from alembic import op

revision = "0005_seat_holds"
down_revision = "0004_booking_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "seat_holds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("showtime_id", sa.Integer(), sa.ForeignKey("showtimes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("booking_id", sa.Integer(), sa.ForeignKey("bookings.id", ondelete="RESTRICT"), unique=True),
        sa.CheckConstraint("status IN ('ACTIVE', 'RELEASED', 'CONFIRMED')", name="ck_seat_holds_status"),
        sa.CheckConstraint("(status = 'CONFIRMED') = (booking_id IS NOT NULL)",
                           name="ck_seat_holds_confirmed_booking"),
    )
    op.create_index("ix_seat_holds_showtime_status_expiry", "seat_holds",
                    ["showtime_id", "status", "expires_at"])
    op.create_index("ix_seat_holds_owner_showtime", "seat_holds", ["user_id", "showtime_id"])
    op.create_table(
        "seat_hold_items",
        sa.Column("hold_id", sa.Uuid(), sa.ForeignKey("seat_holds.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("seat_id", sa.Integer(), sa.ForeignKey("seats.id", ondelete="RESTRICT"), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("seat_hold_items")
    op.drop_table("seat_holds")
