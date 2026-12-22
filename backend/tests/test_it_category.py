"""Run: backend/venv/bin/python -m pytest backend/tests/test_it_category.py

Form request IT tidak lagi meminta Category: tiket IT dibuat sebagai
"Uncategorized" dan IT menentukannya saat resolve. COC tetap wajib kategori.
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask
from flask_jwt_extended import JWTManager
with patch('dotenv.load_dotenv'):
    from app import db
from app.models import notification, system_log  # noqa: F401
from app.models.team import Team
from app.models.master_data import Category
from app.routes.tickets import tickets_bp
from app.services.email_service import EmailService


def check():
    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI='sqlite://', JWT_SECRET_KEY='test-only-secret')
    db.init_app(app)
    JWTManager(app)
    app.register_blueprint(tickets_bp, url_prefix='/api/tickets')
    with app.app_context(), patch.object(EmailService, 'send_ticket_confirmation'):
        db.create_all()
        db.session.add_all([
            Team(id=2, code='IT', name='IT', is_active=True),
            Team(id=7, code='COC', name='Graphic Design', is_active=True),
            Category(name='Hardware', team_id=2, is_active=True),
            Category(name='Banner', team_id=7, is_active=True),
        ])
        db.session.commit()
        client = app.test_client()

        def post(**fields):
            return client.post('/api/tickets', json={
                'title': 'Printer rusak', 'description': 'Tidak bisa print',
                'priority': 'medium', 'submitterName': 'Budi',
                'submitterDepartment': 'HR', **fields,
            })

        # IT tanpa category -> Uncategorized
        res = post(teamCode='IT')
        assert res.status_code in (200, 201), res.json
        assert res.json['ticket']['category'] == 'Uncategorized', res.json
        # IT category eksplisit valid tetap diterima
        res = post(teamCode='IT', category='Hardware')
        assert res.status_code in (200, 201) and res.json['ticket']['category'] == 'Hardware', res.json
        # IT category tidak dikenal tetap ditolak
        res = post(teamCode='IT', category='Ngawur')
        assert res.status_code == 400, res.json
        # COC tanpa category ditolak
        res = post(teamCode='COC')
        assert res.status_code == 400, res.json
        # COC dengan kategori desain diterima
        res = post(teamCode='COC', category='Banner', deadline='2099-12-01T12:30:00+07:00')
        assert res.status_code in (200, 201) and res.json['ticket']['category'] == 'Banner', res.json
        print('PASS: category IT opsional (Uncategorized), COC wajib')


def test_it_category():
    check()


if __name__ == '__main__':
    check()
