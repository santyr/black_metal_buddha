"""Add PayPal order, request and refund identifiers."""

from alembic import op
import sqlalchemy as sa

revision = "0009_paypal"
down_revision = "0008_printful_catalog"
branch_labels = None
depends_on = None

COLUMNS = {
    "orders": ("paypal_order_id", "paypal_capture_id", "paypal_create_key", "paypal_capture_key"),
    "refunds": ("paypal_refund_id",),
}


def upgrade():
    op.add_column("orders", sa.Column("paypal_flow", sa.String(16)))
    op.add_column("orders", sa.Column("paypal_started_at", sa.DateTime(timezone=True)))
    for table, columns in COLUMNS.items():
        for name in columns:
            op.add_column(table, sa.Column(name, sa.String(128)))
            op.create_index(f"uq_{table}_{name}", table, [name], unique=True)


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT COUNT(*) FROM orders WHERE paypal_create_key IS NOT NULL"
                           " OR paypal_order_id IS NOT NULL OR paypal_capture_id IS NOT NULL")):
        raise RuntimeError("Preserve PayPal payment attempts and history before downgrading")
    if bind.scalar(sa.text("SELECT COUNT(*) FROM refunds WHERE paypal_refund_id IS NOT NULL")):
        raise RuntimeError("Preserve PayPal refund history before downgrading")
    for table, columns in COLUMNS.items():
        for name in columns:
            op.drop_index(f"uq_{table}_{name}", table_name=table)
            op.drop_column(table, name)
    op.drop_column("orders", "paypal_started_at")
    op.drop_column("orders", "paypal_flow")
