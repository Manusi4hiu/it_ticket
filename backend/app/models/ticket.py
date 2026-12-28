from datetime import datetime, timezone
import uuid
from app import db

def format_iso_date(dt):
    if not dt:
        return None
    iso_str = dt.isoformat()
    if iso_str.endswith('+00:00'):
        return iso_str[:-6] + 'Z'
    if '+' not in iso_str.split('T')[-1] and '-' not in iso_str.split('T')[-1]:
        return iso_str + 'Z'
    return iso_str

# Association table for ticket collaborators (many-to-many)
ticket_collaborators = db.Table(
    'ticket_collaborators',
    db.Column('ticket_id', db.Integer, db.ForeignKey('tickets.id'), primary_key=True),
    db.Column('user_id', db.Integer, db.ForeignKey('users.id'), primary_key=True)
)


class Ticket(db.Model):
    """Ticket model for IT support tickets"""
    __tablename__ = 'tickets'
    
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    ticket_code = db.Column(db.String(20), unique=True, nullable=False, index=True)
    code_counter = db.Column(db.Integer, nullable=False, default=1)
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(50), nullable=False, default='New', index=True)
    priority = db.Column(db.String(20), nullable=False, default='medium', index=True)  # free string, divalidasi ke master priorities aktif
    category = db.Column(db.String(50), nullable=False, index=True)  # Hardware, Software, Network, Other
    output = db.Column(db.String(50), nullable=True)  # Nama Output dari master outputs (diisi requester via form submit)
    image_url = db.Column(db.Text, nullable=True)
    idempotency_key = db.Column(db.String(36), unique=True, nullable=True)

    # Team pemilik ticket (workspace/board tujuan request). Penanda pemisah
    # ticket masuk: IT vs Design (COC). BUKAN department submitter.
    team_id = db.Column(db.Integer, db.ForeignKey('teams.id'), nullable=True, index=True)
    team = db.relationship('Team', backref=db.backref('tickets', lazy='dynamic'))
    
    # Submitter info
    submitter_name = db.Column(db.String(255), nullable=False)
    submitter_email = db.Column(db.String(255), nullable=True)
    submitter_phone = db.Column(db.String(50), nullable=True)
    submitter_department = db.Column(db.String(100), nullable=True)
    receive_updates = db.Column(db.Boolean, default=False)
    
    # Assignment
    assigned_to_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    assigned_user = db.relationship('User', back_populates='assigned_tickets', foreign_keys=[assigned_to_id])
    
    # Collaborators (many-to-many)
    collaborators = db.relationship('User', secondary=ticket_collaborators,
                                    backref=db.backref('collaborated_tickets', lazy='dynamic'))
    
    # SLA
    sla_deadline = db.Column(db.DateTime, nullable=True)
    sla_status = db.Column(db.String(20), default='good')  # good, warning, breached
    sla_paused_at = db.Column(db.DateTime, nullable=True)
    taken_at = db.Column(db.DateTime, nullable=True)  # Timestamp ketika ticket pertama kali di-assign/diambil
    transferred_at = db.Column(db.DateTime, nullable=True)  # Timestamp terakhir tiket di-OPER ke assignee saat ini
    response_deadline = db.Column(db.DateTime, nullable=True)
    first_responded_at = db.Column(db.DateTime, nullable=True)
    response_sla_status = db.Column(db.String(20), default='good')  # good, breached
    
    # Resolution
    resolution_summary = db.Column(db.Text, nullable=True)
    resolution_image_url = db.Column(db.Text, nullable=True)
    resolved_at = db.Column(db.DateTime, nullable=True, index=True)
    
    # Timestamps
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    
    # Notes and Notifications relationship
    notes = db.relationship('TicketNote', back_populates='ticket', cascade='all, delete-orphan', order_by='TicketNote.created_at')
    notifications = db.relationship('Notification', backref='ticket', cascade='all, delete-orphan')

    def to_dict(self, include_notes=True):
        """Convert ticket to dictionary"""
        data = {
            'id': self.id,
            'ticketCode': self.ticket_code,
            'title': self.title,
            'description': self.description,
            'status': self.status,
            'priority': self.priority,
            'category': self.category,
            'output': self.output,
            'teamId': self.team_id,
            'teamCode': self.team.code if self.team else None,
            'teamName': self.team.name if self.team else None,
            'submitterName': self.submitter_name,
            'submitterEmail': self.submitter_email,
            'submitterPhone': self.submitter_phone,
            'submitterDepartment': self.submitter_department,
            'receiveUpdates': self.receive_updates,
            'imageUrl': self.image_url,
            'assignedTo': self.assigned_user.full_name if self.assigned_user else None,
            'assignedToId': self.assigned_to_id,
            'collaborators': [u.full_name for u in self.collaborators],
            'collaboratorIds': [u.id for u in self.collaborators],
            'slaDeadline': format_iso_date(self.sla_deadline),
            'slaStatus': self.sla_status,
            'slaPausedAt': format_iso_date(self.sla_paused_at),
            'takenAt': format_iso_date(self.taken_at),
            'transferredAt': format_iso_date(self.transferred_at),
            'responseDeadline': format_iso_date(self.response_deadline),
            'firstRespondedAt': format_iso_date(self.first_responded_at),
            'responseSlaStatus': self.response_sla_status or 'good',
            'resolutionSummary': self.resolution_summary,
            'resolutionImageUrl': self.resolution_image_url,
            'resolvedAt': format_iso_date(self.resolved_at),
            'createdAt': format_iso_date(self.created_at),
            'updatedAt': format_iso_date(self.updated_at),
        }
        
        if include_notes:
            data['notes'] = [note.to_dict() for note in self.notes]
        
        return data
    
    def __repr__(self):
        return f'<Ticket {self.id}>'


class TicketNote(db.Model):
    """TicketNote model for ticket notes/comments"""
    __tablename__ = 'ticket_notes'
    
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey('tickets.id'), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    image_url = db.Column(db.Text, nullable=True)
    is_internal = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    
    # Relationships
    ticket = db.relationship('Ticket', back_populates='notes')
    author = db.relationship('User', back_populates='notes', foreign_keys=[author_id])
    
    def to_dict(self):
        """Convert note to dictionary"""
        return {
            'id': self.id,
            'ticketId': self.ticket_id,
            'content': self.content,
            'author': self.author.full_name if self.author else 'Unknown',
            'authorId': self.author_id,
            'imageUrl': self.image_url,
            'isInternal': self.is_internal,
            'createdAt': format_iso_date(self.created_at),
        }
    
    def __repr__(self):
        return f'<TicketNote {self.id}>'
