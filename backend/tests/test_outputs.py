"""Run: backend/venv/bin/python backend/tests/test_outputs.py.

Real Flask routes/services and disposable in-memory SQLite; no app factory,
schedulers, live database, SMTP, or push notifications.

Covers master data Output (meniru Category): CRUD /settings/outputs,
scoping team/global, dan validasi tickets.output saat create ticket.
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
# Importing app.config normally loads a local .env; tests must not read it.
with patch('dotenv.load_dotenv'):
    from app import db
from app.models import notification, system_log
from app.models.team import Team
from app.models.user import User
from app.models.master_data import Category, Output
from app.routes.tickets import tickets_bp
from app.routes.settings import settings_bp
from app.services.email_service import EmailService


def check():
    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI='sqlite://', JWT_SECRET_KEY='test-only-secret')
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(tickets_bp, url_prefix='/api/tickets')
    app.register_blueprint(settings_bp, url_prefix='/api/settings')
    with app.app_context(), patch.object(EmailService, 'send_ticket_confirmation'):
        db.create_all()
        db.session.add_all([
            Team(id=2, code='IT', name='IT', is_active=True),
            Team(id=7, code='COC', name='Graphic Design', is_active=True),
            Category(name='Other', team_id=None, is_active=True),
            Category(name='Graphic Design', team_id=7, is_active=True),
            Output(name='Weekly Report', team_id=None, is_active=True),
            Output(name='Infra Fix', team_id=2, is_active=True),
            Output(name='Poster', team_id=7, is_active=True),
            Output(name='Legacy', team_id=2, is_active=False),
            User(username='admin-out', full_name='Admin', password_hash='x', role='Administrator', is_active=True),
        ])
        db.session.commit()
        client = app.test_client()
        admin_id = User.query.filter_by(username='admin-out').one().id
        auth = {'Authorization': f'Bearer {create_access_token(identity=str(admin_id))}'}

        # --- CRUD /settings/outputs ---
        res = client.get('/api/settings/outputs')
        assert res.status_code == 200 and res.json['success'], res.json
        data = res.json['data']
        assert len(data) == 4, data
        by_name = {o['name']: o for o in data}
        assert by_name['Weekly Report']['teamId'] is None and by_name['Weekly Report']['teamCode'] is None
        assert by_name['Infra Fix']['teamId'] == 2 and by_name['Infra Fix']['teamCode'] == 'IT'
        assert by_name['Legacy']['isActive'] is False
        assert client.post('/api/settings/outputs', json={'name': 'X'}).status_code == 401
        assert client.post('/api/settings/outputs', json={'name': ''}, headers=auth).status_code == 400
        assert client.post('/api/settings/outputs', json={'name': '   '}, headers=auth).status_code == 400
        assert client.post('/api/settings/outputs', json={'name': 'Infra Fix'}, headers=auth).status_code == 400
        assert client.post('/api/settings/outputs', json={'name': ' infra fix '}, headers=auth).status_code == 400
        res = client.post('/api/settings/outputs', json={'name': 'New Out', 'description': 'd', 'teamId': 2}, headers=auth)
        assert res.status_code == 200 and res.json['data']['name'] == 'New Out', res.json
        new_id = res.json['data']['id']
        res = client.put(f'/api/settings/outputs/{new_id}', json={'name': 'Renamed', 'isActive': False, 'teamId': None}, headers=auth)
        assert res.status_code == 200, res.json
        assert res.json['data']['isActive'] is False and res.json['data']['teamId'] is None
        assert client.put('/api/settings/outputs/999', json={'name': 'Z'}, headers=auth).status_code == 404
        assert client.put(f'/api/settings/outputs/{new_id}', json={'name': 'Infra Fix'}, headers=auth).status_code == 400
        assert client.put(f'/api/settings/outputs/{new_id}', json={'name': 'INFRA FIX'}, headers=auth).status_code == 400
        assert client.delete('/api/settings/outputs/999', headers=auth).status_code == 404
        assert client.delete(f'/api/settings/outputs/{new_id}', headers=auth).status_code == 200
        print('PASS: CRUD /settings/outputs (auth admin, unik nama, team/global)')

        # --- Ticket create: validasi output ---
        def post(**fields):
            return client.post('/api/tickets', json={
                'title': 'Output check', 'description': 'Details', 'submitterName': 'Requester',
                'category': 'Other', 'teamCode': 'IT', **fields,
            })

        res = post(output='Infra Fix')
        assert res.status_code == 201 and res.json['ticket']['output'] == 'Infra Fix', res.json
        res = post(output='infra fix')
        assert res.status_code == 201 and res.json['ticket']['output'] == 'Infra Fix', res.json
        res = post(output='Weekly Report')
        assert res.status_code == 201 and res.json['ticket']['output'] == 'Weekly Report', res.json
        print('PASS: tiket dengan output team sendiri / global / case-insensitive tersimpan')

        for bad in [{'output': 'Poster'}, {'output': 'Legacy'}, {'output': 'tidak-ada'}]:
            res = post(**bad)
            assert res.status_code == 400 and 'Output' in res.json['error'], (bad, res.status_code, res.json)
        print('PASS: output team lain / nonaktif / tidak dikenal ditolak')

        res = post()
        assert res.status_code == 201 and res.json['ticket']['output'] is None, res.json
        res = post(output='')
        assert res.status_code == 201 and res.json['ticket']['output'] is None, res.json
        print('PASS: tiket tanpa output / output kosong tetap dibuat (output null)')

        res = post(teamCode='COC', category='Graphic Design', output='Poster', deadline='2099-12-01T12:30:00+07:00')
        assert res.status_code == 201 and res.json['ticket']['output'] == 'Poster', res.json
        res = post(teamCode='COC', category='Graphic Design', output='Infra Fix', deadline='2099-12-01T12:30:00+07:00')
        assert res.status_code == 400, res.json
        res = post(teamCode='COC', category='Graphic Design', output='Weekly Report', deadline='2099-12-01T12:30:00+07:00')
        assert res.status_code == 201 and res.json['ticket']['output'] == 'Weekly Report', res.json
        coc_code = res.json['ticket']['ticketCode']
        print('PASS: scoping output per team (IT/COC) + global di kedua team')

        # --- Tickets GET filter & search by output, PUT update output, and stats byOutput ---
        f_res = client.get('/api/tickets?output=Infra+Fix', headers=auth)
        assert f_res.status_code == 200 and f_res.json['total'] == 2, f_res.json
        assert all(t['output'] == 'Infra Fix' for t in f_res.json['tickets'])

        none_res = client.get('/api/tickets?output=none', headers=auth)
        assert none_res.status_code == 200 and none_res.json['total'] == 2, none_res.json
        assert all(t['output'] is None for t in none_res.json['tickets'])

        s_res = client.get('/api/tickets?search=Infra', headers=auth)
        assert s_res.status_code == 200 and s_res.json['total'] == 2, s_res.json

        # Update output on COC ticket: cross-team IT output rejected, COC output & clear allowed
        bad_put = client.put(f'/api/tickets/{coc_code}', json={'output': 'Infra Fix'}, headers=auth)
        assert bad_put.status_code == 400 and 'Output' in bad_put.json['error'], bad_put.json
        ok_put = client.put(f'/api/tickets/{coc_code}', json={'output': 'poster'}, headers=auth)
        assert ok_put.status_code == 200 and ok_put.json['ticket']['output'] == 'Poster', ok_put.json
        assert any('Output diganti' in n['content'] for n in ok_put.json['ticket']['notes'])
        clr_put = client.put(f'/api/tickets/{coc_code}', json={'output': ''}, headers=auth)
        assert clr_put.status_code == 200 and clr_put.json['ticket']['output'] is None, clr_put.json

        stats_res = client.get('/api/tickets/stats', headers=auth)
        assert stats_res.status_code == 200 and stats_res.json['stats']['byOutput']['Infra Fix'] == 2, stats_res.json
        print('PASS: filter/search output, update/clear output dgn history, dan stats byOutput')


if __name__ == '__main__':
    check()
