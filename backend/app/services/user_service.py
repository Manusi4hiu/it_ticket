import re
from datetime import datetime, timezone, timedelta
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
    def _resolution_hours(resolved_at, fallback_end, taken_at, fallback_start, working_config=None):
        """Durasi penyelesaian dalam jam kerja operasional SLA (senin-jumat, skip libur).

        resolved_at naive (UTC) vs created_at/updated_at aware — samakan ke naive UTC.
        Kembalikan None bila tidak valid (None atau negatif).
        """
        from app.services.ticket_service import TicketService
        end = resolved_at or fallback_end
        start = taken_at or fallback_start
        if not end or not start:
            return None
        end = UserService._naive_utc(end)
        start = UserService._naive_utc(start)
        if end < start:
            return None
        biz_mins = TicketService.calculate_business_duration_minutes(
            start, end, working_config=working_config
        )
        return biz_mins / 60.0

    @staticmethod
    def get_users(role=None):
        query = User.query
        if role:
            query = query.filter_by(role=role)
        return query.order_by(User.full_name).all()

    @staticmethod
    def get_agents():
        """Get users who can be assigned to tickets: Staff & Administrator saja.
        Role Management TIDAK termasuk — view-only, tidak mengerjakan tiket."""
        return User.query.filter(User.role.in_(['Staff', 'Administrator'])).order_by(User.full_name).all()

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
        
        # Only admin can change role (self-demotion disallowed)
        if 'role' in data and current_user.role == 'Administrator':
            if int(current_user.id) == int(user.id) and str(data['role']) != str(user.role):
                return None, 'Tidak bisa mengubah role akun sendiri', 400
            user.role = data['role']

        # Only admin can change is_active (self-deactivation disallowed)
        if 'is_active' in data and current_user.role == 'Administrator':
            if int(current_user.id) == int(user.id) and not bool(data['is_active']):
                return None, 'Tidak bisa menonaktifkan akun sendiri', 400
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
        
        db.session.delete(user)
        db.session.commit()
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
        
        groups = UserService._status_groups()
        done_names = groups['done']
        progress_names = groups['progress']

        total_involved = user_tickets_query.count()
        resolved = user_tickets_query.filter(db.func.lower(Ticket.status) == 'resolved').count()
        closed = user_tickets_query.filter(db.func.lower(Ticket.status) == 'closed').count()
        # Grup progress dinamis dari master Status (dulu hardcode 'in-progress' hyphen
        # yang tak pernah cocok dengan "In Progress" sehingga selalu 0)
        if progress_names:
            in_progress = user_tickets_query.filter(db.func.lower(Ticket.status).in_(progress_names)).count()
        else:
            in_progress = 0

        # Rata-rata durasi penyelesaian dalam jam kerja SLA (sinkron dgn get_stats)
        done_tickets = (
            user_tickets_query.filter(db.func.lower(Ticket.status).in_(done_names)).all()
            if done_names else []
        )
        from app.services.ticket_service import _get_working_hours_config
        working_config = _get_working_hours_config() if done_tickets else None
        resolution_times = []
        for t in done_tickets:
            hours = UserService._resolution_hours(
                t.resolved_at, t.updated_at, t.taken_at, t.created_at,
                working_config=working_config
            )
            if hours is not None:
                resolution_times.append(hours)
        avg_resolution_time = sum(resolution_times) / len(resolution_times) if resolution_times else 0
        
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
            'avgResolutionTime': round(avg_resolution_time, 1),
            'slaCompliance': round(sla_compliance, 1),
            'slaBreach': breached,
            'recentTickets': [t.to_dict(include_notes=False) for t in recent_tickets]
        }

    @staticmethod
    def get_all_performance(start=None, end=None):
        """Performansi user yang bisa mengerjakan tiket: Staff/Administrator saja.

        Role Management view-only (tak bisa di-assign, tak ada di get_agents)
        sehingga dikeluarkan dari halaman Performance & ranking Staff —
        barisnya hanya akan nol dan mengotori peringkat.

        Definisi tiket yang dihitung disamakan dengan halaman Team (get_user_performance):
        assigned + collaborator, exclude kategori Development.

        Bila start/end (ISO YYYY-MM-DD) diberikan: involved = tiket DIBUAT dalam
        jendela, resolved = tiket SELESAI (resolved_at fallback updated_at) dalam
        jendela — untuk ranking periode Analytics. Tanpa jendela = all-time.
        """
        users = User.query.filter(
            User.role.in_(['Staff', 'Administrator']),
            User.is_active == True
        ).all()

        w_lo, w_hi = UserService._window_bounds(start, end)
        windowed = w_lo is not None

        def in_window(dt):
            n = UserService._naive_utc(dt)
            return n is not None and w_lo <= n <= w_hi

        from app.models.master_data import Priority
        from app.services.ticket_service import _get_working_hours_config
        groups = UserService._status_groups()
        done_names = groups['done']
        progress_names = groups['progress']
        pending_names = groups['pending']
        working_config = _get_working_hours_config()
        master_priority_names = [
            str(p.name).strip().lower()
            for p in Priority.query.order_by(Priority.level.asc(), Priority.id.asc()).all()
            if p.name and str(p.name).strip()
        ] or ['critical', 'high', 'medium', 'low']

        results = []
        for user in users:
            # Get ticket stats for this user (Assigned or Collaborator)
            # — definisi sama dengan get_user_performance (halaman Team/Profile).
            involved_tickets = Ticket.query.filter(Ticket.category != DEV_CATEGORY).filter(
                (Ticket.assigned_to_id == user.id) |
                (Ticket.collaborators.any(User.id == user.id))
            ).all()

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
            
            # SLA compliance
            breached = len([t for t in involved_tickets if t.sla_status == 'breached'])
            sla_compliance = ((total_involved - breached) / total_involved * 100) if total_involved > 0 else 100
            
            # Calculate resolution times — basis taken_at (mulai dikerjakan),
            # fallback created_at; akhir resolved_at fallback updated_at,
            # memakai jam kerja SLA (sinkron dengan TicketService.get_stats).
            resolution_times = []
            for t in resolved_tickets:
                hours = UserService._resolution_hours(
                    t.resolved_at, t.updated_at, t.taken_at, t.created_at,
                    working_config=working_config
                )
                if hours is not None:
                    resolution_times.append(hours)
            
            avg_resolution_time = sum(resolution_times) / len(resolution_times) if resolution_times else 0
            
            # Priority breakdown mengikuti nama master Priority di Settings
            priority_breakdown = {
                pname: len([t for t in resolved_tickets if (t.priority or '').strip().lower() == pname])
                for pname in master_priority_names
            }
            
            # Calculate assists (tickets where user is collaborator but NOT primary assignee)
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

    _WIB_TZ = timezone(timedelta(hours=7))
    _VALID_RESTORED_STATUSES = ('online', 'idle', 'dnd', 'offline')
    _BREAK_AUTO_END_ADVISORY_LOCK_KEY = 74829104

    @staticmethod
    def _ensure_utc(dt):
        if dt is None:
            return None
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)

    @staticmethod
    def _parse_work_end_time(work_end_time):
        """Parse 'HH:MM' work end time safely, falling back to 17:00."""
        raw = (work_end_time or '17:00').strip()
        try:
            end_h, end_m = [int(x) for x in raw.split(':')]
            if 0 <= end_h <= 23 and 0 <= end_m <= 59:
                return end_h, end_m
        except Exception:
            pass
        return 17, 0

    @classmethod
    def compute_shift_end_utc(cls, break_start_utc, work_end_time):
        """Return shift end timestamp (UTC) for the WIB calendar day when break started."""
        start_utc = cls._ensure_utc(break_start_utc)
        start_wib = start_utc.astimezone(cls._WIB_TZ)
        end_h, end_m = cls._parse_work_end_time(work_end_time)
        shift_end_wib = start_wib.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
        return shift_end_wib.astimezone(timezone.utc)

    @classmethod
    def compute_effective_break_end(cls, break_start_utc, now_utc, work_end_time, auto_end_on_shift_end=True):
        """Return clamped break end UTC timestamp (>= break_start_utc, capped at shift end if enabled)."""
        start_utc = cls._ensure_utc(break_start_utc)
        current_utc = cls._ensure_utc(now_utc) or datetime.now(timezone.utc)
        target_end = current_utc
        if auto_end_on_shift_end:
            shift_end_utc = cls.compute_shift_end_utc(start_utc, work_end_time)
            if target_end > shift_end_utc:
                target_end = shift_end_utc
        return max(start_utc, target_end)

    @classmethod
    def _restore_presence_after_break(cls, user):
        restored = getattr(user, 'break_pre_status', None) or 'online'
        if restored not in cls._VALID_RESTORED_STATUSES:
            restored = 'online'
        user.presence_status = restored
        user.is_on_break = False
        user.break_started_at = None

    @classmethod
    def finalize_break_session(cls, user, break_setting, now_utc=None, require_shift_expired=False):
        """End an active break session cleanly, handling cross-day rollover and shift-end caps.

        Returns True when the break session was finalized, False if still within shift
        (when `require_shift_expired=True`).
        """
        from app.models.master_data import BreakLog
        from app.services.notification_service import NotificationService
        import logging

        logger = logging.getLogger(__name__)
        current_utc = cls._ensure_utc(now_utc) or datetime.now(timezone.utc)
        today_wib = current_utc.astimezone(cls._WIB_TZ).date()

        # Pastikan counter harian milik hari yang benar sebelum evaluasi/akumulasi.
        if user.break_total_date != today_wib:
            user.total_break_seconds_today = 0
            user.break_total_date = today_wib

        if not user.break_started_at:
            cls._restore_presence_after_break(user)
            return True

        work_end = getattr(break_setting, 'work_end_time', None) or '17:00'
        auto_end_on_shift_end = getattr(break_setting, 'auto_end_on_shift_end', True)
        daily_limit = getattr(break_setting, 'daily_max_minutes', None) or 60

        break_start_utc = cls._ensure_utc(user.break_started_at)
        start_wib = break_start_utc.astimezone(cls._WIB_TZ)

        if require_shift_expired:
            if not auto_end_on_shift_end:
                return False
            shift_end_utc = cls.compute_shift_end_utc(break_start_utc, work_end)
            if current_utc < shift_end_utc:
                return False
            end_time = max(break_start_utc, shift_end_utc)
        else:
            end_time = cls.compute_effective_break_end(
                break_start_utc, current_utc, work_end, auto_end_on_shift_end
            )

        actual = max(0, int((end_time - break_start_utc).total_seconds()))
        same_wib_day = (start_wib.date() == today_wib)

        # Akumulasikan ke kuota HARI INI hanya jika sesi dimulai hari ini;
        # sesi lupa dimatikan dari hari kemarin masuk ke log_date tanggal mulainya.
        if same_wib_day:
            user.total_break_seconds_today = (user.total_break_seconds_today or 0) + actual

        try:
            with db.session.begin_nested():
                db.session.add(BreakLog(
                    user_id=user.id,
                    started_at=break_start_utc,
                    ended_at=end_time,
                    duration_seconds=actual,
                    log_date=start_wib.date(),
                ))
        except Exception as log_err:
            logger.error(f"Break log insert failed for user {user.id}: {log_err}")

        cls._restore_presence_after_break(user)

        if require_shift_expired:
            try:
                NotificationService.push(
                    user.id, None, 'break_ended',
                    'Sesi Break Berakhir Otomatis',
                    f"Sesi break Anda telah otomatis diakhiri karena sudah melewati jam kerja ({work_end} WIB)."
                )
            except Exception as notif_err:
                logger.warning(f"Failed to send break_ended notification to user {user.id}: {notif_err}")

        if same_wib_day and (user.total_break_seconds_today or 0) > daily_limit * 60:
            try:
                admins = User.query.filter(
                    User.role == 'Administrator', User.id != user.id
                ).all()
                total_today_min = int(user.total_break_seconds_today or 0) // 60
                for admin in admins:
                    NotificationService.push(
                        admin.id, None, 'break_overtime',
                        'Break Melebihi Batas Harian',
                        f"{user.full_name} break melebihi kuota harian: total hari ini {total_today_min} mnt (kuota harian {daily_limit} mnt)."
                    )
            except Exception as admin_notif_err:
                logger.warning(f"Failed to send break_overtime notification for user {user.id}: {admin_notif_err}")

        return True

    @staticmethod
    def auto_end_expired_breaks(now_utc=None):
        """Otomatis mengakhiri sesi break yang melebihi batas jam kerja (default 17:00 WIB).

        Mencegah kesalahan lupa mematikan break saat pulang kantor sehingga
        break tidak terus berjalan semalaman atau ke hari berikutnya.
        """
        from app.services.master_data_service import MasterDataService
        import logging

        logger = logging.getLogger(__name__)
        setting = MasterDataService.get_break_setting()
        if not getattr(setting, 'auto_end_on_shift_end', True):
            return 0

        lock_conn = None
        if db.engine.dialect.name == 'postgresql':
            lock_conn = db.engine.connect().execution_options(isolation_level='AUTOCOMMIT')
            acquired = lock_conn.execute(
                db.text('SELECT pg_try_advisory_lock(:key)'),
                {'key': UserService._BREAK_AUTO_END_ADVISORY_LOCK_KEY},
            ).scalar()
            if not acquired:
                lock_conn.close()
                return 0

        try:
            query = User.query.filter_by(is_on_break=True)
            if db.engine.dialect.name == 'postgresql':
                query = query.with_for_update(skip_locked=True)
            active_break_users = query.all()
            if not active_break_users:
                return 0

            current_utc = UserService._ensure_utc(now_utc) or datetime.now(timezone.utc)
            ended_count = 0
            for user in active_break_users:
                if UserService.finalize_break_session(
                    user, setting, now_utc=current_utc, require_shift_expired=True
                ):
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
        finally:
            if lock_conn is not None:
                try:
                    lock_conn.execute(
                        db.text('SELECT pg_advisory_unlock(:key)'),
                        {'key': UserService._BREAK_AUTO_END_ADVISORY_LOCK_KEY},
                    )
                except Exception:
                    pass
                finally:
                    lock_conn.close()
