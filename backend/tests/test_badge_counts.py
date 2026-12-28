"""Badge segmented halaman Tickets + migrasi master status Closed.

Cakupan:
- badgeCounts menghitung tiket Closed lama (resolved_at jauh di luar jendela
  7 hari) di grup done dan all — snapshot semua waktu, bukan kohort KPI.
- Kategori Development dikecualikan seperti daftar Helpdesk.
- Scope team mengikuti teamId seperti daftar.
- badgeCounts.all = new+progress+done+pending = total daftar status=all.
- stats['resolved'] (KPI jendela) TIDAK berubah oleh hitungan badge.
- Migrasi Closed idempotent (upgrade dua kali tidak dobel), order setelah
  Resolved, dan filter is_resolved mencakup Closed setelah migrasi.

Run: backend/venv/bin/python -m pytest backend/tests/test_badge_counts.py -v
"""
import importlib.util
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

# Importing app.config normally loads a local .env; tests must not read it.
with patch('dotenv.load_dotenv'):
    from app import create_app, db

from app.models.master_data import Category, Status
from app.models.team import Team
from app.models.ticket import Ticket
from app.models.user import User
from app.services.ticket_service import TicketService

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / 'migrations' / 'versions' / 'p0d1e2f3a4b5_add_closed_status.py'
)


def _make_app(tmp_path):
    return create_app(
        'development',
        config_overrides={
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}',
            'SQLALCHEMY_ECHO': False,
            'TESTING': True,
        },
    )


@pytest.fixture
def app_ctx(monkeypatch):
    """Isolated SQLite app dengan master status lengkap (termasuk Closed)."""
    tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    tmp_path = tmp.name
    tmp.close()

    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}')
    monkeypatch.setenv('DISABLE_BREAK_AUTO_END', '1')
    monkeypatch.setenv('ENABLE_SLA_SCHEDULER', '0')

    app = _make_app(tmp_path)
    with app.app_context():
        assert db.engine.url.drivername == 'sqlite'
        db.create_all()
        db.session.add_all([
            Team(id=2, code='IT', name='IT', is_active=True),
            Team(id=3, code='COC', name='COC', is_active=True),
            Category(name='Other', team_id=None, is_active=True),
            Category(name='Development', team_id=None, is_active=True),
            Status(name='New', color='#3B82F6', order=1, is_default=True,
                   filter_group='new', requires_reason=False),
            Status(name='Assigned', color='#F59E0B', order=3,
                   filter_group='progress', requires_reason=False),
            Status(name='Pending', color='#A855F7', order=5,
                   filter_group='pending', requires_reason=False),
            Status(name='Resolved', color='#059669', order=6,
                   filter_group='done', requires_reason=True),
            Status(name='Closed', color='#6B7280', order=7,
                   filter_group='done', requires_reason=False,
                   show_on_it_helpdesk=False),
        ])
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()

    try:
        os.remove(tmp_path)
    except OSError:
        pass


_counter = [0]


def _ticket(status, team_id=2, category='Other', resolved_at=None, created_at=None):
    _counter[0] += 1
    n = _counter[0]
    return Ticket(
        ticket_code=f'TST-{n:03d}', code_counter=n,
        title=f'Ticket {n}', description='Details',
        status=status, priority='medium', category=category,
        submitter_name='Requester', team_id=team_id,
        resolved_at=resolved_at, created_at=created_at,
    )


def test_badge_counts_snapshot_all_time(app_ctx):
    """Closed lama (resolved_at > 7 hari) tetap di done/all; KPI resolved
    jendela TIDAK ikut menghitungnya; Development & team lain dikecualikan."""
    old = datetime.now(timezone.utc) - timedelta(days=30)
    created = datetime.now(timezone.utc) - timedelta(days=60)
    recent = datetime.now(timezone.utc) - timedelta(days=1)
    db.session.add_all([
        _ticket('Closed', resolved_at=old, created_at=created),
        _ticket('Resolved', resolved_at=old, created_at=created),
        _ticket('New'),
        _ticket('Assigned'),
        _ticket('New', category='Development'),   # dikecualikan
        _ticket('Closed', team_id=3),             # team lain, dikecualikan
    ])
    db.session.commit()

    today = datetime.now(timezone.utc).date()
    start = (today - timedelta(days=6)).isoformat()
    end = today.isoformat()
    stats = TicketService.get_stats(days=7, start=start, end=end, team_id=2)

    badge = stats['badgeCounts']
    assert badge == {'all': 4, 'new': 1, 'progress': 1, 'done': 2, 'pending': 0}
    assert badge['all'] == badge['new'] + badge['progress'] + badge['done'] + badge['pending']
    # KPI resolved jendela: tidak ada tiket resolved dalam 7 hari terakhir.
    assert stats['resolved'] == 0
    # Tanpa jendela: resolved = snapshot grup done master — sama seperti sebelumnya.
    stats_now = TicketService.get_stats(days=7, team_id=2)
    assert stats_now['resolved'] == 2
    assert stats_now['badgeCounts']['done'] == 2


def test_badge_counts_team_scoping(app_ctx):
    """Scope teamId membatasi; tanpa teamId menghitung semua team."""
    db.session.add_all([
        _ticket('New', team_id=2),
        _ticket('Closed', team_id=3),
    ])
    db.session.commit()

    it = TicketService.get_stats(team_id=2)['badgeCounts']
    assert it == {'all': 1, 'new': 1, 'progress': 0, 'done': 0, 'pending': 0}
    multi = TicketService.get_stats(team_ids={2, 3})['badgeCounts']
    assert multi == {'all': 2, 'new': 1, 'progress': 0, 'done': 1, 'pending': 0}


def test_badge_counts_done_includes_closed_without_master(app_ctx):
    """Tiket berstatus closed/completed selalu grup done walau status itu
    tidak ada di master Status (kondisi produksi sebelum migrasi)."""
    Status.query.filter(Status.name.ilike('closed')).delete()
    db.session.commit()
    db.session.add_all([
        _ticket('Closed'),
        _ticket('Completed'),
        _ticket('New'),
    ])
    db.session.commit()

    badge = TicketService.get_stats(team_id=2)['badgeCounts']
    assert badge == {'all': 3, 'new': 1, 'progress': 0, 'done': 2, 'pending': 0}


@pytest.fixture
def app_ctx_no_closed(monkeypatch):
    """App dengan master status TANPA Closed (kondisi produksi sebelum migrasi)."""
    tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    tmp_path = tmp.name
    tmp.close()

    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}')
    monkeypatch.setenv('DISABLE_BREAK_AUTO_END', '1')
    monkeypatch.setenv('ENABLE_SLA_SCHEDULER', '0')

    app = _make_app(tmp_path)
    with app.app_context():
        db.create_all()
        db.session.add_all([
            Team(id=2, code='IT', name='IT', is_active=True),
            Category(name='Other', team_id=None, is_active=True),
            Status(name='New', color='#3B82F6', order=1, is_default=True,
                   filter_group='new', requires_reason=False),
            Status(name='Assigned', color='#F59E0B', order=3,
                   filter_group='progress', requires_reason=False),
            Status(name='In Progress', color='#10B981', order=4,
                   filter_group='progress', requires_reason=False),
            Status(name='Pending', color='#A855F7', order=5,
                   filter_group='pending', requires_reason=False),
            Status(name='Resolved', color='#059669', order=6,
                   filter_group='done', requires_reason=True),
        ])
        admin = User(username='admin1', full_name='Admin', role='Administrator',
                     email='admin@example.com', is_active=True)
        admin.set_password('x')
        db.session.add(admin)
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()

    try:
        os.remove(tmp_path)
    except OSError:
        pass


def _run_closed_migration():
    """Eksekusi upgrade() migrasi Closed terhadap engine test saat ini."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    spec = importlib.util.spec_from_file_location('mig_closed', MIGRATION_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    conn = db.engine.connect()
    try:
        ctx = MigrationContext.configure(conn)
        with Operations.context(Operations(ctx)):
            mod.upgrade()
        conn.commit()
    finally:
        conn.close()


def test_closed_migration_idempotent_and_is_resolved(app_ctx_no_closed):
    """Upgrade dua kali -> satu baris Closed; is_resolved mencakup Closed."""
    assert Status.query.filter(Status.name.ilike('closed')).first() is None

    _run_closed_migration()
    _run_closed_migration()

    closed_rows = Status.query.filter(Status.name.ilike('closed')).all()
    assert len(closed_rows) == 1
    closed = closed_rows[0]
    assert closed.name == 'Closed'
    assert closed.filter_group == 'done'
    assert closed.show_on_it_helpdesk is False
    resolved_order = Status.query.filter(Status.name.ilike('resolved')).one().order
    assert closed.order == resolved_order + 1

    # is_resolved (grup done master) kini mencakup Closed.
    db.session.add_all([_ticket('Closed'), _ticket('Resolved'), _ticket('New')])
    db.session.commit()
    from flask_jwt_extended import create_access_token
    admin = User.query.filter_by(username='admin1').one()
    token = create_access_token(identity=str(admin.id))
    client = app_ctx_no_closed.test_client()
    res = client.get('/api/tickets?is_resolved=true',
                     headers={'Authorization': f'Bearer {token}'})
    assert res.status_code == 200, res.json
    statuses = {t['status'] for t in res.json['tickets']}
    assert statuses == {'Closed', 'Resolved'}


def test_closed_migration_skips_existing(app_ctx_no_closed):
    """Baris Closed yang sudah ada tidak ditimpa/didobel."""
    db.session.add(Status(name='Closed', color='#123456', order=99,
                          filter_group='done', show_on_it_helpdesk=True))
    db.session.commit()
    _run_closed_migration()
    rows = Status.query.filter(Status.name.ilike('closed')).all()
    assert len(rows) == 1
    assert rows[0].order == 99 and rows[0].show_on_it_helpdesk is True


def test_badge_counts_endpoint_matches_stats(app_ctx):
    """Endpoint ringan /badge-counts = badgeCounts dari get_stats penuh,
    dengan scoping team yang sama (non-admin team lain -> 403)."""
    from flask_jwt_extended import create_access_token
    from app.models.user import User as _User
    admin = _User(username='admin-badge', full_name='Admin', password_hash='x',
                  role='Administrator', is_active=True)
    staff = _User(username='staff-badge', full_name='Staff', password_hash='x',
                  role='Staff', is_active=True)
    db.session.add_all([admin, staff,
                        _ticket('New'), _ticket('Closed'), _ticket('New', team_id=3)])
    db.session.commit()
    # Staff hanya anggota team IT (2)
    staff.teams.append(Team.query.get(2))
    db.session.commit()

    client = app_ctx.test_client()
    admin_h = {'Authorization': f"Bearer {create_access_token(identity=str(admin.id))}"}
    staff_h = {'Authorization': f"Bearer {create_access_token(identity=str(staff.id))}"}

    res = client.get('/api/tickets/badge-counts?teamId=2', headers=admin_h)
    assert res.status_code == 200, res.json
    assert res.json['badgeCounts'] == TicketService.get_stats(team_id=2)['badgeCounts']
    assert res.json['badgeCounts'] == {'all': 2, 'new': 1, 'progress': 0, 'done': 1, 'pending': 0}

    res = client.get('/api/tickets/badge-counts?teamId=3', headers=staff_h)
    assert res.status_code == 403, res.json
    res = client.get('/api/tickets/badge-counts', headers=staff_h)
    assert res.status_code == 200 and res.json['badgeCounts']['all'] == 2, res.json
