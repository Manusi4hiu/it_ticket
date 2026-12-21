"""Add Closed status to master data

Status 'Closed' (grup filter 'done') untuk tiket yang ditutup (auto-close
feedback/selesai). Ratusan tiket produksi sudah berstatus Closed tetapi master
Status tidak punya barisnya — grup done stats/badge/filter is_resolved tidak
mengenalinya. Idempotent: hanya insert jika belum ada; order tepat setelah
Resolved. Tersembunyi dari dropdown Helpdesk (show_on_it_helpdesk=false) —
Closed adalah status terminal sistem, bukan pilihan manual.

Revision ID: p0d1e2f3a4b5
Revises: o9c0d1e2f3a4
Create Date: 2026-12-21

"""
from alembic import op
import sqlalchemy as sa

revision = 'p0d1e2f3a4b5'
down_revision = 'o9c0d1e2f3a4'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    exists = conn.execute(
        sa.text("SELECT id FROM statuses WHERE LOWER(TRIM(name)) = 'closed'")
    ).first()
    if exists:
        return
    # Order tepat setelah Resolved (fallback: paling akhir bila Resolved hilang).
    resolved_order = conn.execute(
        sa.text('SELECT "order" FROM statuses WHERE LOWER(TRIM(name)) = \'resolved\'')
    ).scalar()
    if resolved_order is None:
        resolved_order = conn.execute(
            sa.text('SELECT COALESCE(MAX("order"), 0) - 1 FROM statuses')
        ).scalar()
    conn.execute(
        sa.text(
            "INSERT INTO statuses (name, color, \"order\", filter_group, "
            "is_default, requires_reason, pauses_sla, show_on_devboard, "
            "show_on_it_helpdesk) "
            "VALUES ('Closed', '#6B7280', :ord, 'done', false, true, false, "
            "false, false)"
        ),
        {'ord': resolved_order + 1},
    )


def downgrade():
    # Hanya hapus baris persis seperti yang dibuat migrasi ini (mis. row Closed
    # buatan lain dengan flag berbeda dibiarkan).
    conn = op.get_bind()
    conn.execute(sa.text(
        "DELETE FROM statuses WHERE LOWER(TRIM(name)) = 'closed' "
        "AND filter_group = 'done' AND show_on_it_helpdesk = false"
    ))
