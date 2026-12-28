"""Add index on ticket_notes.ticket_id

Detail tiket dan respons take/update selalu membaca notes per tiket;
tanpa index query itu seq-scan seluruh ticket_notes (terbukti di produksi
28 Des 2026: membuang 2.393 baris untuk satu tiket). Index ini membuat
pembacaan notes tetap murah seiring notes bertambah.

Idempotent: index hanya dibuat bila belum ada. Di PostgreSQL sekalian
memastikan grant ticket_user atas tabelnya (pelajaran migrasi sebagai
postgres yang meninggalkan app user tanpa grant).

Revision ID: r2f3a4b5c6d7
Revises: q1e2f3a4b5c6
Create Date: 2026-12-28

"""
from alembic import op
import sqlalchemy as sa

revision = 'r2f3a4b5c6d7'
down_revision = 'q1e2f3a4b5c6'
branch_labels = None
depends_on = None

INDEX_NAME = 'ix_ticket_notes_ticket_id'


def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if 'ticket_notes' not in inspector.get_table_names():
        return
    existing = {i['name'] for i in inspector.get_indexes('ticket_notes')}
    if INDEX_NAME not in existing:
        op.create_index(INDEX_NAME, 'ticket_notes', ['ticket_id'])
    if conn.dialect.name == 'postgresql':
        # Grant defensif: hanya bila role ticket_user ada (produksi).
        conn.execute(sa.text(
            "DO $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ticket_user') THEN "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE ticket_notes TO ticket_user; "
            "END IF; END $$"
        ))


def downgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if 'ticket_notes' not in inspector.get_table_names():
        return
    existing = {i['name'] for i in inspector.get_indexes('ticket_notes')}
    if INDEX_NAME in existing:
        op.drop_index(INDEX_NAME, table_name='ticket_notes')
