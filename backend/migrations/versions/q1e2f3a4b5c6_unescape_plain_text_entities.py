"""Unescape HTML entities in plain-text ticket/feedback columns

sanitize_html() plain mode used to store bleach.clean() output verbatim, so
&, ' and friends were persisted as &amp; / &#39; and rendered literally by the
React frontend ("Print &amp; Scan", "Can&#39;t ..."). Plain-text columns are
now stored unescaped; this migration repairs existing rows.

Only rows containing a recognized entity are touched, and a row is skipped
when unescaping once would still leave an entity behind (double-encoded
input like '&amp;amp;') — keeping the migration idempotent: running it twice
changes nothing.

System-note HTML in ticket_notes.content is intentionally NOT touched: those
rows legitimately contain escaped entities inside HTML markup.

Downgrade is a no-op: the original entity-encoded bytes cannot be
reconstructed reliably, and the unescaped values are the correct plain text.

Revision ID: q1e2f3a4b5c6
Revises: p0d1e2f3a4b5
Create Date: 2026-12-22

"""
import html
import re

import sqlalchemy as sa
from alembic import op

revision = 'q1e2f3a4b5c6'
down_revision = 'p0d1e2f3a4b5'
branch_labels = None
depends_on = None

_ENTITY_RE = re.compile(r'&(amp|lt|gt|quot|#39|#x27|apos);', re.IGNORECASE)

# table -> plain-text columns written through sanitize_html() plain mode
PLAIN_TEXT_COLUMNS = {
    'tickets': [
        'title', 'description', 'submitter_name', 'submitter_email',
        'submitter_phone', 'submitter_department', 'resolution_summary',
    ],
    'ticket_feedback': ['comment', 'reopen_reason'],
}


def _unescape_table(bind, table, columns):
    for column in columns:
        rows = bind.execute(sa.text(
            f'SELECT id, "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL'
        )).fetchall()
        for row_id, value in rows:
            if not isinstance(value, str) or not _ENTITY_RE.search(value):
                continue
            unescaped = html.unescape(value)
            if unescaped == value or _ENTITY_RE.search(unescaped):
                continue
            bind.execute(sa.text(
                f'UPDATE "{table}" SET "{column}" = :value WHERE id = :id'
            ), {'value': unescaped, 'id': row_id})


def _run(bind):
    for table, columns in PLAIN_TEXT_COLUMNS.items():
        _unescape_table(bind, table, columns)


def upgrade_for_engine(engine):
    """Run the data fix against any SQLAlchemy engine (used by tests)."""
    with engine.begin() as conn:
        _run(conn)


def upgrade():
    _run(op.get_bind())


def downgrade():
    # Data asli memang teks polos; entity hasil escape tidak dapat
    # direkonstruksi secara andal — no-op yang aman.
    pass
