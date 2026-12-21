from datetime import datetime, timezone
from app import db
from app.models.ticket import format_iso_date


class TicketFeedback(db.Model):
    """Feedback submitter per siklus resolve tiket.

    Satu baris 'pending' dibuat saat tiket bertransisi ke Resolved (hanya untuk
    submitter yang opt-in email). Token mentah tidak pernah disimpan — hanya
    hash SHA-256-nya — dan masa berlaku token sama dengan batas auto-close
    (24 jam sejak resolved). Reopen lalu resolve lagi menghasilkan baris baru;
    riwayat siklus sebelumnya tetap tersimpan.

    status: pending | satisfied | reopened | auto_closed
    """
    __tablename__ = 'ticket_feedback'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey('tickets.id'), nullable=False, index=True)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    token_expires_at = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), nullable=False, default='pending')
    rating = db.Column(db.Integer, nullable=True)
    comment = db.Column(db.Text, nullable=True)
    reopen_reason = db.Column(db.Text, nullable=True)
    resolved_at_snapshot = db.Column(db.DateTime, nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    ticket = db.relationship('Ticket', backref=db.backref(
        'feedbacks', lazy='select', order_by='TicketFeedback.created_at',
        cascade='all, delete-orphan'))

    def to_dict(self):
        return {
            'id': self.id,
            'ticketId': self.ticket_id,
            'status': self.status,
            'rating': self.rating,
            'comment': self.comment,
            'reopenReason': self.reopen_reason,
            'resolvedAtSnapshot': format_iso_date(self.resolved_at_snapshot),
            'submittedAt': format_iso_date(self.submitted_at),
            'createdAt': format_iso_date(self.created_at),
        }

    def __repr__(self):
        return f'<TicketFeedback {self.id} ticket={self.ticket_id} {self.status}>'
