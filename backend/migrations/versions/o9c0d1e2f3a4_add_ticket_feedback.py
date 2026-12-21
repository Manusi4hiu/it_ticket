"""add ticket_feedback table

Revision ID: o9c0d1e2f3a4
Revises: n8b9c0d1e2f3
Create Date: 2026-12-21

Feedback submitter per siklus resolve: token hash (sha256) sekali pakai dengan
masa berlaku 24 jam (batas auto-close), rating 1-5, komentar, dan alasan reopen.
Idempotent: create table hanya bila belum ada.
"""
from alembic import op
import sqlalchemy as sa

revision = 'o9c0d1e2f3a4'
down_revision = 'n8b9c0d1e2f3'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if 'ticket_feedback' in inspector.get_table_names():
        return

    op.create_table(
        'ticket_feedback',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('ticket_id', sa.Integer(), sa.ForeignKey('tickets.id'), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('token_expires_at', sa.DateTime(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='pending'),
        sa.Column('rating', sa.Integer(), nullable=True),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.Column('reopen_reason', sa.Text(), nullable=True),
        sa.Column('resolved_at_snapshot', sa.DateTime(), nullable=True),
        sa.Column('submitted_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_ticket_feedback_ticket_id', 'ticket_feedback', ['ticket_id'])
    op.create_index('ix_ticket_feedback_token_hash', 'ticket_feedback', ['token_hash'], unique=True)


def downgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if 'ticket_feedback' not in inspector.get_table_names():
        return
    existing_indexes = {i['name'] for i in inspector.get_indexes('ticket_feedback')}
    if 'ix_ticket_feedback_token_hash' in existing_indexes:
        op.drop_index('ix_ticket_feedback_token_hash', table_name='ticket_feedback')
    if 'ix_ticket_feedback_ticket_id' in existing_indexes:
        op.drop_index('ix_ticket_feedback_ticket_id', table_name='ticket_feedback')
    op.drop_table('ticket_feedback')
