"""Run: backend/venv/bin/python backend/tests/test_new_ticket_push.py.

Tiket baru harus membuat notifikasi 'new_ticket' (+ dispatch web push)
hanya untuk agent (Staff & Administrator) di tim pemilik tiket.
In-memory SQLite; EmailService dan dispatch_push_async di-mock.
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask
from flask_jwt_extended import JWTManager
# Importing app.config normally loads a local .env; tests must not read it.
with patch('dotenv.load_dotenv'):
    from app import db
from app.models import notification, system_log  # noqa: F401  (registrasi model)
from app.models.team import Team
from app.models.master_data import Category, Department
from app.models.user import User
from app.models.notification import Notification
from app.routes.tickets import tickets_bp
from app.services.email_service import EmailService


def check():
    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI='sqlite://', JWT_SECRET_KEY='test-only-secret')
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(tickets_bp, url_prefix='/api/tickets')

    dispatched = []

    def fake_dispatch(app_obj, user_id, payload):
        dispatched.append((user_id, payload))

    with app.app_context(), \
            patch.object(EmailService, 'send_ticket_confirmation'), \
            patch('app.services.push_service.dispatch_push_async', fake_dispatch):
        db.create_all()
        it = Team(id=2, code='IT', name='IT', is_active=True)
        coc = Team(id=7, code='COC', name='Graphic Design', is_active=True)

        def mkuser(username, role, teams):
            u = User(username=username, full_name=username, role=role, teams=teams)
            u.set_password('test-password')
            return u

        staff_it = mkuser('staff_it', 'Staff', [it])
        admin_it = mkuser('admin_it', 'Administrator', [it])
        mgr_it = mkuser('mgr_it', 'Management', [it])
        staff_coc = mkuser('staff_coc', 'Staff', [coc])
        db.session.add_all([it, coc, staff_it, admin_it, mgr_it, staff_coc,
                            Department(name='Finance', code='FIN'),
                            Category(name='Hardware', team_id=2, is_active=True),
                            Category(name='Artwork', team_id=7, is_active=True)])
        db.session.commit()
        client = app.test_client()

        def post(**fields):
            return client.post('/api/tickets', json={
                'title': 'Push check', 'description': 'Details',
                'submitterName': 'Requester', 'submitterDepartment': 'Finance',
                **fields,
            })

        # Tiket IT -> hanya agent IT (Staff + Administrator); Management & COC tidak
        r = post(teamId=2, category='Hardware')
        assert r.status_code in (200, 201), r.get_json()
        rows = Notification.query.filter_by(type='new_ticket').all()
        got = sorted(n.user_id for n in rows)
        want = sorted([staff_it.id, admin_it.id])
        assert got == want, f'IT ticket recipients {got} != {want}'
        assert len(dispatched) == 2, f'dispatch web push {len(dispatched)} != 2'
        assert all(p['type'] == 'new_ticket' for _, p in dispatched)

        # Tiket COC -> hanya agent COC
        Notification.query.delete()
        db.session.commit()
        dispatched.clear()
        r = post(teamId=7, category='Artwork', deadline='2099-12-01T12:30:00+07:00')
        assert r.status_code in (200, 201), r.get_json()
        rows = Notification.query.filter_by(type='new_ticket').all()
        got = sorted(n.user_id for n in rows)
        assert got == [staff_coc.id], f'COC ticket recipients {got} != [{staff_coc.id}]'
        assert len(dispatched) == 1, f'dispatch web push {len(dispatched)} != 1'

    print('PASS: new-ticket push hanya ke agent tim pemilik tiket')


if __name__ == '__main__':
    check()
