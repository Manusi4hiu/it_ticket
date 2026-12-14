"""add outputs master table and tickets.output column

Revision ID: n8b9c0d1e2f3
Revises: m7a8b9c0d1e2
Create Date: 2026-12-11

Master data Output meniru Category: name unik, description, is_active,
team_id scoping (NULL = global). tickets.output nullable menyimpan NAMA
output (seperti tickets.category) — tidak ada backfill, tiket lama NULL.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'n8b9c0d1e2f3'
down_revision = 'm7a8b9c0d1e2'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'outputs',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('name', sa.String(length=50), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column('team_id', sa.Integer(), sa.ForeignKey('teams.id'), nullable=True),
        sa.UniqueConstraint('name')
    )
    op.create_index('ix_outputs_team_id', 'outputs', ['team_id'])

    with op.batch_alter_table('tickets', schema=None) as batch_op:
        batch_op.add_column(sa.Column('output', sa.String(length=50), nullable=True))


def downgrade():
    with op.batch_alter_table('tickets', schema=None) as batch_op:
        batch_op.drop_column('output')
    op.drop_index('ix_outputs_team_id', table_name='outputs')
    op.drop_table('outputs')
