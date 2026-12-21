"""Tests for submitter feedback flow on Resolved tickets.

Cakupan:
- feedback token hanya dibuat untuk submitter opt-in (receive_updates + email)
- GET validasi token tidak mengubah state apapun
- satisfied wajib rating 1-5 dan menutup tiket (Closed)
- reopen wajib alasan, status kembali kerja, sisa SLA terjaga
- token sekali pakai (dipakai ulang -> 409), kedaluwarsa -> 410
- auto-close menutup tiket Resolved >24 jam + feedback auto_closed
- siklus resolve kedua setelah reopen membuat baris feedback baru

Run: backend/venv/bin/python -m pytest backend/tests/test_ticket_feedback.py -v
"""
import os
import re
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

from app.models.master_data import Category, Department, Status
from app.models.system_log import SystemLog
from app.models.team import Team
from app.models.ticket import Ticket
from app.models.ticket_feedback import TicketFeedback
from app.models.user import User
from app.services.email_service import EmailService
from app.services.ticket_service import TicketService
from app.services import feedback_service


@pytest.fixture
def app_ctx(monkeypatch):
    """Isolated SQLite app with seeded master data; never touches PostgreSQL."""
    tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    tmp_path = tmp.name
    tmp.close()

    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}')
    monkeypatch.setenv('DISABLE_BREAK_AUTO_END', '1')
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
        db.session.add_all([
            Team(id=2, code='IT', name='IT', is_active=True),
            Department(name='Finance', code='FIN'),
            Category(name='Other', team_id=None, is_active=True),
            Status(name='New', color='#3B82F6', order=1, is_default=True,
                   filter_group='new', requires_reason=False),
            Status(name='Assigned', color='#F59E0B', order=3,
                   filter_group='progress', requires_reason=False),
            Status(name='In Progress', color='#10B981', order=4,
                   filter_group='progress', requires_reason=False),
            Status(name='Resolved', color='#059669', order=6,
                   filter_group='done', requires_reason=True),
            Status(name='Closed', color='#6B7280', order=7,
                   filter_group='done', requires_reason=False),
        ])
        staff = User(username='staff1', full_name='Staff One', role='Staff',
                     email='staff1@example.com')
        staff.set_password('x')
        db.session.add(staff)
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()

    try:
        os.remove(tmp_path)
    except OSError:
        pass


@pytest.fixture
def staff(app_ctx):
    return User.query.filter_by(username='staff1').first()


def _make_ticket(receive_updates=True, email='user@example.com', **overrides):
    data = {
        'title': 'Printer rusak',
        'description': 'Tidak bisa print',
        'submitterName': 'Requester',
        'submitterDepartment': 'Finance',
        'submitterEmail': email,
        'category': 'Other',
        'receiveUpdates': receive_updates,
    }
    data.update(overrides)
    return TicketService.create_ticket(data)


def _resolve_ticket(ticket, staff, summary='Sudah diperbaiki'):
    """Resolve via update_ticket_status.

    validate_resolved_at_working_hours melempar di luar jam kerja WIB /
    weekend / hari libur — di-patch supaya test deterministik kapan pun
    dijalankan (normalisasi ke UTC naive, sama seperti return aslinya).
    """
    with patch.object(
        TicketService, 'validate_resolved_at_working_hours',
        side_effect=lambda dt: (
            dt.astimezone(timezone.utc).replace(tzinfo=None)
            if dt and dt.tzinfo else dt
        ),
    ):
        return TicketService.update_ticket_status(
            ticket.id, 'Resolved', resolution_summary=summary, user_id=staff.id
        )


def _feedback_urls(mock_send):
    """Extract satisfied/reopen URLs captured by the mocked resolved email."""
    assert mock_send.call_count == 1
    _, kwargs = mock_send.call_args
    satisfied = kwargs.get('satisfied_url')
    reopen = kwargs.get('reopen_url')
    assert satisfied and 'action=satisfied' in satisfied and 'token=' in satisfied
    assert reopen and 'action=reopen' in reopen
    token = re.search(r'token=([^&]+)', satisfied).group(1)
    return satisfied, reopen, token


class TestFeedbackCreation:
    def test_token_created_only_for_opt_in_with_email(self, app_ctx, staff):
        with patch.object(EmailService, 'send_ticket_resolved') as send:
            t_optin = _make_ticket()
            _resolve_ticket(t_optin, staff)
            fb = TicketFeedback.query.filter_by(ticket_id=t_optin.id).first()
            assert fb is not None
            assert fb.status == 'pending'
            assert fb.token_hash and len(fb.token_hash) == 64
            # Token mentah tidak disimpan; masa berlaku = resolved + 24 jam
            assert fb.token_expires_at and fb.resolved_at_snapshot
            _feedback_urls(send)

        with patch.object(EmailService, 'send_ticket_resolved') as send:
            t_no_opt = _make_ticket(receive_updates=False)
            _resolve_ticket(t_no_opt, staff)
            assert TicketFeedback.query.filter_by(ticket_id=t_no_opt.id).count() == 0
            assert send.call_count == 0

        with patch.object(EmailService, 'send_ticket_resolved') as send:
            t_no_email = _make_ticket(email=None)
            _resolve_ticket(t_no_email, staff)
            assert TicketFeedback.query.filter_by(ticket_id=t_no_email.id).count() == 0
            assert send.call_count == 0

    def test_direct_close_by_staff_creates_no_feedback(self, app_ctx, staff):
        with patch.object(EmailService, 'send_ticket_resolved') as send:
            ticket = _make_ticket()
            TicketService.update_ticket_status(
                ticket.id, 'Closed', reason='Duplicate', user_id=staff.id
            )
            assert TicketFeedback.query.filter_by(ticket_id=ticket.id).count() == 0
            assert send.call_count == 0

    def test_resolve_pauses_sla(self, app_ctx, staff):
        with patch.object(EmailService, 'send_ticket_resolved'):
            ticket = _make_ticket()
            _resolve_ticket(ticket, staff)
            ticket = db.session.get(Ticket, ticket.id)
            assert ticket.sla_paused_at is not None


class TestFeedbackValidation:
    def _resolved_ticket_with_token(self, staff):
        with patch.object(EmailService, 'send_ticket_resolved') as send:
            ticket = _make_ticket()
            _resolve_ticket(ticket, staff)
            _, _, token = _feedback_urls(send)
        return ticket, token

    def test_get_validation_does_not_change_state(self, app_ctx, staff):
        ticket, token = self._resolved_ticket_with_token(staff)
        client = app_ctx.test_client()

        before_status = ticket.status
        before_feedback = TicketFeedback.query.filter_by(ticket_id=ticket.id).first()
        before_submitted = before_feedback.submitted_at

        resp = client.get(
            f'/api/tickets/{ticket.ticket_code}/feedback?token={token}&action=satisfied'
        )
        assert resp.status_code == 200, resp.json
        body = resp.json
        assert body['success'] is True
        assert body['action'] == 'satisfied'
        # Hanya data minimal yang dibocorkan
        assert body['ticket']['ticketCode'] == ticket.ticket_code
        assert body['ticket']['title'] == ticket.title
        assert 'submitterEmail' not in body['ticket']
        assert 'description' not in body['ticket']

        db.session.expire_all()
        ticket = db.session.get(Ticket, ticket.id)
        fb = TicketFeedback.query.filter_by(ticket_id=ticket.id).first()
        assert ticket.status == before_status
        assert fb.status == 'pending'
        assert fb.submitted_at == before_submitted
        # GET tidak menghasilkan log apapun
        assert SystemLog.query.filter_by(action='Ticket Feedback Submitted').count() == 0

    def test_get_invalid_and_mismatched_token(self, app_ctx, staff):
        ticket, token = self._resolved_ticket_with_token(staff)
        client = app_ctx.test_client()
        assert client.get(
            f'/api/tickets/{ticket.ticket_code}/feedback?token=bogus'
        ).status_code == 404
        assert client.get(
            f'/api/tickets/NOPE-999/feedback?token={token}'
        ).status_code == 404

    def test_get_expired_token_returns_410(self, app_ctx, staff):
        ticket, token = self._resolved_ticket_with_token(staff)
        fb = TicketFeedback.query.filter_by(ticket_id=ticket.id).first()
        fb.token_expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        db.session.commit()
        resp = app_ctx.test_client().get(
            f'/api/tickets/{ticket.ticket_code}/feedback?token={token}'
        )
        assert resp.status_code == 410


class TestSatisfied:
    def _setup(self, staff):
        with patch.object(EmailService, 'send_ticket_resolved') as send:
            ticket = _make_ticket()
            _resolve_ticket(ticket, staff)
            _, _, token = _feedback_urls(send)
        return ticket, token

    def test_satisfied_requires_rating(self, app_ctx, staff):
        ticket, token = self._setup(staff)
        client = app_ctx.test_client()
        for payload in [{}, {'rating': 0}, {'rating': 6}, {'rating': 'abc'}]:
            resp = client.post(
                f'/api/tickets/{ticket.ticket_code}/feedback',
                json={'token': token, 'action': 'satisfied', **payload},
            )
            assert resp.status_code == 400, (payload, resp.status_code, resp.json)
        db.session.expire_all()
        ticket = db.session.get(Ticket, ticket.id)
        assert ticket.status == 'Resolved'

    def test_satisfied_closes_ticket(self, app_ctx, staff):
        ticket, token = self._setup(staff)
        client = app_ctx.test_client()
        resp = client.post(
            f'/api/tickets/{ticket.ticket_code}/feedback',
            json={'token': token, 'action': 'satisfied', 'rating': 5,
                  'comment': 'Mantap, cepat selesai'},
        )
        assert resp.status_code == 200, resp.json
        db.session.expire_all()
        ticket = db.session.get(Ticket, ticket.id)
        assert ticket.status == 'Closed'
        assert ticket.sla_paused_at is None
        fb = TicketFeedback.query.filter_by(ticket_id=ticket.id).first()
        assert fb.status == 'satisfied'
        assert fb.rating == 5
        assert fb.comment == 'Mantap, cepat selesai'
        assert fb.submitted_at is not None
        assert SystemLog.query.filter(
            SystemLog.target_id == ticket.id,
            SystemLog.action.ilike('%feedback%'),
        ).count() >= 1

    def test_token_single_use(self, app_ctx, staff):
        ticket, token = self._setup(staff)
        client = app_ctx.test_client()
        first = client.post(
            f'/api/tickets/{ticket.ticket_code}/feedback',
            json={'token': token, 'action': 'satisfied', 'rating': 4},
        )
        assert first.status_code == 200
        second = client.post(
            f'/api/tickets/{ticket.ticket_code}/feedback',
            json={'token': token, 'action': 'satisfied', 'rating': 1},
        )
        assert second.status_code == 409

    def test_expired_token_rejected(self, app_ctx, staff):
        ticket, token = self._setup(staff)
        fb = TicketFeedback.query.filter_by(ticket_id=ticket.id).first()
        fb.token_expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        db.session.commit()
        resp = app_ctx.test_client().post(
            f'/api/tickets/{ticket.ticket_code}/feedback',
            json={'token': token, 'action': 'satisfied', 'rating': 5},
        )
        assert resp.status_code == 410
        db.session.expire_all()
        assert db.session.get(Ticket, ticket.id).status == 'Resolved'


class TestReopen:
    def _setup(self, staff):
        with patch.object(EmailService, 'send_ticket_resolved') as send:
            ticket = _make_ticket()
            _resolve_ticket(ticket, staff)
            _, _, token = _feedback_urls(send)
        return ticket, token

    def test_reopen_requires_reason(self, app_ctx, staff):
        ticket, token = self._setup(staff)
        resp = app_ctx.test_client().post(
            f'/api/tickets/{ticket.ticket_code}/feedback',
            json={'token': token, 'action': 'reopen'},
        )
        assert resp.status_code == 400
        db.session.expire_all()
        assert db.session.get(Ticket, ticket.id).status == 'Resolved'

    def test_reopen_restores_work_status_and_sla(self, app_ctx, staff):
        ticket, token = self._setup(staff)
        ticket = db.session.get(Ticket, ticket.id)
        assert ticket.assigned_to_id == staff.id

        now = datetime.now(timezone.utc)
        paused_at = (now - timedelta(hours=2)).replace(tzinfo=None)
        old_deadline = (now + timedelta(hours=8)).replace(tzinfo=None)
        ticket.sla_paused_at = paused_at
        ticket.sla_deadline = old_deadline
        db.session.commit()

        remaining_before = TicketService.calculate_business_duration_minutes(
            paused_at.replace(tzinfo=timezone.utc), old_deadline.replace(tzinfo=timezone.utc)
        )

        with patch.object(EmailService, 'send_ticket_reopened_to_assignee') as mail:
            resp = app_ctx.test_client().post(
                f'/api/tickets/{ticket.ticket_code}/feedback',
                json={'token': token, 'action': 'reopen',
                      'reason': 'Masih error saat print dokumen besar'},
            )
        assert resp.status_code == 200, resp.json

        db.session.expire_all()
        ticket = db.session.get(Ticket, ticket.id)
        # Assignee ada -> kembali ke status kerja In Progress
        assert ticket.status == 'In Progress'
        assert ticket.resolved_at is None
        assert ticket.sla_paused_at is None
        # Sisa SLA (dalam menit jam kerja) sama seperti saat tiket di-resolve
        remaining_after = TicketService.calculate_business_duration_minutes(
            datetime.now(timezone.utc), ticket.sla_deadline.replace(tzinfo=timezone.utc)
        )
        assert abs(remaining_after - remaining_before) <= 2, (
            remaining_before, remaining_after
        )

        fb = TicketFeedback.query.filter_by(ticket_id=ticket.id).first()
        assert fb.status == 'reopened'
        assert fb.reopen_reason == 'Masih error saat print dokumen besar'
        assert fb.submitted_at is not None

        # Notifikasi reopen ke assignee (push + email)
        assert mail.call_count == 1
        from app.models.notification import Notification
        notif = Notification.query.filter_by(
            ticket_id=ticket.id, type='ticket_reopened'
        ).first()
        assert notif is not None and notif.user_id == staff.id
        assert 'Masih error' in (notif.reason or '') or 'Masih error' in (notif.message or '')

        # Riwayat resolve pertama tetap terbaca via feedback row
        assert fb.resolved_at_snapshot is not None

    def test_second_cycle_creates_new_feedback(self, app_ctx, staff):
        ticket, token1 = self._setup(staff)
        client = app_ctx.test_client()
        resp = client.post(
            f'/api/tickets/{ticket.ticket_code}/feedback',
            json={'token': token1, 'action': 'reopen', 'reason': 'Belum beres'},
        )
        assert resp.status_code == 200

        with patch.object(EmailService, 'send_ticket_resolved') as send:
            _resolve_ticket(db.session.get(Ticket, ticket.id), staff)
            _, _, token2 = _feedback_urls(send)

        assert token2 != token1
        rows = TicketFeedback.query.filter_by(ticket_id=ticket.id).order_by(TicketFeedback.id).all()
        assert len(rows) == 2
        assert rows[0].status == 'reopened'
        assert rows[1].status == 'pending'


class TestAutoClose:
    def test_auto_close_resolved_older_than_24h(self, app_ctx, staff):
        with patch.object(EmailService, 'send_ticket_resolved') as send:
            t_old = _make_ticket()
            _resolve_ticket(t_old, staff)
            t_new = _make_ticket(title='Tiket baru')
            _resolve_ticket(t_new, staff)

        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=25)
        for t in (t_old, t_new):
            db.session.get(Ticket, t.id).resolved_at = cutoff - timedelta(hours=0)
        db.session.get(Ticket, t_old.id).resolved_at = cutoff
        db.session.get(Ticket, t_new.id).resolved_at = (
            datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        )
        db.session.commit()

        closed = feedback_service.auto_close_resolved_tickets()
        assert closed == 1

        db.session.expire_all()
        assert db.session.get(Ticket, t_old.id).status == 'Closed'
        assert db.session.get(Ticket, t_old.id).sla_paused_at is None
        fb_old = TicketFeedback.query.filter_by(ticket_id=t_old.id).first()
        assert fb_old.status == 'auto_closed'
        assert SystemLog.query.filter(
            SystemLog.target_id == t_old.id,
            SystemLog.action.ilike('%auto%closed%'),
        ).count() >= 1

        # Tiket Resolved < 24 jam tidak disentuh
        assert db.session.get(Ticket, t_new.id).status == 'Resolved'
        assert TicketFeedback.query.filter_by(ticket_id=t_new.id).first().status == 'pending'

    def test_auto_close_without_opt_in_feedback(self, app_ctx, staff):
        with patch.object(EmailService, 'send_ticket_resolved'):
            ticket = _make_ticket(receive_updates=False)
            _resolve_ticket(ticket, staff)
        db.session.get(Ticket, ticket.id).resolved_at = (
            datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=30)
        )
        db.session.commit()
        assert feedback_service.auto_close_resolved_tickets() == 1
        db.session.expire_all()
        assert db.session.get(Ticket, ticket.id).status == 'Closed'

    def test_auto_close_does_not_double_process(self, app_ctx, staff):
        """Klaim atomik: tiket yang sudah tidak Resolved di-skip."""
        with patch.object(EmailService, 'send_ticket_resolved'):
            ticket = _make_ticket()
            _resolve_ticket(ticket, staff)
        db.session.get(Ticket, ticket.id).resolved_at = (
            datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=30)
        )
        db.session.get(Ticket, ticket.id).status = 'Closed'
        db.session.commit()
        assert feedback_service.auto_close_resolved_tickets() == 0


class TestSatisfiedNotification:
    def test_satisfied_notifies_assignee(self, app_ctx, staff):
        with patch.object(EmailService, 'send_ticket_resolved') as send:
            ticket = _make_ticket()
            _resolve_ticket(ticket, staff)
            _, _, token = _feedback_urls(send)

        resp = app_ctx.test_client().post(
            f'/api/tickets/{ticket.ticket_code}/feedback',
            json={'token': token, 'action': 'satisfied', 'rating': 5},
        )
        assert resp.status_code == 200
        from app.models.notification import Notification
        notif = Notification.query.filter_by(
            ticket_id=ticket.id, type='feedback_satisfied'
        ).first()
        assert notif is not None and notif.user_id == staff.id
