"""Add PNR references, fare snapshots, seat holds, and idempotency records."""
from alembic import op
import sqlalchemy as sa

revision = "0002_pnr_holds_idempotency"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "bookings" in tables:
        cols = {c["name"] for c in inspector.get_columns("bookings")}
        if "booking_reference" not in cols:
            op.add_column("bookings", sa.Column("booking_reference", sa.String(length=8), nullable=True))
            op.execute("UPDATE bookings SET booking_reference = 'PNR' || id WHERE booking_reference IS NULL")
            with op.batch_alter_table("bookings") as batch_op:
                batch_op.alter_column("booking_reference", nullable=False)
                batch_op.create_index("ix_bookings_booking_reference", ["booking_reference"], unique=True)
        if "price_paid" not in cols:
            op.add_column("bookings", sa.Column("price_paid", sa.Numeric(precision=10, scale=2), nullable=True))
            op.execute("UPDATE bookings SET price_paid = 0 WHERE price_paid IS NULL")
            with op.batch_alter_table("bookings") as batch_op:
                batch_op.alter_column("price_paid", nullable=False)
        if "cancelled_at" not in cols:
            op.add_column("bookings", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))

    if "seat_holds" not in tables:
        op.create_table(
            "seat_holds",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("seat_id", sa.Integer(), sa.ForeignKey("seats.id", ondelete="CASCADE"), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("seat_id", name="uq_seat_holds_seat_id"),
        )
        op.create_index("ix_seat_holds_user_id", "seat_holds", ["user_id"])
        op.create_index("ix_seat_holds_seat_id", "seat_holds", ["seat_id"], unique=True)
        op.create_index("ix_seat_holds_expires_at", "seat_holds", ["expires_at"])

    if "idempotency_records" not in tables:
        op.create_table(
            "idempotency_records",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("idempotency_key", sa.String(length=128), nullable=False),
            sa.Column("request_hash", sa.String(length=64), nullable=False),
            sa.Column("booking_id", sa.Integer(), sa.ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("user_id", "idempotency_key", name="uq_idempotency_user_key"),
        )
        op.create_index("ix_idempotency_records_user_id", "idempotency_records", ["user_id"])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "idempotency_records" in tables:
        op.drop_table("idempotency_records")
    if "seat_holds" in tables:
        op.drop_table("seat_holds")
    if "bookings" in tables:
        cols = {c["name"] for c in inspector.get_columns("bookings")}
        with op.batch_alter_table("bookings") as batch_op:
            if "cancelled_at" in cols:
                batch_op.drop_column("cancelled_at")
            if "price_paid" in cols:
                batch_op.drop_column("price_paid")
            if "booking_reference" in cols:
                batch_op.drop_index("ix_bookings_booking_reference")
                batch_op.drop_column("booking_reference")
