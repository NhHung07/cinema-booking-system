"""Add booking seat/amount snapshots and widen movies.poster_url to 2048 chars."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_booking_snapshots"
down_revision: str | None = "0005_seat_holds"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("movies") as batch_op:
        batch_op.alter_column(
            "poster_url",
            existing_type=sa.String(length=1024),
            type_=sa.String(length=2048),
            existing_nullable=True,
        )
    op.add_column("bookings", sa.Column("seat_labels_snapshot", sa.JSON(none_as_null=True), nullable=True))
    op.add_column("bookings", sa.Column("seats_count_snapshot", sa.Integer(), nullable=True))
    op.add_column("bookings", sa.Column("total_amount_snapshot", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("bookings", "total_amount_snapshot")
    op.drop_column("bookings", "seats_count_snapshot")
    op.drop_column("bookings", "seat_labels_snapshot")
    with op.batch_alter_table("movies") as batch_op:
        batch_op.alter_column(
            "poster_url",
            existing_type=sa.String(length=2048),
            type_=sa.String(length=1024),
            existing_nullable=True,
        )
