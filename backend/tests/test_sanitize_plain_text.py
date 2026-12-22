"""Tests for plain-text sanitization and the entity-cleanup migration.

Bug: sanitize_html() plain mode (allowed_tags=None) returns bleach.clean()
output, which HTML-escapes &, ', <, > — entity seperti &amp; / &#39; tersimpan
ke DB untuk field teks polos dan tampil mentah di frontend React.

Run: backend/venv/bin/python -m pytest backend/tests/test_sanitize_plain_text.py -v
"""
import importlib.util
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
import sqlalchemy as sa

with patch('dotenv.load_dotenv'):
    from app import create_app, db

from app.utils.security import sanitize_html, NOTE_ALLOWED_TAGS

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / 'migrations' / 'versions' / 'q1e2f3a4b5c6_unescape_plain_text_entities.py'
)


def _load_migration():
    spec = importlib.util.spec_from_file_location('unescape_migration', MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPlainTextSanitize:
    def test_plain_text_keeps_real_chars_strips_tags(self):
        out = sanitize_html("Print & Scan, can't <script>alert(1)</script>")
        assert '&' in out
        assert "'" in out
        assert '<' not in out and '>' not in out
        assert 'script' not in out.lower() or '<' not in out
        # No HTML entities may remain in plain-text output
        assert not re.search(r'&(amp|lt|gt|quot|#39|#x27|apos);', out)

    def test_plain_text_entity_input_stays_literal(self):
        # User mengetik "&amp;" literal -> bleach parse -> "&" -> output "&amp;"
        # -> unescape sekali -> "&". Konsisten dengan perilaku baru.
        out = sanitize_html('Fish &amp; Chips')
        assert out == 'Fish & Chips'

    def test_allowed_tags_mode_unchanged(self):
        html_in = '<p><strong>Status changed</strong> from "A" to \'B\' & C</p>'
        out = sanitize_html(html_in, allowed_tags=NOTE_ALLOWED_TAGS)
        assert '<p>' in out and '<strong>' in out
        # Mode HTML tetap meng-escape entitas di text node
        assert '&amp;' in out
        assert '&amp; C' in out

    def test_plain_mode_strips_disallowed_tags(self):
        out = sanitize_html('<b>bold</b> and <script>x()</script> tail')
        assert '<b>' not in out and '<script>' not in out
        assert 'bold' in out and 'tail' in out


class TestMigrationUnescape:
    @pytest.fixture
    def engine(self):
        tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        tmp.close()
        engine = sa.create_engine(f'sqlite:///{tmp.name}')
        with engine.begin() as conn:
            conn.execute(sa.text(
                'CREATE TABLE tickets (id INTEGER PRIMARY KEY, title VARCHAR(255), '
                'description TEXT, submitter_name VARCHAR(255), '
                'resolution_summary TEXT)'))
            conn.execute(sa.text(
                'CREATE TABLE ticket_feedback (id INTEGER PRIMARY KEY, '
                'comment TEXT, reopen_reason TEXT)'))
        yield engine
        engine.dispose()
        try:
            os.remove(tmp.name)
        except OSError:
            pass

    def _rows(self, engine):
        with engine.connect() as conn:
            return conn.execute(sa.text(
                'SELECT id, title, description, submitter_name, resolution_summary '
                'FROM tickets ORDER BY id')).fetchall()

    def test_unescape_entities_and_idempotent(self, engine):
        migration = _load_migration()
        with engine.begin() as conn:
            conn.execute(sa.text(
                "INSERT INTO tickets (id, title, description, submitter_name, "
                "resolution_summary) VALUES "
                "(1, 'Pengajuan Ganti Printer (Print &amp; Scan) - HR', "
                "'Can&#39;t print &amp; scan', 'Budi &amp; Co', 'Done &lt;ok&gt;'),"
                "(2, 'Normal Ticket', 'No entities here', 'Plain Name', NULL)"))
            conn.execute(sa.text(
                "INSERT INTO ticket_feedback (id, comment, reopen_reason) VALUES "
                "(1, 'Great &amp; fast', 'Still &quot;broken&quot;')"))

        migration.upgrade_for_engine(engine)

        rows = self._rows(engine)
        assert rows[0][1] == 'Pengajuan Ganti Printer (Print & Scan) - HR'
        assert rows[0][2] == "Can't print & scan"
        assert rows[0][3] == 'Budi & Co'
        assert rows[0][4] == 'Done <ok>'
        # Baris tanpa entity tidak disentuh
        assert rows[1][1] == 'Normal Ticket'
        assert rows[1][2] == 'No entities here'

        with engine.connect() as conn:
            fb = conn.execute(sa.text(
                'SELECT comment, reopen_reason FROM ticket_feedback WHERE id=1'
            )).one()
        assert fb[0] == 'Great & fast'
        assert fb[1] == 'Still "broken"'

        # Idempotent: run kedua tidak mengubah apa pun
        migration.upgrade_for_engine(engine)
        assert self._rows(engine) == rows
        with engine.connect() as conn:
            fb2 = conn.execute(sa.text(
                'SELECT comment, reopen_reason FROM ticket_feedback WHERE id=1'
            )).one()
        assert tuple(fb2) == tuple(fb)

    def test_double_encoded_value_not_corrupted(self, engine):
        """'&amp;amp;' (teks literal '&amp;') tidak boleh ter-unescape dua kali."""
        migration = _load_migration()
        with engine.begin() as conn:
            conn.execute(sa.text(
                "INSERT INTO tickets (id, title, description) VALUES "
                "(1, 'A &amp;amp; B', 'x')"))
        migration.upgrade_for_engine(engine)
        migration.upgrade_for_engine(engine)
        rows = self._rows(engine)
        # Hasil unescape masih mengandung entity -> baris dilewati, stabil.
        assert rows[0][1] in ('A &amp; B', 'A &amp;amp; B')


class TestTicketStorage:
    """Field teks polos tiket tersimpan tanpa entity HTML."""

    @pytest.fixture
    def app_ctx(self, monkeypatch):
        tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        tmp.close()
        monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp.name}')
        monkeypatch.setenv('DISABLE_BREAK_AUTO_END', '1')
        monkeypatch.setenv('ENABLE_SLA_SCHEDULER', '0')
        app = create_app(
            'development',
            config_overrides={
                'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp.name}',
                'SQLALCHEMY_ECHO': False,
                'TESTING': True,
            },
        )
        with app.app_context():
            db.create_all()
            from app.models.master_data import Category, Department, Status
            from app.models.team import Team
            db.session.add_all([
                Team(id=2, code='IT', name='IT', is_active=True),
                Department(name='Finance', code='FIN'),
                Category(name='Other', team_id=None, is_active=True),
                Status(name='New', color='#3B82F6', order=1, is_default=True,
                       filter_group='new', requires_reason=False),
            ])
            db.session.commit()
            yield app
            db.session.remove()
            db.drop_all()
        try:
            os.remove(tmp.name)
        except OSError:
            pass

    def test_create_ticket_stores_plain_text(self, app_ctx):
        from app.services.ticket_service import TicketService
        ticket = TicketService.create_ticket({
            'title': "Pengajuan Ganti Printer (Print & Scan) - HR",
            'description': "Can't scan & print <script>alert(1)</script>",
            'submitterName': "Budi & 'Tim'",
            'submitterDepartment': 'Finance',
            'category': 'Other',
        })
        assert ticket.title == 'Pengajuan Ganti Printer (Print & Scan) - HR'
        assert ticket.description == "Can't scan & print alert(1)"
        assert ticket.submitter_name == "Budi & 'Tim'"
        for value in (ticket.title, ticket.description, ticket.submitter_name):
            assert not re.search(r'&(amp|lt|gt|quot|#39|#x27|apos);', value)
