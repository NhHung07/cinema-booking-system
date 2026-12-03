"""Store successful keyed booking responses in the booking transaction."""

import sqlalchemy as sa
from alembic import op

revision = "0004_booking_idempotency"
down_revision = "0003_add_movie_poster_url"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "booking_idempotency",
        sa.Column("user_id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("key", sa.String(128), primary_key=True, nullable=False),
        sa.Column("fingerprint", sa.String(67), nullable=False),
        sa.Column("booking_id", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["booking_id"], ["bookings.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("(booking_id IS NULL) = (response_body IS NULL)",
                           name="ck_booking_idempotency_completed_pair"),
    )


def downgrade() -> None:
    op.drop_table("booking_idempotency")
