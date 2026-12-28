"""Feedback submitter setelah tiket Resolved + auto-close 24 jam.

Alur:
- Transisi ke Resolved -> baris feedback 'pending' + email resolved+feedback
  (hanya submitter opt-in: receive_updates + submitter_email). Token mentah
  hanya ada di email; di DB disimpan hash sha256-nya, berlaku 24 jam (sama
  dengan batas auto-close) dan sekali pakai.
- Submitter konfirmasi 'satisfied' (rating wajib) -> tiket Closed.
- Submitter 'reopen' (alasan wajib) -> tiket kembali ke status kerja, SLA
  lanjut dari sisa sebelumnya (pause selama menunggu feedback tidak memakan
  SLA), baris feedback -> 'reopened'.
- Tanpa respons 24 jam -> scheduler menutup tiket (auto_closed). Berlaku untuk
  SEMUA tiket Resolved termasuk yang tidak opt-in.
"""
import hashlib
import logging
import os
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from flask import current_app, has_app_context

from app import db
from app.models.master_data import Status
from app.models.ticket import Ticket, TicketNote
from app.models.ticket_feedback import TicketFeedback
from app.utils.logging import log_activity
from app.utils.security import sanitize_html, NOTE_ALLOWED_TAGS

logger = logging.getLogger(__name__)

AUTO_CLOSE_HOURS = 24
AUTO_CLOSE_CHECK_SECONDS = 60

STATUS_PENDING = 'pending'
STATUS_SATISFIED = 'satisfied'
STATUS_REOPENED = 'reopened'
STATUS_AUTO_CLOSED = 'auto_closed'


# ── Token ──────────────────────────────────────────────────────────────────

def generate_token():
    """Token acak kriptografis untuk link feedback (disimpan hanya hash-nya)."""
    return secrets.token_urlsafe(32)


def hash_token(token):
    return hashlib.sha256(str(token).encode('utf-8')).hexdigest()


# ── Helper waktu & status ──────────────────────────────────────────────────

def _as_naive_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _as_utc(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _status_obj(name):
    return Status.query.filter(Status.name.ilike(str(name).strip())).first()


def _status_name(name, fallback):
    obj = _status_obj(name)
    return obj.name if obj else fallback


def _closed_status_name():
    return _status_name('closed', 'Closed')


def _reopen_status_name(ticket):
    """Status kerja saat reopen: 'In Progress' bila ada assignee, selain itu
    'Open' — diverifikasi ke master Status; fallback ke status grup progress
    pertama bila nama tidak ditemukan."""
    preferred = 'in progress' if ticket.assigned_to_id else 'open'
    st = _status_obj(preferred)
    if st:
        return st.name
    from app.services.master_data_service import _infer_filter_group
    for s in Status.query.order_by(Status.order).all():
        if (s.filter_group or _infer_filter_group(s.name, s.is_default)) == 'progress':
            return s.name
    return 'In Progress' if ticket.assigned_to_id else 'Open'


def _note_author_id(ticket):
    """author_id wajib-isi untuk system note: assignee, admin pertama, atau 1."""
    if ticket.assigned_to_id:
        return ticket.assigned_to_id
    from app.models.user import User
    admin = User.query.filter(User.role == 'Administrator').first()
    return admin.id if admin else 1


def _add_system_note(ticket, content):
    ticket.notes.append(TicketNote(
        ticket_id=ticket.id,
        content=sanitize_html(content, allowed_tags=NOTE_ALLOWED_TAGS),
        author_id=_note_author_id(ticket),
        is_internal=True,
    ))


def _feedback_url(ticket, token, action):
    base = 'http://localhost:5173'
    if has_app_context():
        base = current_app.config.get('FRONTEND_URL', base)
    return f"{base.rstrip('/')}/ticket/{ticket.ticket_code}/feedback?token={token}&action={action}"


# ── Pemicu saat resolve ────────────────────────────────────────────────────

def create_pending_feedback(ticket):
    """Buat baris feedback pending untuk satu siklus resolve.

    Hanya untuk submitter opt-in (receive_updates + submitter_email).
    Satu pending per tiket per siklus — pemanggil bertanggung jawab hanya
    memanggil saat TRANSISI masuk Resolved; guard defensif skip bila masih
    ada pending tersisa.
    """
    if not (getattr(ticket, 'receive_updates', False) and ticket.submitter_email):
        return None, None
    existing = TicketFeedback.query.filter_by(
        ticket_id=ticket.id, status=STATUS_PENDING
    ).first()
    if existing:
        return None, None
    token = generate_token()
    resolved_at = _as_naive_utc(ticket.resolved_at) or _as_naive_utc(datetime.now(timezone.utc))
    feedback = TicketFeedback(
        ticket_id=ticket.id,
        token_hash=hash_token(token),
        token_expires_at=resolved_at + timedelta(hours=AUTO_CLOSE_HOURS),
        status=STATUS_PENDING,
        resolved_at_snapshot=resolved_at,
    )
    db.session.add(feedback)
    return feedback, token


def notify_ticket_resolved(ticket):
    """Pasca transisi ke Resolved: feedback pending + SATU email gabungan
    (ringkasan penyelesaian + permintaan feedback) menggantikan email resolved
    lama. Tiket non opt-in: tidak ada token/email (perilaku lama dipertahankan).
    """
    feedback, token = create_pending_feedback(ticket)
    if not feedback:
        return
    # Commit baris feedback lebih dulu — kegagalan kirim email tidak menghapus
    # jejak pending-nya (auto-close tetap berlaku).
    db.session.commit()
    from app.services.email_service import EmailService
    EmailService.send_ticket_resolved(
        ticket,
        satisfied_url=_feedback_url(ticket, token, 'satisfied'),
        reopen_url=_feedback_url(ticket, token, 'reopen'),
    )


def mark_pending_feedback_auto_closed(ticket):
    """Tandai feedback pending -> auto_closed (dipakai auto-close maupun saat
    staff menutup tiket Resolved secara manual tanpa menunggu respons)."""
    TicketFeedback.query.filter_by(
        ticket_id=ticket.id, status=STATUS_PENDING
    ).update({'status': STATUS_AUTO_CLOSED}, synchronize_session=False)


# ── Validasi token publik ──────────────────────────────────────────────────

def find_feedback_by_token(ticket, token):
    if not token:
        return None
    return TicketFeedback.query.filter_by(
        ticket_id=ticket.id, token_hash=hash_token(token)
    ).first()


def classify_feedback(feedback, now=None):
    """Status usability token: 'ok' | 'used' | 'expired'."""
    if feedback is None:
        return 'invalid'
    if feedback.status != STATUS_PENDING:
        return 'used'
    now = _as_naive_utc(now or datetime.now(timezone.utc))
    if feedback.token_expires_at and now > _as_naive_utc(feedback.token_expires_at):
        return 'expired'
    return 'ok'


def ticket_awaits_feedback(ticket):
    return str(ticket.status or '').strip().lower() == 'resolved'


# ── Submit feedback ────────────────────────────────────────────────────────

def submit_satisfied(ticket, feedback, rating, comment=None):
    """Submitter konfirmasi selesai -> tiket Closed."""
    now = datetime.now(timezone.utc)
    old_status = _status_obj('resolved')
    closed_status = _status_obj('closed')
    TicketService_pause_transition(ticket, old_status, closed_status, now)
    ticket.status = _closed_status_name()
    ticket.updated_at = now

    feedback.status = STATUS_SATISFIED
    feedback.rating = int(rating)
    feedback.comment = sanitize_html(str(comment).strip()) if comment and str(comment).strip() else None
    feedback.submitted_at = _as_naive_utc(now)

    _add_system_note(
        ticket,
        f"<p><strong>Status changed from Resolved to {ticket.status}</strong></p>"
        f"<p><em>Reason:</em> Submitter confirmed resolution via feedback "
        f"(rating {int(rating)}/5)</p>",
    )
    log_activity(
        action="Ticket Closed via Feedback",
        details=f"Ticket {ticket.ticket_code} closed via submitter feedback (rating {int(rating)}/5)",
        target_id=ticket.id,
        auto_commit=False,
    )
    db.session.commit()
    _notify_assignee_satisfied(ticket, rating)
    return ticket


def submit_reopen(ticket, feedback, reason, rating=None, comment=None):
    """Submitter minta buka lagi -> status kerja + SLA lanjut dari sisa."""
    now = datetime.now(timezone.utc)
    new_status_name = _reopen_status_name(ticket)
    old_status = _status_obj('resolved')
    new_status = _status_obj(new_status_name)

    # Resume SLA: geser deadline sejauh durasi pause mengikuti pola pause yang
    # ada — sisa SLA (menit jam kerja) sama seperti saat tiket di-resolve.
    TicketService_pause_transition(ticket, old_status, new_status, now)

    ticket.status = new_status_name
    ticket.resolved_at = None  # riwayat resolve lama tetap di resolved_at_snapshot + notes
    ticket.updated_at = now

    feedback.status = STATUS_REOPENED
    feedback.reopen_reason = sanitize_html(str(reason).strip())
    feedback.rating = int(rating) if rating is not None else None
    feedback.comment = sanitize_html(str(comment).strip()) if comment and str(comment).strip() else None
    feedback.submitted_at = _as_naive_utc(now)

    from app.services.ticket_service import TicketService
    is_design = TicketService.is_graphic_design_ticket(ticket)
    ticket.sla_status = TicketService.calculate_sla_status(
        ticket.sla_deadline,
        ticket.resolved_at,
        ticket.sla_paused_at,
        ticket.assigned_user,
        is_design=is_design,
        status=ticket.status,
        taken_at=ticket.taken_at,
    )

    _add_system_note(
        ticket,
        "<p><strong>Ticket reopened via submitter feedback</strong></p>"
        f"<p><em>Reason:</em> {sanitize_html(str(reason).strip())}</p>",
    )
    log_activity(
        action="Ticket Reopened via Feedback",
        details=f"Ticket {ticket.ticket_code} reopened via submitter feedback: {str(reason).strip()[:200]}",
        target_id=ticket.id,
        auto_commit=False,
    )
    db.session.commit()
    _notify_assignee_reopened(ticket, reason)
    return ticket


def TicketService_pause_transition(ticket, old_status, new_status, now_utc):
    """Wrapper tipis ke pola pause/resume SLA yang sudah ada."""
    from app.services.ticket_service import TicketService
    TicketService._apply_sla_pause_transition(ticket, old_status, new_status, now_utc=now_utc)


# ── Notifikasi ke assignee ─────────────────────────────────────────────────

def _notify_assignee_satisfied(ticket, rating):
    if not ticket.assigned_to_id:
        return
    try:
        from app.services.notification_service import NotificationService
        NotificationService.push(
            ticket.assigned_to_id, ticket, 'feedback_satisfied',
            'Requester Confirmed Resolution',
            f"{ticket.ticket_code}: {ticket.title} — submitter memberi rating {int(rating)}/5",
        )
        db.session.commit()
    except Exception as exc:
        logger.error("Feedback satisfied notification failed: %s", exc)


def _notify_assignee_reopened(ticket, reason):
    if not ticket.assigned_to_id:
        return
    try:
        from app.services.notification_service import NotificationService
        NotificationService.push(
            ticket.assigned_to_id, ticket, 'ticket_reopened',
            'Ticket Reopened by Requester',
            f"{ticket.ticket_code}: {ticket.title} — dibuka kembali oleh submitter",
            reason=str(reason).strip(),
        )
        db.session.commit()
    except Exception as exc:
        logger.error("Ticket reopened notification failed: %s", exc)
    try:
        from app.services.email_service import EmailService
        EmailService.send_ticket_reopened_to_assignee(ticket, reason)
    except Exception as exc:
        logger.error("Ticket reopened email failed: %s", exc)


# ── Auto-close 24 jam ──────────────────────────────────────────────────────

def auto_close_resolved_tickets(now=None):
    """Tutup tiket Resolved yang resolved_at-nya > 24 jam.

    Klaim atomik per tiket (conditional UPDATE status masih 'resolved') agar
    aman terhadap worker ganda — hanya satu yang memproses. Feedback pending
    ikut ditandai 'auto_closed'. Return jumlah tiket yang ditutup.
    """
    now_utc = _as_utc(now) or datetime.now(timezone.utc)
    cutoff = (now_utc - timedelta(hours=AUTO_CLOSE_HOURS)).replace(tzinfo=None)

    candidate_ids = [
        row[0] for row in db.session.query(Ticket.id).filter(
            db.func.lower(Ticket.status) == 'resolved',
            db.func.coalesce(Ticket.resolved_at, Ticket.updated_at) <= cutoff,
        ).all()
    ]

    closed_name = _closed_status_name()
    closed = 0
    for ticket_id in candidate_ids:
        try:
            result = db.session.execute(
                sa.update(Ticket)
                .where(Ticket.id == ticket_id)
                .where(db.func.lower(Ticket.status) == 'resolved')
                .values(status=closed_name, sla_paused_at=None,
                        updated_at=now_utc.replace(tzinfo=None))
            )
            if result.rowcount != 1:
                db.session.rollback()
                continue

            ticket = db.session.get(Ticket, ticket_id)
            mark_pending_feedback_auto_closed(ticket)
            _add_system_note(
                ticket,
                "<p><strong>Ticket auto-closed by system</strong></p>"
                f"<p>Ticket ditutup otomatis karena tidak ada respons feedback "
                f"dalam {AUTO_CLOSE_HOURS} jam setelah diselesaikan.</p>",
            )
            log_activity(
                action="Ticket Auto-Closed",
                details=f"Ticket {ticket.ticket_code} auto-closed: no feedback response "
                        f"within {AUTO_CLOSE_HOURS}h after resolved",
                target_id=ticket.id,
                auto_commit=False,
            )
            db.session.commit()
            closed += 1
        except Exception as exc:
            db.session.rollback()
            logger.error("Auto-close failed for ticket %s: %s", ticket_id, exc)

    if closed:
        logger.info("Auto-closed %s resolved ticket(s) after %sh without feedback",
                    closed, AUTO_CLOSE_HOURS)
    return closed


# ── Scheduler (pola break auto-end) ───────────────────────────────────────

def _auto_close_worker_loop(app):
    print("[FEEDBACK] Auto-close scheduler aktif (cek tiap 60 detik).")
    while True:
        try:
            with app.app_context():
                auto_close_resolved_tickets()
        except Exception as exc:
            logger.error("Feedback auto-close worker error: %s", exc)
        time.sleep(AUTO_CLOSE_CHECK_SECONDS)


def start_feedback_autoclose_scheduler(app):
    """Jalankan worker auto-close tiket Resolved (sekali per proses)."""
    if app.config.get('TESTING') or os.environ.get('DISABLE_FEEDBACK_AUTOCLOSE') == '1':
        return None
    executable = os.path.basename(sys.argv[0]).lower() if sys.argv else ''
    if 'alembic' in executable or ('flask' in executable and 'run' not in sys.argv[1:]):
        return None
    # Hindari duplikasi saat Flask debug reloader menyalakan dua proses.
    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true' and app.debug:
        return None

    from app.services.scheduler_lock import run_scheduler_singleton
    return run_scheduler_singleton(
        'feedback-autoclose', 'FeedbackAutoCloseThread',
        lambda: _auto_close_worker_loop(app),
    )
