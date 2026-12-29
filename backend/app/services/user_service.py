import re
from app import db
from app.models.user import User
from app.models.ticket import Ticket
from app.constants import DEV_CATEGORY
from sqlalchemy import or_

class UserService:
    @staticmethod
    def _status_groups():
        """Kelompok nama status (lowercase) dari master Status.filter_group.

        Sinkron dengan TicketService.get_stats: dinamis mengikuti master data,
        fallback infer dari nama. Mengembalikan dict grup -> list nama.
        """
        from app.models.master_data import Status
        from app.services.master_data_service import _infer_filter_group
        groups = {'new': [], 'progress': [], 'done': [], 'pending': []}
        for s in Status.query.all():
            group = s.filter_group or _infer_filter_group(s.name, s.is_default)
            groups.setdefault(group, groups['progress']).append(s.name.lower())
        return groups

    @staticmethod
    def _resolution_hours(resolved_at, fallback_end, taken_at, fallback_start):
        """Durasi penyelesaian (jam) dengan normalisasi timezone.

        resolved_at naive (UTC) vs created_at/updated_at aware — samakan ke naive UTC.
        Kembalikan None bila tidak valid (None atau negatif).
        """
        from datetime import timezone
        end = resolved_at or fallback_end
        start = taken_at or fallback_start
        if not end or not start:
            return None
        if getattr(end, 'tzinfo', None) is not None:
            end = end.astimezone(timezone.utc).replace(tzinfo=None)
        if getattr(start, 'tzinfo', None) is not None:
            start = start.astimezone(timezone.utc).replace(tzinfo=None)
        diff = (end - start).total_seconds() / 3600
        return diff if diff >= 0 else None

    @staticmethod
    def get_users(role=None):
        query = User.query
        if role:
            query = query.filter_by(role=role)
        return query.order_by(User.full_name).all()

    @staticmethod
    def get_agents(team_id=None):
        """Get users who can be assigned to tickets: Staff & Administrator saja.
        Role Management TIDAK termasuk — view-only, tidak mengerjakan tiket.
        Bila team_id diberikan, hanya anggota team tsb."""
        query = User.query.filter(User.role.in_(['Staff', 'Administrator']))
        if team_id is not None:
            from app.models.team import user_teams
            query = query.join(user_teams, user_teams.c.user_id == User.id)\
                .filter(user_teams.c.team_id == team_id)
        return query.order_by(User.full_name).all()

    @staticmethod
    def get_user_by_id(user_id):
        return User.query.get(user_id)

    @staticmethod
    def _normalize_phone(raw_phone):
        """Normalisasi dan validasi nomor telepon (opsional, max 50 karakter sesuai kolom DB)."""
        if raw_phone is None:
            return None, None
        if not isinstance(raw_phone, str):
            return None, 'Format nomor telepon tidak valid'
        clean_phone = raw_phone.strip()
        if not clean_phone:
            return None, None
        if len(clean_phone) > 50:
            return None, 'Nomor telepon maksimal 50 karakter'
        if not re.match(r'^[\d\s+\-()]{6,20}$', clean_phone) or not re.search(r'\d', clean_phone):
            return None, 'Format nomor telepon tidak valid (6-20 karakter angka, +, spasi, -, ())'
        return clean_phone, None

    @staticmethod
    def create_user(data):
        username = str(data.get('username') or '').strip()
        full_name = str(data.get('full_name') or '').strip()
        password = data.get('password') or ''
        email = str(data.get('email') or '').strip() or None

        if not username or not full_name or not password:
            return None, 'Username, full_name, dan password tidak boleh kosong'

        clean_phone, phone_error = UserService._normalize_phone(data.get('phone'))
        if phone_error:
            return None, phone_error

        # Check if email or username already exists
        if email:
            existing_email = User.query.filter_by(email=email).first()
            if existing_email:
                return None, 'Email sudah terdaftar'
            
        existing_username = User.query.filter_by(username=username).first()
        if existing_username:
            return None, 'Username sudah terdaftar'
        
        user = User(
            email=email,
            username=username,
            full_name=full_name,
            role=data['role'],
            department=data.get('department'),
            phone=clean_phone,
            avatar_url=data.get('avatar_url')
        )
        user.set_password(password)
        # Team membership (many-to-many). teamIds = list of team id.
        from app.models.team import Team
        team_ids = data.get('teamIds') or data.get('team_id')
        if isinstance(team_ids, list):
            teams = Team.query.filter(Team.id.in_(team_ids)).all()
            user.teams = teams
        elif team_ids:
            t = Team.query.get(int(team_ids))
            if t:
                user.teams = [t]
        
        db.session.add(user)
        db.session.commit()
        return user, None

    @staticmethod
    def update_user(user_id, data, current_user):
        # Convert user_id to int if it's a string
        try:
            user_id = int(user_id)
        except (ValueError, TypeError):
            pass

        # Users can only update themselves, admins can update anyone
        if current_user.id != user_id and current_user.role != 'Administrator':
            return None, 'Unauthorized', 403
        
        user = User.query.get(user_id)
        if not user:
            return None, 'User tidak ditemukan', 404
        
        # Update fields if provided
        if 'full_name' in data and data['full_name']:
            clean_full_name = str(data['full_name']).strip()
            if clean_full_name:
                user.full_name = clean_full_name
        if 'username' in data and data['username']:
            new_username = str(data['username']).strip()
            if new_username and new_username != user.username:
                existing_user = User.query.filter_by(username=new_username).first()
                if existing_user:
                    return None, 'Username sudah digunakan', 409
                user.username = new_username
        if 'email' in data:
            clean_email = (str(data['email']).strip() if data['email'] is not None else '') or None
            # Check uniqueness if email is being changed
            if clean_email and clean_email != user.email:
                existing_email = User.query.filter_by(email=clean_email).first()
                if existing_email:
                    return None, 'Email sudah terdaftar', 409
            user.email = clean_email
        if 'department' in data:
            user.department = data['department']
        if 'phone' in data:
            clean_phone, phone_error = UserService._normalize_phone(data['phone'])
            if phone_error:
                return None, phone_error, 400
            user.phone = clean_phone
        if 'avatar_url' in data:
            user.avatar_url = data['avatar_url']
        
        # Only admin can change role
        if 'role' in data and current_user.role == 'Administrator':
            user.role = data['role']

        # Team membership (admin only)
        if 'teamIds' in data and current_user.role == 'Administrator':
            from app.models.team import Team
            team_ids = data.get('teamIds')
            if isinstance(team_ids, list):
                user.teams = Team.query.filter(Team.id.in_([int(x) for x in team_ids])).all()
            elif team_ids is None:
                user.teams = []
        
        # Only admin can change is_active
        if 'is_active' in data and current_user.role == 'Administrator':
            user.is_active = bool(data['is_active'])
        
        # Password change
        if data.get('password'):
            user.set_password(data['password'])
        
        db.session.commit()
        return user, None, 200

    @staticmethod
    def delete_user(user_id, current_user):
        try:
            user_id = int(user_id)
        except (ValueError, TypeError):
            pass

        if not current_user or current_user.role != 'Administrator':
            return False, 'Unauthorized. Admin only.', 403

        if current_user.id == user_id:
            return False, 'Tidak bisa menghapus akun sendiri', 400

        user = User.query.get(user_id)
        if not user:
            return False, 'User tidak ditemukan', 404

        # Riwayat kerja: semua FK ke users adalah NO ACTION, jadi hapus
        # langsung selalu IntegrityError 500. User yang punya jejak kerja
        # (tiket ditangani, catatan, log sistem, log break) TIDAK boleh
        # dihapus permanen — tolak 409 dan arahkan menonaktifkan akun.
        from app.models.ticket import TicketNote
        from app.models.system_log import SystemLog
        from app.models.master_data import BreakLog

        history = [
            (Ticket.query.filter_by(assigned_to_id=user.id).count(), 'tiket'),
            (TicketNote.query.filter_by(author_id=user.id).count(), 'catatan tiket'),
            (SystemLog.query.filter_by(user_id=user.id).count(), 'log sistem'),
            (BreakLog.query.filter_by(user_id=user.id).count(), 'log break'),
        ]
        parts = [f'{count} {label}' for count, label in history if count > 0]
        if parts:
            summary = parts[0] if len(parts) == 1 else ', '.join(parts[:-1]) + ' dan ' + parts[-1]
            return False, (
                f'User memiliki {summary}, tidak bisa dihapus agar riwayat '
                f'tetap utuh. Nonaktifkan saja akunnya.'
            ), 409

        # User tanpa riwayat: bersihkan relasi ringan dulu (semuanya FK
        # NO ACTION ke users) lalu hapus — satu transaksi, gagal di tengah
        # berarti rollback penuh, tidak ada penghapusan setengah.
        from app.models.team import user_teams
        from app.models.ticket import ticket_collaborators
        from app.models.notification import Notification
        from app.models.push_subscription import PushSubscription
        from sqlalchemy.exc import IntegrityError

        try:
            db.session.execute(user_teams.delete().where(user_teams.c.user_id == user.id))
            db.session.execute(
                ticket_collaborators.delete().where(ticket_collaborators.c.user_id == user.id)
            )
            Notification.query.filter_by(user_id=user.id).delete(synchronize_session=False)
            PushSubscription.query.filter_by(user_id=user.id).delete(synchronize_session=False)

            # Catat audit penghapusan dalam transaksi yang sama (seperti
            # delete_ticket) — pelakunya admin, targetnya user yang dihapus.
            from app.utils.logging import log_activity
            log_activity(
                action="User Deleted",
                details=f"User {user.full_name} ({user.username}) dihapus permanen",
                user_id=current_user.id,
                target_id=user.id,
                metadata={
                    'username': user.username,
                    'full_name': user.full_name,
                    'role': user.role,
                },
                auto_commit=False,
            )

            db.session.delete(user)
            db.session.commit()
        except IntegrityError:
            # Ada relasi lain yang luput / riwayat baru tercatat di antara
            # cek dan commit — tetap tolak dengan JSON 409, bukan 500.
            db.session.rollback()
            return False, (
                'User tidak bisa dihapus karena masih terkait data lain. '
                'Nonaktifkan saja akunnya.'
            ), 409
        except Exception:
            # Biarkan error tak terduga naik ke handler global yang membalas
            # JSON 500 — rollback dulu agar sesi tidak membawa transaksi kotor.
            db.session.rollback()
            raise
        return True, 'User berhasil dihapus', 200

    @staticmethod
    def toggle_active(user_id, current_user):
        """Toggle is_active status of a user (admin only)"""
        try:
            user_id = int(user_id)
        except (ValueError, TypeError):
            pass

        if not current_user or current_user.role != 'Administrator':
            return None, 'Unauthorized. Admin only.', 403

        if current_user.id == user_id:
            return None, 'Tidak bisa mengubah status akun sendiri', 400

        user = User.query.get(user_id)
        if not user:
            return None, 'User tidak ditemukan', 404

        user.is_active = not user.is_active
        db.session.commit()
        status_label = 'diaktifkan' if user.is_active else 'dinonaktifkan'
        return user, f'User berhasil {status_label}', 200

    @staticmethod
    def _window_bounds(start, end):
        """Batas jendela start/end (ISO YYYY-MM-DD) sebagai naive UTC.

        Mengembalikan (mulai, akhir) atau (None, None) bila tak valid —
        pemanggil memperlakukan itu sebagai tanpa jendela (all-time).
        """
        from datetime import datetime, timezone
        from app.services.ticket_service import _report_tz
        if not start and not end:
            return None, None
        try:
            today = datetime.now(timezone.utc).date()
            start_d = datetime.strptime(start, '%Y-%m-%d').date() if start else today
            end_d = datetime.strptime(end, '%Y-%m-%d').date() if end else today
        except (TypeError, ValueError):
            return None, None
        if end_d < start_d:
            return None, None
        report_tz = _report_tz()
        lo = datetime.combine(start_d, datetime.min.time()).replace(tzinfo=report_tz).astimezone(timezone.utc).replace(tzinfo=None)
        hi = datetime.combine(end_d, datetime.max.time()).replace(tzinfo=report_tz).astimezone(timezone.utc).replace(tzinfo=None)
        return lo, hi

    @staticmethod
    def _naive_utc(dt):
        """Samakan datetime aware/naive campuran ke naive UTC untuk perbandingan."""
        from datetime import timezone
        if dt is None:
            return None
        if getattr(dt, 'tzinfo', None) is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt

    @staticmethod
    def get_user_performance(user_id):
        user = User.query.get(user_id)
        if not user:
            return None
        
        # Get ticket stats for this user (Assigned or Collaborator)
        user_tickets_query = Ticket.query.filter(Ticket.category != DEV_CATEGORY).filter(
            (Ticket.assigned_to_id == user_id) | 
            (Ticket.collaborators.any(User.id == user_id))
        )
        
        total_involved = user_tickets_query.count()
        resolved = user_tickets_query.filter(db.func.lower(Ticket.status) == 'resolved').count()
        closed = user_tickets_query.filter(db.func.lower(Ticket.status) == 'closed').count()
        # Grup progress dinamis dari master Status (dulu hardcode 'in-progress' hyphen
        # yang tak pernah cocok dengan "In Progress" sehingga selalu 0)
        progress_names = UserService._status_groups()['progress']
        if progress_names:
            in_progress = user_tickets_query.filter(db.func.lower(Ticket.status).in_(progress_names)).count()
        else:
            in_progress = 0
        
        # SLA compliance
        breached = user_tickets_query.filter(Ticket.sla_status == 'breached').count()
        sla_compliance = ((total_involved - breached) / total_involved * 100) if total_involved > 0 else 100
        
        # Recent tickets
        recent_tickets = user_tickets_query\
            .order_by(Ticket.updated_at.desc())\
            .limit(5)\
            .all()
        
        # Calculate assists
        assists_count = user_tickets_query.filter(Ticket.assigned_to_id != user_id).count()
        
        return {
            'user': user.to_dict(),
            'totalAssigned': total_involved,
            'totalAssists': assists_count,
            'resolved': resolved,
            'closed': closed,
            'inProgress': in_progress,
            'slaCompliance': round(sla_compliance, 1),
            'slaBreach': breached,
            'recentTickets': [t.to_dict(include_notes=False) for t in recent_tickets]
        }

    @staticmethod
    def get_all_performance(start=None, end=None, team_id=None):
        """Performansi user yang bisa mengerjakan tiket: Staff/Administrator saja.

        Role Management view-only (tak bisa di-assign, tak ada di get_agents)
        sehingga dikeluarkan dari halaman Performance & ranking Staff —
        barisnya hanya akan nol dan mengotori peringkat.

        Definisi tiket yang dihitung disamakan dengan halaman Team (get_user_performance):
        assigned + collaborator, exclude kategori Development.

        Bila start/end (ISO YYYY-MM-DD) diberikan: involved = tiket DIBUAT dalam
        jendela, resolved = tiket SELESAI (resolved_at fallback updated_at) dalam
        jendela — untuk ranking periode Analytics. Tanpa jendela = all-time.

        Implementasi: satu query kolom tiket + satu query pasangan
        collaborator untuk semua staff sekaligus (dulu query per staff yang
        memuat seluruh tiketnya sebagai objek penuh). Angka hasil identik.
        """
        user_query = User.query.filter(
            User.role.in_(['Staff', 'Administrator']),
            User.is_active == True
        )
        if team_id is not None:
            from app.models.team import Team
            user_query = user_query.filter(User.teams.any(Team.id == team_id))
        users = user_query.all()
        if not users:
            return []

        w_lo, w_hi = UserService._window_bounds(start, end)
        windowed = w_lo is not None

        def in_window(dt):
            n = UserService._naive_utc(dt)
            return n is not None and w_lo <= n <= w_hi

        # Definisi status dinamis dari master Status.filter_group — sekali saja.
        groups = UserService._status_groups()
        done_names = set(groups['done'])
        progress_names = set(groups['progress'])
        pending_names = set(groups['pending'])

        # Semua tiket dalam scope, kolom yang dibutuhkan saja.
        t_query = Ticket.query.filter(Ticket.category != DEV_CATEGORY)
        if team_id is not None:
            t_query = t_query.filter(Ticket.team_id == team_id)
        ticket_rows = t_query.with_entities(
            Ticket.id, Ticket.assigned_to_id, Ticket.status, Ticket.priority,
            Ticket.sla_status, Ticket.created_at, Ticket.resolved_at,
            Ticket.updated_at, Ticket.taken_at,
        ).all()
        tickets_by_id = {row.id: row for row in ticket_rows}

        # Keterlibatan per user: assignee + collaborator.
        involved_ids = {user.id: set() for user in users}
        for row in ticket_rows:
            if row.assigned_to_id in involved_ids:
                involved_ids[row.assigned_to_id].add(row.id)
        from app.models.ticket import ticket_collaborators
        collab_rows = db.session.query(
            ticket_collaborators.c.ticket_id, ticket_collaborators.c.user_id
        ).filter(
            ticket_collaborators.c.ticket_id.in_(list(tickets_by_id.keys())),
            ticket_collaborators.c.user_id.in_(list(involved_ids.keys())),
        ).all() if tickets_by_id else []
        for ticket_id, user_id in collab_rows:
            involved_ids[user_id].add(ticket_id)

        results = []
        for user in users:
            involved_tickets = [tickets_by_id[tid] for tid in involved_ids[user.id]]
            if windowed:
                involved_tickets = [t for t in involved_tickets if in_window(t.created_at)]

            total_involved = len(involved_tickets)

            if windowed:
                resolved_tickets = [
                    t for t in involved_tickets
                    if t.status.lower() in done_names and in_window(t.resolved_at or t.updated_at)
                ]
            else:
                resolved_tickets = [t for t in involved_tickets if t.status.lower() in done_names]
            resolved_count = len(resolved_tickets)

            in_progress = len([t for t in involved_tickets if t.status.lower() in progress_names])
            pending = len([t for t in involved_tickets if t.status.lower() in pending_names])

            breached = len([t for t in involved_tickets if t.sla_status == 'breached'])
            sla_compliance = ((total_involved - breached) / total_involved * 100) if total_involved > 0 else 100

            resolution_times = []
            for t in resolved_tickets:
                hours = UserService._resolution_hours(t.resolved_at, t.updated_at, t.taken_at, t.created_at)
                if hours is not None:
                    resolution_times.append(hours)
            avg_resolution_time = sum(resolution_times) / len(resolution_times) if resolution_times else 0

            priority_breakdown = {
                'critical': len([t for t in resolved_tickets if t.priority.lower() == 'critical']),
                'high': len([t for t in resolved_tickets if t.priority.lower() == 'high']),
                'medium': len([t for t in resolved_tickets if t.priority.lower() == 'medium']),
                'low': len([t for t in resolved_tickets if t.priority.lower() == 'low']),
            }

            assists_count = len([t for t in involved_tickets if t.assigned_to_id != user.id])

            results.append({
                'id': user.id,
                'name': user.full_name,
                'username': user.username,
                'email': user.email,
                'totalAssigned': total_involved,
                'totalAssists': assists_count,
                'resolved': resolved_count,
                'inProgress': in_progress,
                'pending': pending,
                'avgResolutionTime': round(avg_resolution_time, 1),
                'slaCompliance': round(sla_compliance, 1),
                'priorityBreakdown': priority_breakdown
            })

        return results

    @staticmethod
    def auto_end_expired_breaks():
        """Otomatis mengakhiri sesi break yang melebihi batas jam kerja (default 17:00 WIB).
        
        Mencegah kesalahan lupa mematikan break saat pulang kantor sehingga
        break tidak terus berjalan semalaman atau ke hari berikutnya.
        """
        from datetime import datetime, timezone, timedelta
        from app.models.master_data import BreakSetting, BreakLog
        from app.services.master_data_service import MasterDataService
        from app.services.notification_service import NotificationService
        import logging

        logger = logging.getLogger(__name__)

        setting = MasterDataService.get_break_setting()
        if not getattr(setting, 'auto_end_on_shift_end', True):
            return 0

        wib_tz = timezone(timedelta(hours=7))
        now_utc = datetime.now(timezone.utc)
        now_wib = now_utc.astimezone(wib_tz)

        work_end = setting.work_end_time or "17:00"
        try:
            end_h, end_m = [int(x) for x in work_end.split(':')]
        except Exception as parse_err:
            logger.warning(f"Failed to parse work_end_time '{work_end}': {parse_err}, fallback to 17:00")
            end_h, end_m = 17, 0

        active_break_users = User.query.filter_by(is_on_break=True).all()
        ended_count = 0

        for user in active_break_users:
            if not user.break_started_at:
                user.is_on_break = False
                user.presence_status = 'online'
                ended_count += 1
                continue

            break_start_utc = user.break_started_at
            if break_start_utc.tzinfo is None:
                break_start_utc = break_start_utc.replace(tzinfo=timezone.utc)
            start_wib = break_start_utc.astimezone(wib_tz)

            shift_end_wib = start_wib.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
            shift_end_utc = shift_end_wib.astimezone(timezone.utc)

            # Jika sekarang sudah mencapai atau melewati waktu shift end
            if now_utc >= shift_end_utc:
                ended_at_utc = shift_end_utc
                duration = max(0, int((ended_at_utc - break_start_utc).total_seconds()))

                try:
                    with db.session.begin_nested():
                        db.session.add(BreakLog(
                            user_id=user.id,
                            started_at=break_start_utc,
                            ended_at=ended_at_utc,
                            duration_seconds=duration,
                            log_date=start_wib.date(),
                        ))
                except Exception as log_err:
                    logger.error(f"Auto-end break log insert failed for user {user.id}: {log_err}")

                if start_wib.date() == now_wib.date():
                    user.total_break_seconds_today = (user.total_break_seconds_today or 0) + duration
                    user.break_total_date = now_wib.date()

                restored = getattr(user, 'break_pre_status', None) or 'online'
                if restored not in ('online', 'idle', 'dnd', 'offline'):
                    restored = 'online'
                user.presence_status = restored
                user.is_on_break = False
                user.break_started_at = None

                # Notifikasi ke user bersangkutan
                try:
                    NotificationService.push(
                        user.id, None, 'break_ended',
                        'Sesi Break Berakhir Otomatis',
                        f"Sesi break Anda telah otomatis diakhiri karena sudah melewati jam kerja ({work_end} WIB)."
                    )
                except Exception as notif_err:
                    logger.warning(f"Failed to send break_ended notification to user {user.id}: {notif_err}")

                # Jika total akumulasi hari ini melebihi kuota harian, kirim notifikasi ke admin
                daily_limit = setting.daily_max_minutes or 20
                if (user.total_break_seconds_today or 0) > daily_limit * 60:
                    try:
                        admins = User.query.filter(User.role == 'Administrator', User.id != user.id).all()
                        total_today_min = int(user.total_break_seconds_today or 0) // 60
                        for admin in admins:
                            NotificationService.push(
                                admin.id, None, 'break_overtime',
                                'Break Melebihi Batas Harian',
                                f"{user.full_name} break melebihi kuota harian: total hari ini {total_today_min} mnt (kuota harian {daily_limit} mnt)."
                            )
                    except Exception as admin_notif_err:
                        logger.warning(f"Failed to send break_overtime notification for user {user.id}: {admin_notif_err}")

                ended_count += 1

        if ended_count > 0:
            try:
                db.session.commit()
                logger.info(f"Auto-ended {ended_count} expired breaks")
            except Exception as commit_err:
                logger.error(f"Failed to commit auto-end breaks: {commit_err}")
                db.session.rollback()
                return 0

        return ended_count
