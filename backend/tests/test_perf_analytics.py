"""Performa Performance/Analytics: tren 2 query + performansi satu query.

Angka harus identik dengan implementasi lama:
- Tren harian bucket tanggal zona pelaporan (WIB): tiket dibuat 23:30 UTC
  = 06:30 WIB hari berikutnya masuk hari berikutnya.
- get_all_performance: assignee + collaborator, assists, grup status,
  jendela start/end, kategori Development dikecualikan, Management absen.

Run: backend/venv/bin/python -m pytest backend/tests/test_perf_analytics.py -v
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

with patch('dotenv.load_dotenv'):
    from app import create_app, db

from app.models.master_data import Category, Status
from app.models.team import Team
from app.models.ticket import Ticket
from app.models.user import User
from app.services.ticket_service import TicketService
from app.services.user_service import UserService


@pytest.fixture
def app_ctx(monkeypatch):
    tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    tmp_path = tmp.name
    tmp.close()
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}')
    monkeypatch.setenv('DISABLE_BREAK_AUTO_END', '1')
    monkeypatch.setenv('ENABLE_SLA_SCHEDULER', '0')
    app = create_app('development', config_overrides={
        'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}',
        'SQLALCHEMY_ECHO': False, 'TESTING': True,
    })
    with app.app_context():
        db.create_all()
        db.session.add_all([
            Team(id=2, code='IT', name='IT', is_active=True),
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


def _ticket(status='New', category='Other', created_at=None, resolved_at=None,
            assigned_to_id=None, priority='medium', sla_status=None, taken_at=None):
    _counter[0] += 1
    n = _counter[0]
    return Ticket(
        ticket_code=f'PRF-{n:03d}', code_counter=n, title=f'T{n}',
        description='d', status=status, priority=priority, category=category,
        submitter_name='R', team_id=2, created_at=created_at,
        resolved_at=resolved_at, assigned_to_id=assigned_to_id,
        sla_status=sla_status, taken_at=taken_at,
    )


def test_trend_buckets_by_report_tz(app_ctx):
    """Tiket 23:30 UTC masuk hari WIB berikutnya; tren 7 hari benar."""
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    # Kemarin 23:30 UTC = hari ini 06:30 WIB.
    yesterday_utc = (now_utc - timedelta(days=1)).replace(hour=23, minute=30, second=0)
    db.session.add_all([
        _ticket(created_at=yesterday_utc),
        _ticket(created_at=now_utc, status='Resolved', resolved_at=now_utc),
        _ticket(created_at=now_utc, category='Development'),
    ])
    db.session.commit()
    stats = TicketService.get_stats(days=7, team_id=2)
    trend = stats['trend']
    assert len(trend) == 7
    today_wib = (now_utc + timedelta(hours=7)).date().isoformat()
    today_row = [r for r in trend if r['date'] == today_wib]
    assert today_row and today_row[0]['created'] == 2, trend
    assert today_row[0]['resolved'] == 1, trend
    assert sum(r['created'] for r in trend) == 2


def test_all_performance_numbers(app_ctx):
    staff = User(username='s1', full_name='Staff Satu', password_hash='x',
                 role='Staff', is_active=True)
    helper = User(username='s2', full_name='Staff Dua', password_hash='x',
                  role='Staff', is_active=True)
    mgmt = User(username='m1', full_name='Boss', password_hash='x',
                role='Management', is_active=True)
    db.session.add_all([staff, helper, mgmt])
    db.session.commit()
    for u in (staff, helper):
        u.teams.append(Team.query.get(2))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    t1 = _ticket(status='Resolved', assigned_to_id=staff.id, priority='high',
                 created_at=now - timedelta(hours=10), taken_at=now - timedelta(hours=8),
                 resolved_at=now - timedelta(hours=2))
    t2 = _ticket(status='Assigned', assigned_to_id=staff.id, created_at=now,
                 sla_status='breached')
    t3 = _ticket(status='Resolved', assigned_to_id=helper.id, created_at=now,
                 resolved_at=now)
    t3.collaborators.append(staff)
    t4 = _ticket(status='Resolved', assigned_to_id=staff.id,
                 category='Development', created_at=now, resolved_at=now)
    db.session.add_all([t1, t2, t3, t4])
    db.session.commit()

    rows = {r['username']: r for r in UserService.get_all_performance(team_id=2)}
    assert 'm1' not in rows
    s1 = rows['s1']
    assert s1['totalAssigned'] == 3          # t1, t2, t3 (collab); t4 Development absen
    assert s1['totalAssists'] == 1           # t3
    assert s1['resolved'] == 2 and s1['inProgress'] == 1 and s1['pending'] == 0
    assert s1['slaCompliance'] == round(2 / 3 * 100, 1)
    assert s1['priorityBreakdown']['high'] == 1
    s2 = rows['s2']
    assert s2['totalAssigned'] == 1 and s2['resolved'] == 1

    # Jendela 3 hari lalu saja: tidak ada tiket dibuat kemarin -> semua nol.
    y = (now - timedelta(days=3)).date().isoformat()
    rows_w = {r['username']: r for r in UserService.get_all_performance(
        start=y, end=y, team_id=2)}
    assert rows_w['s1']['totalAssigned'] == 0


def test_stats_avg_resolution_query_count_bounded(app_ctx):
    """Rata-rata resolusi tidak boleh menembak query per tiket selesai.

    Dulu calculate_business_duration_minutes memuat BreakSetting + seluruh
    Holiday untuk tiap tiket (±820 tiket = ±1.640 query, ±2 detik).
    """
    from sqlalchemy import event
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.session.add_all([
        _ticket(status='Resolved', created_at=now - timedelta(days=2),
                taken_at=now - timedelta(days=2), resolved_at=now - timedelta(days=1))
        for _ in range(30)
    ])
    db.session.commit()

    queries = []
    engine = db.engine

    def count(conn, cursor, statement, params, context, executemany):
        queries.append(statement)

    event.listen(engine, 'before_cursor_execute', count)
    try:
        stats = TicketService.get_stats(days=28, team_id=2)
    finally:
        event.remove(engine, 'before_cursor_execute', count)
    assert stats['avgResolutionTime'] > 0
    assert len(queries) < 40, f'{len(queries)} query untuk get_stats'
