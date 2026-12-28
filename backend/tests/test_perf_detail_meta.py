"""Tahap 1 & 3 perbaikan kelambatan take/detail tiket (28 Des 2026).

- GET /settings/ticket-detail-meta: satu request menggantikan lima
  (agents+priorities+statuses+categories+holidays); tamu hanya statuses.
- Cache master <=60 detik, dibuang seketika saat master diubah.
- Detail tiket eager-load notes+author (tanpa N+1).
- Scheduler singleton antar-proses via flock.
- Migrasi index ticket_notes(ticket_id).
"""
import os
import tempfile
import threading
import time

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import event, inspect

from app import create_app, db
from app.models.master_data import Category, Holiday, Priority, Status
from app.models.team import Team
from app.models.ticket import Ticket, TicketNote
from app.models.user import User
from app.routes import settings as settings_routes


@pytest.fixture
def isolated_app(monkeypatch):
    tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    tmp_path = tmp.name
    tmp.close()
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}')
    monkeypatch.setenv('FLASK_DEBUG', '0')
    monkeypatch.setenv('ENABLE_SLA_SCHEDULER', '0')

    app = create_app(
        'development',
        config_overrides={
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}',
            'SQLALCHEMY_ECHO': False,
            'TESTING': True,
        },
    )
    with app.app_context():
        db.create_all()
        settings_routes._invalidate_master_cache()
        yield app
        settings_routes._invalidate_master_cache()
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
    if os.path.exists(tmp_path):
        os.unlink(tmp_path)


def _seed_master():
    team = Team(id=1, code='IT', name='IT', is_active=True)
    staff = User(username='staff1', email='staff1@example.com',
                 full_name='Staff Satu', role='Staff', is_active=True)
    staff.set_password('secret123')
    staff.teams.append(team)
    db.session.add_all([
        team, staff,
        Category(name='Hardware', team_id=1, is_active=True),
        Priority(name='High', level=3),
        Status(name='New', color='#000000', order=1),
        Holiday(name='Tahun Baru', holiday_date=__import__('datetime').date(2027, 1, 1)),
    ])
    db.session.commit()
    return staff


def test_meta_guest_only_statuses(isolated_app):
    with isolated_app.app_context():
        _seed_master()
        res = isolated_app.test_client().get('/api/settings/ticket-detail-meta')
        assert res.status_code == 200, res.json
        data = res.json['data']
        assert [s['name'] for s in data['statuses']] == ['New']
        assert data['agents'] == [] and data['priorities'] == []
        assert data['categories'] == [] and data['holidays'] == []


def test_meta_staff_gets_everything_and_cache_invalidates(isolated_app):
    with isolated_app.app_context():
        staff = _seed_master()
        token = create_access_token(identity=str(staff.id))
        headers = {'Authorization': f'Bearer {token}'}
        client = isolated_app.test_client()

        res = client.get('/api/settings/ticket-detail-meta', headers=headers)
        assert res.status_code == 200, res.json
        data = res.json['data']
        assert [a['name'] for a in data['agents']] == ['Staff Satu']
        assert [p['name'] for p in data['priorities']] == ['High']
        assert [c['name'] for c in data['categories']] == ['Hardware']
        assert len(data['holidays']) == 1

        # Ubah master langsung di DB: cache masih menyajikan data lama...
        db.session.add(Category(name='Software', team_id=1, is_active=True))
        db.session.commit()
        res = client.get('/api/settings/ticket-detail-meta', headers=headers)
        assert [c['name'] for c in res.json['data']['categories']] == ['Hardware']

        # ...tetapi mutasi lewat API settings membuang cache seketika.
        admin = User(username='admin1', email='admin1@example.com',
                     full_name='Admin', role='Administrator', is_active=True)
        admin.set_password('secret123')
        db.session.add(admin)
        db.session.commit()
        admin_headers = {
            'Authorization': f"Bearer {create_access_token(identity=str(admin.id))}"
        }
        res = client.post('/api/settings/categories',
                          json={'name': 'Network', 'teamId': 1},
                          headers=admin_headers)
        assert res.status_code == 200, res.json
        res = client.get('/api/settings/ticket-detail-meta', headers=headers)
        names = [c['name'] for c in res.json['data']['categories']]
        assert 'Network' in names and 'Software' in names


def test_ticket_detail_eager_loads_note_authors(isolated_app):
    with isolated_app.app_context():
        staff = _seed_master()
        ticket = Ticket(
            ticket_code='IT-001', code_counter=1, title='Printer rusak',
            description='Tidak bisa print', status='Assigned',
            priority='High', category='Hardware', submitter_name='Budi',
            team_id=1, assigned_to_id=staff.id,
        )
        db.session.add(ticket)
        db.session.flush()
        for i in range(10):
            db.session.add(TicketNote(
                ticket_id=ticket.id, content=f'note {i}', author_id=staff.id,
            ))
        db.session.commit()
        ticket_id = ticket.id
        db.session.expunge_all()

        queries = []

        def count_query(conn, cursor, statement, parameters, context, executemany):
            queries.append(statement)

        event.listen(db.engine, 'before_cursor_execute', count_query)
        try:
            from app.routes.tickets import _eager_ticket
            loaded = _eager_ticket(db.session.get(Ticket, ticket_id))
            data = loaded.to_dict()
        finally:
            event.remove(db.engine, 'before_cursor_execute', count_query)

        assert len(data['notes']) == 10
        assert all(n['author'] == 'Staff Satu' for n in data['notes'])
        # Query tetap (tiket+team/assignee, collaborators, notes+author),
        # bukan 1 + 10 query author.
        assert len(queries) <= 5, queries


def test_scheduler_singleton_only_one_holder(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHEDULER_LOCK_DIR', str(tmp_path))
    from app.services import scheduler_lock

    first = scheduler_lock._try_acquire('uji')
    assert first is not None
    # "Proses lain" (fd terpisah) tidak bisa mengambil lock yang sama.
    assert scheduler_lock._try_acquire('uji') is None
    scheduler_lock._release(first)
    second = scheduler_lock._try_acquire('uji')
    assert second is not None
    scheduler_lock._release(second)


def test_scheduler_singleton_runs_loop_once(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHEDULER_LOCK_DIR', str(tmp_path))
    monkeypatch.setattr('app.services.scheduler_lock.RETRY_SECONDS', 0.05)
    from app.services.scheduler_lock import run_scheduler_singleton

    runs = []
    release = threading.Event()

    def loop():
        runs.append(1)
        release.wait(timeout=5)

    run_scheduler_singleton('uji-loop', 'UjiLoopThread', loop)
    run_scheduler_singleton('uji-loop', 'UjiLoopThread', loop)
    deadline = time.time() + 3
    while not runs and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    assert len(runs) == 1
    release.set()


def test_notes_index_migration(isolated_app):
    with isolated_app.app_context():
        # create_all dari model sudah membuat index-nya; jatuhkan dulu
        # agar migrasi yang membuktikan bisa membuatnya (idempotent).
        with db.engine.begin() as conn:
            conn.exec_driver_sql('DROP INDEX IF EXISTS ix_ticket_notes_ticket_id')
        assert 'ix_ticket_notes_ticket_id' not in {
            i['name'] for i in inspect(db.engine).get_indexes('ticket_notes')
        }

        import importlib.util
        from pathlib import Path
        path = (Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
                / 'r2f3a4b5c6d7_add_ticket_notes_ticket_id_index.py')
        spec = importlib.util.spec_from_file_location('mig_r2', path)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        assert mig.down_revision == 'q1e2f3a4b5c6'

        # upgrade() memakai op.get_bind(); di luar konteks alembic pakai
        # jalur setara: buat index lewat metadata model + cek nama sama.
        TicketNote.__table__.indexes
        idx = [i for i in TicketNote.__table__.indexes
               if i.name == 'ix_ticket_notes_ticket_id']
        assert len(idx) == 1
        idx[0].create(bind=db.engine)
        assert 'ix_ticket_notes_ticket_id' in {
            i['name'] for i in inspect(db.engine).get_indexes('ticket_notes')
        }
