"""Combined workspace/SLA/deadline/break regression on disposable SQLite."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app import create_app, db
from app.models.team import Team
from app.models.user import User
from app.models.ticket import Ticket
from app.models.master_data import Category, Department, Status, BreakSetting, BreakLog
from app.models.notification import Notification
from app.services.ticket_service import TicketService
from app.services.notification_service import NotificationService
from app.services.break_service import auto_end_expired_breaks


def test_combined_workspace_flow():
    app = create_app('development', config_overrides={
        'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite://', 'SQLALCHEMY_ECHO': False,
        'JWT_SECRET_KEY': 'integration-test-secret-at-least-32-characters',
    })
    client = app.test_client()
    with app.app_context(), patch('app.services.email_service.EmailService.send_ticket_confirmation'), patch('app.services.push_service.dispatch_push_async') as push:
        db.create_all()
        it = Team(id=2, name='IT', code='IT', is_active=True)
        coc = Team(id=7, name='Corcom', code='COC', is_active=True)
        users = []
        for username, role, teams in [('it', 'Staff', [it]), ('coc', 'Staff', [coc]),
                                      ('admin', 'Administrator', []), ('none', 'Staff', [])]:
            user = User(username=username, full_name=username, role=role, teams=teams)
            user.set_password('test-password')
            users.append(user)
        db.session.add_all(users + [
            Department(name='Finance', code='FIN'),
            Category(name='Hardware', team_id=2, is_active=True),
            Category(name='Software', team_id=2, is_active=True),
            Category(name='Artwork', team_id=7, is_active=True),
            Category(name='Other', team_id=None, is_active=True),
            Status(name='New', is_default=True, filter_group='new'),
            Status(name='Assigned', filter_group='progress'),
            Status(name='In Progress', filter_group='progress'),
            Status(name='Resolved', filter_group='done'),
            BreakSetting(name='Default', work_start_time='08:00', work_end_time='17:00', daily_max_minutes=20),
        ])
        db.session.commit()
        headers = {}
        for user in users:
            response = client.post('/api/auth/login', json={'username': user.username, 'password': 'test-password'})
            assert response.status_code == 200, response.json
            headers[user.username] = {'Authorization': f"Bearer {response.json['token']}"}
        tickets = {}
        for code, category in [('IT', 'Hardware'), ('COC', 'Artwork')]:
            response = client.post('/api/tickets', json={
                'title': f'{code} integration', 'description': 'Combined regression',
                'submitterName': 'Requester', 'submitterDepartment': 'Finance',
                'category': category, 'teamCode': code, 'deadline': '2099-12-01T12:30:00+07:00',
            })
            assert response.status_code == 201, response.json
            tickets[code] = response.json['ticket']
        for username, code in [('it', 'IT'), ('coc', 'COC')]:
            own, other = tickets[code], tickets['COC' if code == 'IT' else 'IT']
            response = client.get('/api/tickets', headers=headers[username])
            assert [t['teamCode'] for t in response.json['tickets']] == [code]
            response = client.get('/api/tickets/stats', headers=headers[username])
            assert response.status_code == 200, response.json
            stats = response.json['stats']
            assert stats['total'] == 1 and sum(stats['byCategory'].values()) == 1, stats
            assert set(stats['byCategory']) == {own['category']}, stats
            assert client.get(f"/api/tickets?teamId={other['teamId']}", headers=headers[username]).status_code == 403
            assert client.put(f"/api/tickets/{other['id']}", headers=headers[username], json={'title': 'blocked'}).status_code == 403
            public = client.get(f"/api/tickets/{other['ticketCode']}", headers=headers[username]).json['ticket']
            assert public['hasStaffAccess'] is False and public['submitterDepartment'] is None
            response = client.put(f"/api/tickets/{own['id']}/assign", headers=headers[username], json={'userId': users[0 if code == 'IT' else 1].id})
            assert response.status_code == 200, response.json
            assigned = response.json['ticket']
            assert assigned['slaDeadline']
            if code == 'COC':
                assert assigned['slaDeadline'] == own['slaDeadline']
            else:
                assert assigned['takenAt'] and assigned['firstRespondedAt']
        assert client.get('/api/tickets', headers=headers['none']).json['total'] == 0
        assert client.get('/api/tickets/stats', headers=headers['none']).json['stats']['byCategory'] == {}
        assert client.get('/api/users/performance', headers=headers['none']).json['performance'] == []
        assert client.get('/api/tickets', headers=headers['admin']).json['total'] == 2
        # COC countdown must continue despite staff break and a stale SLA pause.
        creative = db.session.get(Ticket, tickets['COC']['id'])
        creative.sla_deadline = datetime.now(timezone.utc) + timedelta(minutes=5)
        creative.sla_paused_at = datetime.now(timezone.utc) - timedelta(hours=3)
        users[1].is_on_break = True
        users[1].break_started_at = datetime.now(timezone.utc) - timedelta(hours=2)
        db.session.commit()
        NotificationService.check_and_generate_sla_notifications(force=True, cooldown_seconds=0)
        assert Notification.query.filter_by(ticket_id=creative.id, type='deadline_warning').count() == 1
        NotificationService.check_and_generate_sla_notifications(force=True, cooldown_seconds=0)
        assert Notification.query.filter_by(ticket_id=creative.id, type='deadline_warning').count() == 1
        assert any(call.args[2]['type'] == 'deadline_warning' for call in push.call_args_list)
        # A stale IT break is capped at its own day's shift end, with one log only.
        users[1].is_on_break = False
        yesterday = datetime.now(timezone.utc) - timedelta(days=1)
        started = yesterday.replace(hour=9, minute=0, second=0, microsecond=0)
        users[0].is_on_break = True
        users[0].break_started_at = started
        db.session.commit()
        assert auto_end_expired_breaks() == 1
        assert auto_end_expired_breaks() == 0
        log = BreakLog.query.filter_by(user_id=users[0].id).one()
        assert log.duration_seconds == 3600
        assert not users[0].is_on_break
        # Regression: legacy COC ticket without deadline must NOT receive IT SLA on update_ticket
        legacy_coc = Ticket(
            ticket_code='LEG-001',
            title='Legacy COC without deadline',
            description='Pre-deadline migration ticket',
            status='Assigned',
            priority='high',
            category='Artwork',
            submitter_name='Requester',
            team_id=coc.id,
            assigned_to_id=users[1].id,
            sla_deadline=None,
        )
        db.session.add(legacy_coc)
        db.session.commit()
        upd_res = client.put(
            f'/api/tickets/{legacy_coc.id}',
            headers=headers['coc'],
            json={'status': 'In Progress', 'reason': 'mulai kerjakan'},
        )
        assert upd_res.status_code == 200, upd_res.json
        assert upd_res.json['ticket']['slaDeadline'] is None, upd_res.json
        # Regression: update_ticket must reject cross-team categories while allowing same-team updates
        bad_it_cat = client.put(
            f"/api/tickets/{tickets['IT']['id']}",
            headers=headers['it'],
            json={'category': 'Artwork'},
        )
        assert bad_it_cat.status_code == 400, bad_it_cat.json
        bad_coc_cat = client.put(
            f"/api/tickets/{tickets['COC']['id']}",
            headers=headers['coc'],
            json={'category': 'Hardware'},
        )
        assert bad_coc_cat.status_code == 400, bad_coc_cat.json
        ok_it_cat = client.put(
            f"/api/tickets/{tickets['IT']['id']}",
            headers=headers['it'],
            json={'category': 'Software'},
        )
        assert ok_it_cat.status_code == 200 and ok_it_cat.json['ticket']['category'] == 'Software', ok_it_cat.json
        ok_global_cat = client.put(
            f"/api/tickets/{tickets['COC']['id']}",
            headers=headers['coc'],
            json={'category': 'Other'},
        )
        assert ok_global_cat.status_code == 200 and ok_global_cat.json['ticket']['category'] == 'Other', ok_global_cat.json
        # Regression: COC tickets can be resolved 24/7 (e.g. Sunday 10:00 WIB) while IT tickets stay restricted to working hours
        from app.models.ticket import TicketNote
        sunday_wib_iso = '2026-12-06T03:00:00Z'  # Sunday 10:00 WIB
        future_iso = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        # COC future timestamp still rejected
        coc_future = client.put(
            f'/api/tickets/{legacy_coc.id}/status',
            headers=headers['coc'],
            json={'status': 'Resolved', 'resolutionSummary': 'Future attempt', 'resolvedAt': future_iso},
        )
        assert coc_future.status_code == 409, coc_future.json
        # COC Sunday resolve succeeds
        coc_sunday = client.put(
            f'/api/tickets/{legacy_coc.id}/status',
            headers=headers['coc'],
            json={'status': 'Resolved', 'resolutionSummary': 'Selesai di hari Minggu', 'resolvedAt': sunday_wib_iso},
        )
        assert coc_sunday.status_code == 200, coc_sunday.json
        assert coc_sunday.json['ticket']['status'] == 'Resolved'
        assert coc_sunday.json['ticket']['resolvedAt'] is not None
        # IT Sunday resolve still rejected AND does not prematurely commit a resolved note
        it_notes_before = TicketNote.query.filter_by(ticket_id=tickets['IT']['id']).count()
        it_sunday = client.put(
            f"/api/tickets/{tickets['IT']['id']}/status",
            headers=headers['it'],
            json={'status': 'Resolved', 'resolutionSummary': 'Sunday IT attempt', 'resolvedAt': sunday_wib_iso},
        )
        assert it_sunday.status_code == 409, it_sunday.json
        it_notes_after = TicketNote.query.filter_by(ticket_id=tickets['IT']['id']).count()
        assert it_notes_after == it_notes_before, f'Expected no premature note commit, got {it_notes_before} -> {it_notes_after}'
        print('PASS: login, team isolation, stats, shared tracking, IT assignment SLA, COC deadline/push dedupe, break cap, legacy COC no-SLA, category team guard, COC 24/7 resolve')
        db.session.remove()
        db.drop_all()
