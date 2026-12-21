"""Tests for safe user deletion.

User dengan riwayat kerja (tiket, catatan, log) ditolak 409 — user tanpa
riwayat dihapus beserta relasi ringannya (user_teams, push_subscriptions,
notifications, ticket_collaborators). Error tak terduga membalas JSON,
bukan HTML Flask.
"""
import os
import tempfile

import pytest
from flask_jwt_extended import create_access_token

from app import create_app, db
from app.models.user import User
from app.models.team import Team, user_teams
from app.models.ticket import Ticket, TicketNote, ticket_collaborators
from app.models.notification import Notification
from app.models.push_subscription import PushSubscription
from app.models.system_log import SystemLog
from app.models.master_data import BreakLog
from app.services.user_service import UserService


@pytest.fixture
def isolated_app(monkeypatch):
    """Create an isolated SQLite temp DB app for delete-user tests."""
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
        assert db.engine.url.drivername == 'sqlite'
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()
        db.engine.dispose()

    if os.path.exists(tmp_path):
        os.unlink(tmp_path)


def _create_user(username, role='Staff'):
    user = User(
        username=username,
        email=f'{username}@example.com',
        full_name=f'User {username}',
        role=role,
        is_active=True,
    )
    user.set_password('secret123')
    db.session.add(user)
    db.session.flush()
    return user


def _auth_headers(app, username, role):
    """Create a user of the given role and return (auth headers, user id)."""
    with app.app_context():
        user = _create_user(username, role)
        db.session.commit()
        token = create_access_token(identity=str(user.id))
        return {'Authorization': f'Bearer {token}'}, user.id


def _create_ticket(code, assigned_to_id=None):
    return Ticket(
        ticket_code=code, code_counter=int(code.split('-')[-1]),
        title=f'Ticket {code}', description='Details',
        status='Assigned', priority='medium', category='Other',
        submitter_name='Requester', assigned_to_id=assigned_to_id,
    )


def test_delete_user_with_work_history_returns_409(isolated_app):
    headers, _ = _auth_headers(isolated_app, 'admin_del', 'Administrator')

    with isolated_app.app_context():
        target = _create_user('staff_history')
        ticket = _create_ticket('TDEL-1', assigned_to_id=target.id)
        db.session.add(ticket)
        db.session.flush()
        db.session.add(TicketNote(ticket_id=ticket.id, content='catatan', author_id=target.id))
        db.session.add(SystemLog(action='User Login', user_id=target.id))
        db.session.add(BreakLog(
            user_id=target.id,
            started_at=ticket.created_at, ended_at=ticket.created_at,
            duration_seconds=60, log_date=ticket.created_at.date(),
        ))
        db.session.commit()
        target_id = target.id

    resp = isolated_app.test_client().delete(f'/api/users/{target_id}', headers=headers)

    assert resp.status_code == 409
    assert resp.is_json
    body = resp.get_json()
    assert body['success'] is False
    for fragment in ('1 tiket', '1 catatan tiket', '1 log sistem', '1 log break', 'Nonaktifkan'):
        assert fragment in body['error'], fragment

    # User dan seluruh riwayatnya tetap utuh.
    with isolated_app.app_context():
        assert User.query.get(target_id) is not None
        assert Ticket.query.count() == 1
        assert TicketNote.query.count() == 1
        assert SystemLog.query.filter_by(user_id=target_id).count() == 1
        assert BreakLog.query.count() == 1


def test_delete_user_without_history_cleans_light_relations(isolated_app):
    headers, _ = _auth_headers(isolated_app, 'admin_del', 'Administrator')

    with isolated_app.app_context():
        team = Team(name='IT Support', code='IT')
        db.session.add(team)
        target = _create_user('newbie')
        target.teams.append(team)
        ticket = _create_ticket('TDEL-2')
        ticket.collaborators.append(target)
        db.session.add(ticket)
        db.session.flush()
        db.session.add(Notification(
            user_id=target.id, type='assigned', title='t', message='m',
        ))
        db.session.add(PushSubscription(
            user_id=target.id, endpoint='https://push.example/x',
            p256dh='p256dh', auth='auth',
        ))
        db.session.commit()
        target_id, ticket_id = target.id, ticket.id

    resp = isolated_app.test_client().delete(f'/api/users/{target_id}', headers=headers)

    assert resp.status_code == 200
    assert resp.get_json()['success'] is True

    with isolated_app.app_context():
        assert User.query.get(target_id) is None
        assert Notification.query.filter_by(user_id=target_id).count() == 0
        assert PushSubscription.query.filter_by(user_id=target_id).count() == 0
        assert db.session.execute(
            db.select(user_teams).where(user_teams.c.user_id == target_id)
        ).first() is None
        assert db.session.execute(
            db.select(ticket_collaborators).where(ticket_collaborators.c.user_id == target_id)
        ).first() is None
        # Tiket tempat user jadi kolaborator tetap ada — hanya relasinya bersih.
        assert Ticket.query.get(ticket_id) is not None


def test_delete_user_requires_admin(isolated_app):
    headers, _ = _auth_headers(isolated_app, 'staff_actor', 'Staff')

    with isolated_app.app_context():
        target = _create_user('target_user')
        db.session.commit()
        target_id = target.id

    resp = isolated_app.test_client().delete(f'/api/users/{target_id}', headers=headers)

    assert resp.status_code == 403
    with isolated_app.app_context():
        assert User.query.get(target_id) is not None


def test_delete_own_account_rejected(isolated_app):
    headers, admin_id = _auth_headers(isolated_app, 'admin_del', 'Administrator')

    resp = isolated_app.test_client().delete(f'/api/users/{admin_id}', headers=headers)

    assert resp.status_code == 400
    assert resp.get_json()['success'] is False
    with isolated_app.app_context():
        assert User.query.get(admin_id) is not None


def test_delete_user_not_found(isolated_app):
    headers, _ = _auth_headers(isolated_app, 'admin_del', 'Administrator')

    resp = isolated_app.test_client().delete('/api/users/99999', headers=headers)

    assert resp.status_code == 404
    assert resp.get_json()['success'] is False


def test_unexpected_error_returns_json_not_html(isolated_app, monkeypatch):
    """Error tak terduga di endpoint delete membalas JSON 500, bukan HTML."""
    # TESTING=True mengaktifkan propagate_exceptions, yang melewati
    # errorhandler — matikan agar handler global teruji.
    isolated_app.config['PROPAGATE_EXCEPTIONS'] = False

    headers, _ = _auth_headers(isolated_app, 'admin_del', 'Administrator')

    with isolated_app.app_context():
        target = _create_user('boom_target')
        db.session.commit()
        target_id = target.id

    def boom(*args, **kwargs):
        raise RuntimeError('simulated failure')

    monkeypatch.setattr(UserService, 'delete_user', staticmethod(boom))

    resp = isolated_app.test_client().delete(f'/api/users/{target_id}', headers=headers)

    assert resp.status_code == 500
    assert resp.is_json
    body = resp.get_json()
    assert body['success'] is False
    assert body['error']
    with isolated_app.app_context():
        assert User.query.get(target_id) is not None
