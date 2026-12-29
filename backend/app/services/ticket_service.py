from app import db
from app.models.ticket import Ticket, TicketNote
from app.models.user import User
from app.models.master_data import Department, Status, Priority, Category, Output, SLAPolicy, BreakSetting, Holiday
from app.models.team import Team
from app.utils.logging import log_activity
from app.utils.security import sanitize_html, NOTE_ALLOWED_TAGS
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from flask import current_app, has_app_context
from app.constants import DEV_CATEGORY, TEAM_COC_CODE

def _report_tz():
    """Zona waktu pelaporan (batas hari grafik/analytics).
    
    Hardcode WIB (UTC+7) karena time server berbeda dengan timezone user.
    Consistency lebih penting daripada flexibility untuk multi-timezone.
    """
    return timezone(timedelta(hours=7))


def _is_working_day(d, holidays_set, recurring_holidays_set):
    """Check if date d is an operational working day (Mon-Fri and not a holiday)."""
    if d.weekday() >= 5:  # Saturday=5, Sunday=6
        return False
    if d in holidays_set:
        return False
    if (d.month, d.day) in recurring_holidays_set:
        return False
    return True


_working_hours_cache = {'value': None, 'expires': 0.0}


def _get_working_hours_config():
    """Retrieve operational working hours and registered holidays.

    Returns:
        start_h, start_m, end_h, end_m, holidays_set, recurring_holidays_set

    Di-cache per proses maksimal 60 detik: fungsi ini dipanggil untuk SETIAP
    tiket saat menghitung rata-rata waktu resolusi di get_stats, dan tanpa
    cache tiap panggilan menembak 2 query (BreakSetting + seluruh Holiday)
    — ±820 tiket selesai = ±1.640 query, halaman Performance/Analytics
    menelan ±2 detik hanya untuk satu angka. Perubahan jam kerja/hari libur
    berlaku maksimal 60 detik kemudian di tiap worker.
    """
    import time as _time
    now = _time.monotonic()
    cached = _working_hours_cache['value']
    if cached is not None and now < _working_hours_cache['expires']:
        return cached
    value = _load_working_hours_config()
    _working_hours_cache['value'] = value
    _working_hours_cache['expires'] = now + 60
    return value


def _load_working_hours_config():
    start_h, start_m = 8, 0
    end_h, end_m = 17, 0
    try:
        bs = BreakSetting.query.first()
        if bs:
            if bs.work_start_time and ':' in bs.work_start_time:
                parts = bs.work_start_time.split(':')
                start_h, start_m = int(parts[0]), int(parts[1])
            if bs.work_end_time and ':' in bs.work_end_time:
                parts = bs.work_end_time.split(':')
                end_h, end_m = int(parts[0]), int(parts[1])
    except Exception as e:
        print(f"Error loading break setting for SLA: {e}")

    holidays_set = set()
    recurring_holidays_set = set()
    try:
        for h in Holiday.query.filter(Holiday.is_active != False).all():
            if h.is_recurring:
                recurring_holidays_set.add((h.holiday_date.month, h.holiday_date.day))
            else:
                holidays_set.add(h.holiday_date)
    except Exception as e:
        print(f"Error loading holidays for SLA: {e}")

    return start_h, start_m, end_h, end_m, holidays_set, recurring_holidays_set


def _parse_window_bounds(start, end, days, tz):
    """Parse jendela eksplisit start/end (ISO YYYY-MM-DD, maks 366 hari).

    Returns (window_start_utc, window_end_utc, window_ok, start_d, end_d, today).
    Format salah -> window_ok False, jendela diabaikan (perilaku lama).
    """
    now_tz = datetime.now(timezone.utc).astimezone(tz)
    today = now_tz.date()
    window_start_utc = window_end_utc = None
    start_d = end_d = None
    window_ok = False
    if start or end:
        try:
            start_d = datetime.strptime(start, '%Y-%m-%d').date() if start else today - timedelta(days=max(1, days) - 1)
            end_d = datetime.strptime(end, '%Y-%m-%d').date() if end else today
            window_ok = True
        except (TypeError, ValueError):
            start_d = end_d = None
        if window_ok:
            window_start_utc = datetime.combine(start_d, datetime.min.time()).replace(tzinfo=tz).astimezone(timezone.utc)
            window_end_utc = datetime.combine(end_d, datetime.max.time()).replace(tzinfo=tz).astimezone(timezone.utc)
    return window_start_utc, window_end_utc, window_ok, start_d, end_d, today


def _apply_window(query, window_ok, window_start_utc, window_end_utc):
    """Batasi query ke kohort jendela bila window_ok.

    Rentang kosong (start > end) otomatis nol baris — jujur untuk periode
    future, bukan fallback all-time.
    """
    if window_ok:
        query = query.filter(Ticket.created_at >= window_start_utc, Ticket.created_at <= window_end_utc)
    return query


def _calculate_cohort_kpi(base_query, window_ok, window_start_utc, window_end_utc, done_status_names):
    """Kartu Total/Open/Resolved untuk jendela periode.

    - Total/Open: kohort tiket yang DIBUAT dalam jendela (Open = kohort yang
      statusnya masih belum done).
    - Resolved: tiket yang DISELESAIKAN (resolved_at) dalam jendela, TANPA
      memandang tanggal dibuatnya — selaras dengan garis 'resolved' grafik
      tren (_build_trend memakai resolved_at). Tiket lama yang diselesaikan
      dalam periode ikut terhitung.
    - Total = Open + Resolved: tiap tiket dibuat-dalam-jendela terhitung tepat
      sekali (masih open -> Open; sudah done -> resolved-nya pasti di dalam
      jendela karena resolve >= create), plus tiket lama yang selesai dalam
      jendela. Selaras dengan grafik (created + resolved per hari).

    Konsekuensi: Open + Resolved = Total selalu konsisten; Total mencakup
    tiket di luar kohort yang diselesaikan dalam periode.

    Returns (total, resolved, open_count, cohort_q) — cohort_q None bila tanpa
    jendela sehingga pemanggil fallback ke base_query.
    """
    if not window_ok:
        total = base_query.count()
        resolved = base_query.filter(db.func.lower(Ticket.status).in_(done_status_names)).count() if done_status_names else 0
        return total, resolved, total - resolved, None
    cohort_q = _apply_window(base_query, window_ok, window_start_utc, window_end_utc)
    if done_status_names:
        open_count = cohort_q.filter(db.func.lower(Ticket.status).notin_(done_status_names)).count()
        resolved = base_query.filter(
            db.func.lower(Ticket.status).in_(done_status_names),
            Ticket.resolved_at >= window_start_utc,
            Ticket.resolved_at <= window_end_utc,
        ).count()
        # Total = Open + Resolved (union: tiap tiket terhitung tepat sekali —
        # dibuat-dalam-jendela yang sudah done pasti resolved di dalam jendela
        # karena resolve >= create; plus tiket lama selesai dalam jendela).
        total = open_count + resolved
    else:
        total = cohort_q.count()
        open_count = total
        resolved = 0
    return total, resolved, open_count, cohort_q


def _as_aware_utc(dt):
    """Timestamp DB (naive = UTC) -> aware UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _build_trend(base_query, trend_days, tz):
    """Tren harian created vs resolved — batas hari mengikuti zona pelaporan.

    base_query sudah membawa filter kategori + user sehingga tren konsisten
    dengan breakdown lain. Tiap titik bawa 'date' ISO untuk tooltip.

    Dulu 2 query COUNT per hari (28 hari = 56 query). Kini 2 query yang
    hanya mengambil kolom timestamp dalam jendela tren, lalu di-bucket per
    tanggal zona pelaporan di Python — hasil identik, query jauh lebih
    sedikit.
    """
    if not trend_days:
        return []
    window_start = datetime.combine(trend_days[0], datetime.min.time()).replace(tzinfo=tz).astimezone(timezone.utc)
    window_end = datetime.combine(trend_days[-1], datetime.max.time()).replace(tzinfo=tz).astimezone(timezone.utc)
    created_counts = {}
    for (created_at,) in base_query.filter(
        Ticket.created_at >= window_start, Ticket.created_at <= window_end
    ).with_entities(Ticket.created_at).all():
        if created_at is None:
            continue
        day = _as_aware_utc(created_at).astimezone(tz).date()
        created_counts[day] = created_counts.get(day, 0) + 1
    resolved_counts = {}
    for (resolved_at,) in base_query.filter(
        Ticket.resolved_at >= window_start, Ticket.resolved_at <= window_end
    ).with_entities(Ticket.resolved_at).all():
        if resolved_at is None:
            continue
        day = _as_aware_utc(resolved_at).astimezone(tz).date()
        resolved_counts[day] = resolved_counts.get(day, 0) + 1
    return [
        {
            'day': day.strftime('%a'),
            'date': day.isoformat(),
            'created': created_counts.get(day, 0),
            'resolved': resolved_counts.get(day, 0),
        }
        for day in trend_days
    ]

def _auto_assign_resolver(ticket, actor):
    """Auto-assign saat status berubah: tiap perubahan status ke non-New berarti
    aktor mengambil alih/mengerjakan tiket -> tiket unassigned diisi assignee
    = aktor. Tak ada tiket non-New yang unassigned.

    Menginisialisasi taken_at dan sla_deadline (berdasarkan jam kerja operasional & libur)
    karena SLA pengerjaan mulai berjalan sejak tiket diambil/dikerjakan.
    Management dikecualikan (view-only, tak boleh jadi assignee).

    Returns True bila assignment dilakukan.
    """
    if (ticket.assigned_to_id is None and actor is not None
            and getattr(actor, 'role', None) != 'Management'):
        ticket.assigned_to_id = actor.id
        now_utc = datetime.now(timezone.utc)
        if not ticket.taken_at:
            ticket.taken_at = now_utc
        if not ticket.sla_deadline:
            hours = TicketService.get_sla_hours_for_ticket(ticket.priority, ticket.category)
            ticket.sla_deadline = TicketService.calculate_business_deadline(now_utc, hours=hours)
        if not ticket.first_responded_at:
            ticket.first_responded_at = now_utc
            if ticket.response_deadline:
                dl_aware = ticket.response_deadline if ticket.response_deadline.tzinfo else ticket.response_deadline.replace(tzinfo=timezone.utc)
                ticket.response_sla_status = 'breached' if now_utc > dl_aware else 'good'
            else:
                ticket.response_sla_status = 'good'
        return True
    return False


class TicketService:
    # Removed get_next_ticket_id as IDs are now auto-incrementing integers

    @staticmethod
    def _status_pauses_sla(status_obj):
        """True bila status menghentikan SLA: flag pauses_sla ATAU grup 'pending'
        ATAU status 'resolved' (masa menunggu feedback submitter tidak memakan SLA).

        Status pending (hold/wait/pending) otomatis pause walau checkbox
        'Pause SLA' belum dicentang di Settings, agar tiket yang di-resolve
        langsung dari pending tidak terkena breach akibat waktu pending.
        """
        if not status_obj:
            return False
        if getattr(status_obj, 'pauses_sla', False):
            return True
        if str(status_obj.name).strip().lower() == 'resolved':
            return True
        from app.services.master_data_service import _infer_filter_group
        group = status_obj.filter_group or _infer_filter_group(status_obj.name, status_obj.is_default)
        return group == 'pending'

    @staticmethod
    def _apply_sla_pause_transition(ticket, old_status, new_status, now_utc=None):
        """Resume/extend SLA saat keluar status pausing; pause saat masuk status pausing."""
        if TicketService.is_graphic_design_ticket(ticket):
            return
        now_utc = now_utc or datetime.now(timezone.utc)
        if old_status and TicketService._status_pauses_sla(old_status) and ticket.sla_paused_at and ticket.sla_deadline:
            paused_at_aware = ticket.sla_paused_at if ticket.sla_paused_at.tzinfo else ticket.sla_paused_at.replace(tzinfo=timezone.utc)
            sla_deadline_aware = ticket.sla_deadline if ticket.sla_deadline.tzinfo else ticket.sla_deadline.replace(tzinfo=timezone.utc)
            remaining_mins = TicketService.calculate_business_duration_minutes(paused_at_aware, sla_deadline_aware)
            if remaining_mins > 0:
                ticket.sla_deadline = TicketService.calculate_business_deadline(now_utc, minutes=remaining_mins)
            ticket.sla_paused_at = None

        if new_status and TicketService._status_pauses_sla(new_status):
            ticket.sla_paused_at = now_utc
        else:
            ticket.sla_paused_at = None

    @staticmethod
    def calculate_sla_status(sla_deadline, resolved_at=None, sla_paused_at=None, assigned_user=None, is_design=False, status=None, taken_at=None):
        """Calculate SLA status; IT pending pauses, Corcom deadlines keep running."""
        if not sla_deadline:
            return 'good'
        if not is_design and (not assigned_user or not taken_at or str(status or '').strip().lower() in ('new', 'baru')):
            return 'good'

        # Ensure sla_deadline is timezone-aware
        if sla_deadline.tzinfo is None:
            sla_deadline = sla_deadline.replace(tzinfo=timezone.utc)

        # Pause SLA bila staff break — gunakan break_started_at sebagai comparison time (hanya tiket IT)
        if assigned_user and assigned_user.is_on_break and assigned_user.break_started_at and not is_design:
            comparison_time = assigned_user.break_started_at
        elif resolved_at:
            comparison_time = resolved_at
        elif sla_paused_at and not is_design:
            paused_at = sla_paused_at if sla_paused_at.tzinfo else sla_paused_at.replace(tzinfo=timezone.utc)
            return 'breached' if sla_deadline < paused_at else 'good'
        else:
            comparison_time = datetime.now(timezone.utc)

        # Ensure comparison_time is timezone-aware
        if comparison_time.tzinfo is None:
            comparison_time = comparison_time.replace(tzinfo=timezone.utc)

        time_remaining = sla_deadline - comparison_time

        if time_remaining.total_seconds() < 0:
            return 'breached'
        elif not resolved_at and time_remaining.total_seconds() < 2 * 60 * 60:  # Warning only for active tickets
            return 'warning'
        else:
            return 'good'

    @staticmethod
    def _active_priority_names():
        """Nama priority aktif dari master (lowercase) — bukan hardcode 4 default.

        Fallback ke 4 default bila tabel master kosong/error agar alur tiket
        tidak pernah mati total.
        """
        try:
            names = {
                str(p.name).strip().lower()
                for p in Priority.query.all()
                if p.name and str(p.name).strip() and p.is_active is not False
            }
            if names:
                return names
        except Exception as e:
            print(f"Error loading active priorities: {e}")
        return {'critical', 'high', 'medium', 'low'}

    @staticmethod
    def get_sla_hours_for_ticket(priority_name, category_name=None):
        """Get SLA hours dynamically from Priority or SLAPolicy, falling back to defaults"""
        try:
            p_obj = Priority.query.filter(Priority.name.ilike(priority_name)).first() if priority_name else None
            c_obj = Category.query.filter(Category.name.ilike(category_name)).first() if category_name else None

            if p_obj and c_obj:
                policy = SLAPolicy.query.filter_by(priority_id=p_obj.id, category_id=c_obj.id).first()
                if policy:
                    return policy.resolution_time_hours

            if p_obj:
                policy = SLAPolicy.query.filter_by(priority_id=p_obj.id, category_id=None).first()
                if policy:
                    return policy.resolution_time_hours

            if c_obj:
                policy = SLAPolicy.query.filter_by(priority_id=None, category_id=c_obj.id).first()
                if policy:
                    return policy.resolution_time_hours

            if p_obj and p_obj.sla_hours:
                return p_obj.sla_hours
        except Exception as e:
            print(f"Error resolving dynamic SLA hours: {e}")

        # Hardcoded defaults fallback
        sla_hours_map = {'critical': 4, 'high': 8, 'medium': 24, 'low': 48}
        return sla_hours_map.get(priority_name.lower() if priority_name else 'medium', 24)

    @staticmethod
    def is_graphic_design_ticket(ticket):
        """Cek apakah tiket merupakan tiket Graphic Design / COC (kreatif)"""
        if not ticket:
            return False
        team = getattr(ticket, 'team', None)
        if team:
            return team.code == TEAM_COC_CODE
        cat = getattr(ticket, 'category', '') or ''
        if 'design' in cat.lower():
            return True
        return False

    @staticmethod
    def _resolve_team(data):
        """Resolve team pemilik ticket dari input.

        Default IT hanya bila tujuan tidak diberikan; tujuan eksplisit harus aktif.
        teamId dan teamCode harus cocok bila keduanya diberikan.
        """
        from app.constants import TEAM_DEFAULT_CODE

        team_id = data.get('teamId')
        team_code = data.get('teamCode') or data.get('team')
        if team_id:
            try:
                team = db.session.get(Team, int(team_id))
            except (TypeError, ValueError):
                raise ValueError("Team tidak valid")
            if team and team_code and team.code.upper() != str(team_code).strip().upper():
                raise ValueError("Team ID dan kode tidak cocok")
        else:
            code = str(team_code).strip() if team_code else TEAM_DEFAULT_CODE
            team = Team.query.filter(db.func.lower(Team.code) == code.lower()).first()
        if not team or not team.is_active:
            raise ValueError("Team tidak tersedia")
        return team

    @staticmethod
    def get_response_time_minutes_for_ticket(priority_name, category_name=None):
        """Get Response SLA minutes dynamically from Priority or SLAPolicy, falling back to defaults"""
        try:
            p_obj = Priority.query.filter(Priority.name.ilike(priority_name)).first() if priority_name else None
            c_obj = Category.query.filter(Category.name.ilike(category_name)).first() if category_name else None

            if p_obj and c_obj:
                policy = SLAPolicy.query.filter_by(priority_id=p_obj.id, category_id=c_obj.id).first()
                if policy and policy.response_time_minutes:
                    return policy.response_time_minutes

            if p_obj:
                policy = SLAPolicy.query.filter_by(priority_id=p_obj.id, category_id=None).first()
                if policy and policy.response_time_minutes:
                    return policy.response_time_minutes

            if c_obj:
                policy = SLAPolicy.query.filter_by(priority_id=None, category_id=c_obj.id).first()
                if policy and policy.response_time_minutes:
                    return policy.response_time_minutes

            if p_obj and p_obj.response_time_minutes:
                return p_obj.response_time_minutes
        except Exception as e:
            print(f"Error resolving dynamic response minutes: {e}")

        # Hardcoded defaults fallback: Critical 15m, High 30m, Medium 60m, Low 240m
        response_minutes_map = {'critical': 15, 'high': 30, 'medium': 60, 'low': 240}
        return response_minutes_map.get(priority_name.lower() if priority_name else 'medium', 60)

    @staticmethod
    def calculate_business_deadline(start_dt, hours=0, minutes=0):
        """Calculate deadline considering operational working hours (e.g. 08:00 - 17:00 WIB),
        skipping non-working hours, weekends (Sat/Sun), and registered public holidays.
        
        Always returns a timezone-aware UTC datetime.
        """
        if not start_dt:
            start_dt = datetime.now(timezone.utc)
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)

        duration_minutes = int((hours or 0) * 60 + (minutes or 0))
        if duration_minutes <= 0:
            return start_dt

        wib_tz = timezone(timedelta(hours=7))
        cur = start_dt.astimezone(wib_tz)

        start_h, start_m, end_h, end_m, holidays_set, recurring_holidays_set = _get_working_hours_config()
        daily_work_mins = (end_h * 60 + end_m) - (start_h * 60 + start_m)
        if daily_work_mins <= 0:
            return (start_dt + timedelta(minutes=duration_minutes)).astimezone(timezone.utc)

        # 1. Snap cur to a valid working moment
        while True:
            cur_date = cur.date()
            if not _is_working_day(cur_date, holidays_set, recurring_holidays_set):
                next_day = cur_date + timedelta(days=1)
                cur = cur.replace(year=next_day.year, month=next_day.month, day=next_day.day,
                                  hour=start_h, minute=start_m, second=0, microsecond=0)
                continue

            work_start = cur.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
            work_end = cur.replace(hour=end_h, minute=end_m, second=0, microsecond=0)

            if cur < work_start:
                cur = work_start
                break
            elif cur >= work_end:
                next_day = cur_date + timedelta(days=1)
                cur = cur.replace(year=next_day.year, month=next_day.month, day=next_day.day,
                                  hour=start_h, minute=start_m, second=0, microsecond=0)
                continue
            else:
                break

        # 2. Advance duration_minutes within operating hours
        remaining = duration_minutes
        while remaining > 0:
            cur_date = cur.date()
            if not _is_working_day(cur_date, holidays_set, recurring_holidays_set):
                next_day = cur_date + timedelta(days=1)
                cur = cur.replace(year=next_day.year, month=next_day.month, day=next_day.day,
                                  hour=start_h, minute=start_m, second=0, microsecond=0)
                continue

            work_start = cur.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
            work_end = cur.replace(hour=end_h, minute=end_m, second=0, microsecond=0)

            if cur < work_start:
                cur = work_start
            elif cur >= work_end:
                next_day = cur_date + timedelta(days=1)
                cur = cur.replace(year=next_day.year, month=next_day.month, day=next_day.day,
                                  hour=start_h, minute=start_m, second=0, microsecond=0)
                continue

            mins_left_today = int((work_end - cur).total_seconds() / 60)
            if remaining <= mins_left_today:
                cur = cur + timedelta(minutes=remaining)
                remaining = 0
                break
            else:
                remaining -= mins_left_today
                next_day = cur_date + timedelta(days=1)
                cur = cur.replace(year=next_day.year, month=next_day.month, day=next_day.day,
                                  hour=start_h, minute=start_m, second=0, microsecond=0)

        return cur.astimezone(timezone.utc)

    @staticmethod
    def calculate_business_duration_minutes(start_dt, end_dt):
        """Calculate how many business minutes elapsed between start_dt and end_dt."""
        if not start_dt or not end_dt:
            return 0
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
        if end_dt <= start_dt:
            return 0

        wib_tz = timezone(timedelta(hours=7))
        cur = start_dt.astimezone(wib_tz)
        target = end_dt.astimezone(wib_tz)

        start_h, start_m, end_h, end_m, holidays_set, recurring_holidays_set = _get_working_hours_config()
        daily_work_mins = (end_h * 60 + end_m) - (start_h * 60 + start_m)
        if daily_work_mins <= 0:
            return int((end_dt - start_dt).total_seconds() / 60)

        elapsed = 0
        while cur < target:
            cur_date = cur.date()
            if not _is_working_day(cur_date, holidays_set, recurring_holidays_set):
                next_day = cur_date + timedelta(days=1)
                cur = cur.replace(year=next_day.year, month=next_day.month, day=next_day.day,
                                  hour=start_h, minute=start_m, second=0, microsecond=0)
                continue

            work_start = cur.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
            work_end = cur.replace(hour=end_h, minute=end_m, second=0, microsecond=0)

            if cur < work_start:
                cur = work_start
            if cur >= work_end:
                next_day = cur_date + timedelta(days=1)
                cur = cur.replace(year=next_day.year, month=next_day.month, day=next_day.day,
                                  hour=start_h, minute=start_m, second=0, microsecond=0)
                continue

            window_end = min(work_end, target)
            if cur < window_end:
                elapsed += int((window_end - cur).total_seconds() / 60)
                cur = window_end
            if cur >= work_end:
                next_day = cur_date + timedelta(days=1)
                cur = cur.replace(year=next_day.year, month=next_day.month, day=next_day.day,
                                  hour=start_h, minute=start_m, second=0, microsecond=0)

        return elapsed


    @staticmethod
    def validate_resolved_at_working_hours(dt):
        """Validate that a resolved_at datetime falls within business hours and working days.
        - Must not be in the future (with 2 min grace).
        - Must be Monday - Friday.
        - Must not be a registered holiday.
        - Must be within work hours (e.g. 08:00 - 17:00 WIB).
        Returns normalized UTC naive datetime.
        """
        if not dt:
            return dt
        
        now_utc = datetime.now(timezone.utc)
        if dt.tzinfo is not None:
            dt_utc = dt.astimezone(timezone.utc)
        else:
            dt_utc = dt.replace(tzinfo=timezone.utc)

        if dt_utc > now_utc + timedelta(minutes=2):
            raise ValueError("Waktu penyelesaian tidak boleh di masa depan (maksimal waktu sekarang).")

        wib_tz = timezone(timedelta(hours=7))
        dt_wib = dt_utc.astimezone(wib_tz)

        start_h, start_m, end_h, end_m, holidays_set, recurring_holidays_set = _get_working_hours_config()
        
        cur_date = dt_wib.date()
        if dt_wib.weekday() >= 5:  # Saturday=5, Sunday=6
            day_name = "Sabtu" if dt_wib.weekday() == 5 else "Minggu"
            raise ValueError(f"Waktu penyelesaian tidak bisa di hari libur akhir pekan ({day_name}). Hanya bisa di hari kerja (Senin - Jumat).")

        if not _is_working_day(cur_date, holidays_set, recurring_holidays_set):
            raise ValueError(f"Waktu penyelesaian jatuh pada hari libur nasional ({cur_date.strftime('%d-%m-%Y')}).")

        cur_time_mins = dt_wib.hour * 60 + dt_wib.minute
        start_mins = start_h * 60 + start_m
        end_mins = end_h * 60 + end_m

        if cur_time_mins < start_mins or cur_time_mins > end_mins:
            raise ValueError(f"Waktu penyelesaian hanya bisa dipilih pada jam kerja ({start_h:02d}:{start_m:02d} - {end_h:02d}:{end_m:02d} WIB). Jam yang dipilih: {dt_wib.strftime('%H:%M')} WIB.")

        return dt_utc.replace(tzinfo=None)


    @staticmethod
    def create_ticket(data, image_url=None, idempotency_key=None, is_authenticated=False, **kwargs):
        """
        Create a new ticket using the provided data and optional image URL.
        Implements ACID principles:
        - Atomicity: All operations (ticket + log) succeed or fail together.
        - Consistency: Validates data and uses transactions.
        - Isolation: Prevents duplicate creations via idempotency key.
        - Durability: Committed data is persistent.
        """
        import re

        # 1. Validation: Title / Subject
        title = data.get('title')
        if not title or not str(title).strip():
            raise ValueError("Subject/Title tidak boleh kosong atau hanya berisi spasi")
        title_clean = str(title).strip()
        if len(title_clean) < 3:
            raise ValueError("Subject/Title minimal 3 karakter")
        if len(title_clean) > 255:
            raise ValueError("Subject/Title maksimal 255 karakter")

        # 2. Validation: Submitter Name
        submitter_name = data.get('submitterName')
        if not submitter_name or not str(submitter_name).strip():
            raise ValueError("Submitter Name tidak boleh kosong atau hanya berisi spasi")
        submitter_name_clean = str(submitter_name).strip()
        if len(submitter_name_clean) > 100:
            raise ValueError("Submitter Name maksimal 100 karakter")

        # 3. Validation: Description
        desc = data.get('description')
        if not desc or not str(desc).strip():
            raise ValueError("Description tidak boleh kosong atau hanya berisi spasi")
        desc_clean = str(desc).strip()
        if len(desc_clean) > 5000:
            raise ValueError("Description maksimal 5000 karakter")

        # 4. Validation: Submitter Phone (Optional)
        phone = data.get('submitterPhone')
        phone_clean = None
        if phone and str(phone).strip():
            phone_clean = str(phone).strip()
            if not re.match(r"^[\d\s+\-()]{6,20}$", phone_clean):
                raise ValueError("Nomor telepon tidak valid (hanya angka, spasi, dan simbol +, -, ())")

        # 5. Validation: Submitter Email (Optional)
        email = data.get('submitterEmail')
        email_clean = None
        if email and str(email).strip():
            email_clean = str(email).strip()
            if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email_clean):
                raise ValueError("Format email tidak valid")

        # 6. Priority & Category — priority divalidasi ke master aktif
        # (custom priority dari Settings ikut diterima, bukan cuma 4 default)
        priority = (data.get('priority') or 'medium').strip().lower()
        if priority not in TicketService._active_priority_names():
            priority = 'medium'
        category = (data.get('category') or '').strip()

        # 6b. Team pemilik ticket (workspace tujuan). Default IT bila kosong.
        team = TicketService._resolve_team(data)
        if not category or category.lower() == 'uncategorized':
            # Kategori IT ditentukan IT saat resolve; form request IT tidak
            # lagi meminta category. COC tetap wajib memilih kategori desain.
            if (team.code or '').upper() != 'IT':
                raise ValueError("Category wajib dipilih untuk team ini")
            category = 'Uncategorized'
        else:
            category_obj = Category.query.filter(db.func.lower(Category.name) == category.lower()).first()
            if not category_obj or not category_obj.is_active or category_obj.team_id not in (None, team.id):
                raise ValueError("Category tidak tersedia untuk team ini")
            category = category_obj.name

        # 6c. Output (opsional) — bila dikirim, wajib cocok master Output AKTIF
        # milik team tiket ATAU global (NULL), sama seperti pola category.
        output = str(data.get('output') or '').strip() or None
        if output:
            output_obj = Output.query.filter(db.func.lower(Output.name) == output.lower()).first()
            if not output_obj or not output_obj.is_active or output_obj.team_id not in (None, team.id):
                raise ValueError("Output tidak tersedia untuk team ini")
            output = output_obj.name

        # 7. Mass Assignment Protection for unauthenticated creations
        if not is_authenticated:
            assigned_to_id = None
        else:
            assigned_to_id = data.get('assignedToId')
            # Guard: role Management TIDAK boleh jadi assignee (view-only).
            if assigned_to_id:
                target_user = User.query.get(assigned_to_id)
                if target_user and target_user.role == 'Management':
                    raise ValueError(
                        "Role Management tidak bisa menerima tiket (assignee) — Management bersifat view-only."
                    )

        # 8. Isolation: Check for existing ticket with same idempotency key
        if idempotency_key:
            existing = Ticket.query.filter_by(idempotency_key=idempotency_key).first()
            if existing:
                return existing

        # Transaction for Atomicity
        try:
            # SLA & Deadline Logic
            # Untuk tiket Graphic Design / COC, deadline ditentukan oleh pembuat tiket (pasti),
            # sedangkan tiket IT ditentukan oleh SLA priority setelah diambil/di-assign.
            is_coc_or_design = team.code == TEAM_COC_CODE
            deadline_input = (data.get('deadline') or data.get('slaDeadline')) if is_coc_or_design else None
            if is_coc_or_design and not str(deadline_input or '').strip():
                raise ValueError("Waktu deadline wajib diisi untuk tiket Corcom")
            now_utc = datetime.now(timezone.utc)
            # Response SLA starts from creation time using operational business hours
            resp_minutes = TicketService.get_response_time_minutes_for_ticket(priority, category)
            response_deadline = TicketService.calculate_business_deadline(now_utc, minutes=resp_minutes)
            first_responded_at = None
            response_sla_status = 'good'

            # Resolution SLA only runs when the ticket is claimed/assigned
            sla_deadline = None
            sla_taken_at = None

            if deadline_input and str(deadline_input).strip():
                clean_dl = str(deadline_input).strip()
                try:
                    dt_parsed = datetime.fromisoformat(clean_dl.replace('Z', '+00:00'))
                    if dt_parsed.tzinfo is None:
                        dt_parsed = dt_parsed.replace(tzinfo=timezone(timedelta(hours=7)))
                    sla_deadline = dt_parsed.astimezone(timezone.utc).replace(tzinfo=None)
                except (ValueError, TypeError) as e:
                    raise ValueError(f"Format deadline tidak valid: {str(e)}")
                if sla_deadline < (now_utc - timedelta(minutes=1)).replace(tzinfo=None):
                    raise ValueError("Waktu deadline tidak boleh di masa lalu")
                # BUG-3 FIX: COC tiket dengan assignee langsung set taken_at
                if assigned_to_id:
                    sla_taken_at = now_utc
                    first_responded_at = now_utc
            elif assigned_to_id and not is_coc_or_design:
                hours = TicketService.get_sla_hours_for_ticket(priority, category)
                sla_deadline = TicketService.calculate_business_deadline(now_utc, hours=hours)
                sla_taken_at = now_utc
                first_responded_at = now_utc
            else:
                sla_taken_at = None
                sla_deadline = None

            # Fetch department info (identitas PEMOHON — penentu prefix kode tiket)
            dept_code = "TKT"
            dept_name = data.get('submitterDepartment')
            if dept_name:
                dept = Department.query.filter(Department.name.ilike(str(dept_name).strip())).first()
                if dept and dept.code:
                    dept_code = dept.code.strip().upper()

            # Generate ticket code (per department counter) — FOR UPDATE mencegah race condition
            last_ticket = Ticket.query.filter(Ticket.ticket_code.like(f"{dept_code}-%"))\
                .order_by(Ticket.code_counter.desc())\
                .with_for_update()\
                .first()

            new_counter = 1
            if last_ticket and last_ticket.code_counter:
                new_counter = last_ticket.code_counter + 1

            ticket_code = f"{dept_code}-{str(new_counter).zfill(3)}"

            # Cegah collision bila kode sudah pernah terpakai
            while Ticket.query.filter_by(ticket_code=ticket_code).first():
                new_counter += 1
                ticket_code = f"{dept_code}-{str(new_counter).zfill(3)}"

            # Fetch default status from master data
            default_status = Status.query.filter_by(is_default=True).first()
            status_name = default_status.name if default_status else 'New'

            # ── Bisnis rule: New = belum diambil. Tiket yang dibuat langsung dengan
            # assignee (mis. via dialog create w/ Assignee) tidak boleh berstatus New —
            # dinormalisasi ke "Assigned" (konsisten dgn hasil take).
            if assigned_to_id:
                assigned_master = Status.query.filter(Status.name.ilike('assigned')).first()
                status_name = assigned_master.name if assigned_master else 'Assigned'

            ticket = Ticket(
                title=sanitize_html(title_clean),
                description=sanitize_html(desc_clean),
                status=status_name,
                priority=priority,
                category=category,
                output=output,
                submitter_name=sanitize_html(submitter_name_clean),
                submitter_email=sanitize_html(email_clean),
                submitter_phone=sanitize_html(phone_clean),
                submitter_department=sanitize_html(dept_name),
                receive_updates=data.get('receiveUpdates') in [True, 'true', 'True', '1', 'on'],
                image_url=image_url,
                idempotency_key=idempotency_key,
                sla_deadline=sla_deadline,
                sla_status=TicketService.calculate_sla_status(sla_deadline, is_design=is_coc_or_design) if sla_deadline else 'good',
                taken_at=sla_taken_at,
                response_deadline=response_deadline,
                first_responded_at=first_responded_at,
                response_sla_status=response_sla_status,
                ticket_code=ticket_code,
                code_counter=new_counter,
                team_id=team.id,
                assigned_to_id=assigned_to_id
            )
            
            db.session.add(ticket)
            
            # Note: We need to flush to get the ticket ID for the log, 
            # but we don't commit yet to maintain Atomicity.
            db.session.flush()

            # Log the activity (using auto_commit=False to maintain Atomicity)
            from app.utils.logging import log_activity
            log_activity(
                action="Ticket Created",
                details=f"Ticket {ticket.id} created by {ticket.submitter_name}",
                target_id=ticket.id,
                metadata={
                    "title": ticket.title,
                    "category": ticket.category,
                    "priority": ticket.priority,
                    "submitter": ticket.submitter_name
                },
                auto_commit=False
            )
            
            # If everything succeeded, commit the whole transaction
            db.session.commit()

            # Push notifikasi tiket baru ke agent tim terkait (non-blocking;
            # kegagalan tidak boleh menggagalkan pembuatan tiket)
            try:
                from app.services.notification_service import NotificationService
                NotificationService.notify_new_ticket(ticket)
            except Exception as notif_err:
                import logging
                logging.getLogger(__name__).error(
                    f"[Push] Unexpected error notifying new ticket "
                    f"{ticket.ticket_code}: {notif_err}"
                )

            # Send email confirmation to submitter (non-blocking)
            try:
                from app.services.email_service import EmailService
                EmailService.send_ticket_confirmation(ticket)
            except Exception as email_err:
                # Email failure must NOT rollback or fail the ticket creation
                import logging
                logging.getLogger(__name__).error(
                    f"[Email] Unexpected error sending confirmation for "
                    f"{ticket.ticket_code}: {email_err}"
                )

            return ticket


        except Exception as e:
            db.session.rollback()
            # Handle specific database constraint errors
            error_msg = str(e).lower()
            if 'unique' in error_msg or 'duplicate' in error_msg:
                # If it's a duplicate, check if the ticket was actually created by a parallel request
                if idempotency_key:
                    existing = Ticket.query.filter_by(idempotency_key=idempotency_key).first()
                    if existing:
                        return existing
                print(f"Duplicate entry detected: {error_msg}")
            
            print(f"Transaction failed: {str(e)}")
            raise e

    @staticmethod
    def update_ticket(ticket_id, data, user_id=None):
        """Update a ticket's details.

        Admin override: Admin boleh mengubah assignee/status/kategori tiket yang sudah
        diambil staff lain, dengan alasan yang dikirim sebagai notifikasi ke:
        - perubahan assignee: pemilik LAMA + assignee BARU
        - perubahan status/kategori: pemilik tiket saja
        """
        ticket = Ticket.query.get(ticket_id)
        if not ticket:
            return None

        priority_changed = False
        category_changed = False
        old_status_name = ticket.status
        old_category = ticket.category
        old_priority_name = ticket.priority
        old_assigned_id = ticket.assigned_to_id
        is_design = TicketService.is_graphic_design_ticket(ticket)

        # Deteksi aktor & role-nya (untuk admin override notification)
        actor = User.query.get(user_id) if user_id else None
        is_admin = bool(actor) and actor.role == 'Administrator'

        # ── Otoritas kepemilikan: hanya Admin, PEMILIK tiket saat ini, atau
        # tiket tanpa pemilik yang boleh mengubah status/kategori/priority.
        # Staff non-pemilik (mis. sudah mengoper tiket ke orang lain) DILARANG.
        if actor and not is_admin and ticket.assigned_to_id:
            if int(actor.id) != int(ticket.assigned_to_id):
                forbidden = [k for k in ('status', 'category', 'priority') if k in data]
                # PERBAIKAN (takeover senyap): perubahan assignee juga WAJIB
                # beralasan. Sebelumnya 'assignedToId' tidak masuk daftar
                # terlarang, sehingga staff non-pemilik bisa mengambil alih
                # tiket milik orang lain lewat PUT /tickets/<id> TANPA alasan
                # dan TANPA notifikasi ke pemilik lama.
                # Alur "Admin Override" di frontend sudah mengirim 'reason',
                # jadi permintaan beralasan tetap diterima (dan pemilik lama
                # tetap diberi tahu - lihat blok notifikasi di bawah).
                if 'assignedToId' in data and data['assignedToId'] != old_assigned_id:
                    takeover_reason = data.get('reason') or data.get('adminReason')
                    if not (takeover_reason and str(takeover_reason).strip()):
                        forbidden.append('assignedToId')
                if forbidden:
                    raise ValueError(
                        f"Unauthorized: tiket ini sudah dipegang/dioper ke "
                        f"'{ticket.assigned_user.full_name if ticket.assigned_user else 'staff lain'}'. "
                        "Hanya pemilik tiket atau Administrator yang bisa mengubah "
                        f"{', '.join(forbidden)}."
                        + (" Perubahan assignee wajib disertai alasan."
                           if 'assignedToId' in forbidden else "")
                    )

        # ── Kategori berubah:
        # Perubahan pertama kali (dari Uncategorized atau belum pernah diganti): GRATIS tanpa alasan.
        # Perubahan ke-2+: alasan WAJIB dari SEMUA role (admin & staff pemilik).
        category_really_changed = (
            'category' in data
            and str(data['category']).strip() != str(old_category).strip()
        )
        category_change_count = TicketNote.query.filter(
            TicketNote.ticket_id == ticket.id,
            TicketNote.content.ilike("%Kategori diganti dari%")
        ).count()
        is_first_category_change = (
            str(old_category).strip().lower() == 'uncategorized'
            or category_change_count == 0
        )
        category_change_reason = None
        if category_really_changed and not is_first_category_change:
            raw_reason = data.get('reason') or data.get('adminReason')
            if not (raw_reason and str(raw_reason).strip()):
                raise ValueError(
                    "Alasan wajib diisi: mengubah kategori tiket untuk kedua kalinya atau lebih. "
                    "Alasan akan tercatat di Ticket History"
                    + (" dan dikirim sebagai notifikasi ke pemilik tiket." if is_admin else ".")
                )
            category_change_reason = str(raw_reason).strip()

        # ── Prioritas berubah:
        # Perubahan pertama kali: GRATIS tanpa alasan.
        # Perubahan ke-2+: alasan WAJIB dari SEMUA role (admin & staff pemilik).
        priority_really_changed = (
            'priority' in data
            and str(data['priority']).strip().lower() in TicketService._active_priority_names()
            and str(data['priority']).strip().lower() != str(old_priority_name).strip().lower()
        )
        priority_change_count = TicketNote.query.filter(
            TicketNote.ticket_id == ticket.id,
            TicketNote.content.ilike("%Prioritas diganti dari%")
        ).count()
        is_first_priority_change = (priority_change_count == 0)
        priority_change_reason = None
        if priority_really_changed and not is_first_priority_change:
            raw_reason = data.get('reason') or data.get('adminReason')
            if not (raw_reason and str(raw_reason).strip()):
                raise ValueError(
                    "Alasan wajib diisi: mengubah prioritas tiket untuk kedua kalinya atau lebih. "
                    "Alasan akan tercatat di Ticket History"
                    + (" dan dikirim sebagai notifikasi ke pemilik tiket." if is_admin else ".")
                )
            priority_change_reason = str(raw_reason).strip()

        # ── Status berubah:
        # Singkron dengan flex checklist di Setting Status (requires_reason).
        # Admin override pada tiket milik staff lain juga wajib alasan.
        status_really_changed = (
            'status' in data
            and str(data['status']).strip().lower() != str(old_status_name).strip().lower()
        )
        status_change_reason = None
        if status_really_changed:
            new_status_obj = Status.query.filter(Status.name.ilike(str(data['status']).strip())).first()
            requires_reason = getattr(new_status_obj, 'requires_reason', False) if new_status_obj else False
            is_resolved_target = str(data['status']).strip().lower() in ('resolved', 'closed')
            has_summary = data.get('resolutionSummary') and str(data.get('resolutionSummary')).strip()
            is_admin_override_status = bool(
                is_admin and ticket.assigned_to_id and actor and int(actor.id) != int(ticket.assigned_to_id)
            )

            if (requires_reason or is_admin_override_status) and not (is_resolved_target and has_summary):
                raw_reason = data.get('reason') or data.get('adminReason')
                if not (raw_reason and str(raw_reason).strip()):
                    raise ValueError(
                        f"Alasan wajib diisi untuk status '{data['status']}'. "
                        "Alasan akan tercatat di Ticket History"
                        + (" dan dikirim sebagai notifikasi ke pemilik tiket." if is_admin_override_status else ".")
                    )
                status_change_reason = str(raw_reason).strip()

        # ── Admin override guard: Admin mengubah assignee/status/kategori/priority tiket
        # yang SUDAH DIAMBIL/DI-ASSIGN staff lain -> alasan WAJIB jika bukan first change.
        if is_admin and ticket.assigned_to_id and actor and int(actor.id) != int(ticket.assigned_to_id):
            admin_fields_changed = []
            if 'assignedToId' in data and data['assignedToId'] != old_assigned_id and old_assigned_id is not None:
                admin_fields_changed.append('assignedToId')
            if 'status' in data and str(data['status']).strip().lower() != old_status_name.lower():
                admin_fields_changed.append('status')
            if ('category' in data and str(data['category']).strip() != str(old_category).strip()
                    and not is_first_category_change):
                admin_fields_changed.append('category')
            if ('priority' in data and str(data['priority']).strip().lower() != str(old_priority_name).strip().lower()
                    and not is_first_priority_change):
                admin_fields_changed.append('priority')

            if admin_fields_changed:
                raw_reason = data.get('reason') or data.get('adminReason')
                if not (raw_reason and str(raw_reason).strip()):
                    raise ValueError(
                        f"Alasan wajib diisi: Admin mengubah {', '.join(admin_fields_changed)} "
                        "pada tiket yang sudah diambil/di-assign staff. "
                        "Alasan akan dikirim sebagai notifikasi ke staff terkait."
                    )
                admin_reason = str(raw_reason).strip()
            else:
                admin_reason = None
        else:
            admin_reason = data.get('reason') or data.get('adminReason')
        
        # Update fields if provided — with strict validation
        if 'title' in data:
            title = data['title']
            if not title or not str(title).strip():
                raise ValueError("Subject/Title tidak boleh kosong atau hanya berisi spasi")
            title_clean = str(title).strip()
            if len(title_clean) < 3:
                raise ValueError("Subject/Title minimal 3 karakter")
            if len(title_clean) > 255:
                raise ValueError("Subject/Title maksimal 255 karakter")
            ticket.title = sanitize_html(title_clean)

        if 'description' in data:
            desc = data['description']
            if not desc or not str(desc).strip():
                raise ValueError("Description tidak boleh kosong atau hanya berisi spasi")
            desc_clean = str(desc).strip()
            if len(desc_clean) > 5000:
                raise ValueError("Description maksimal 5000 karakter")
            ticket.description = sanitize_html(desc_clean)

        if 'status' in data:
            status = data['status']

            # ── Bisnis rule (LOCK New): tiket yang PERNAH diambil/di-assign
            # (indikator: taken_at terisi) TIDAK BOLEH dikembalikan ke status "New".
            # Jika sudah dipegang orang dan perlu berpindah, jalurnya adalah OPER
            # (assign ke staff lain via /assign dgn reason), bukan kembali ke pool.
            if ticket.taken_at and str(status).strip().lower() == 'new' and old_status_name.lower() != 'new':
                raise ValueError(
                    "Tiket yang sudah pernah diambil/di-assign tidak bisa dikembalikan ke status 'New'. "
                    "Gunakan fitur oper: assign tiket ini ke staff lain (dengan alasan) jika ingin berpindah tangan."
                )

            if old_status_name != status:
                old_status = Status.query.filter(Status.name.ilike(old_status_name)).first()
                new_status = Status.query.filter(Status.name.ilike(status)).first()
                
                # Check requires_reason validation
                if new_status and getattr(new_status, 'requires_reason', False):
                    raw_reason = data.get('reason')
                    is_resolved = new_status.name.lower() in ['resolved', 'closed']
                    has_summary = data.get('resolutionSummary') and str(data.get('resolutionSummary')).strip()
                    if not (raw_reason and str(raw_reason).strip()) and not (is_resolved and has_summary):
                        raise ValueError("Reason is required for this status")

                # SLA Logic
                TicketService._apply_sla_pause_transition(ticket, old_status, new_status)

                # Note Logic — tidy with proper Reason handling.
                # KHUSUS transisi ke Resolved/Closed: "Ticket resolved on <tanggal>"
                # TANPA reason (alasan sudah ada di Resolution Summary).
                if user_id:
                    is_resolved_via_put = str(status).strip().lower() in ('resolved', 'closed')
                    if is_resolved_via_put:
                        resolved_display = datetime.now(timezone.utc).strftime('%d %b %Y %H:%M UTC')
                        note_content = f"<p><strong>Ticket resolved on {resolved_display}</strong></p>"
                    else:
                        note_content = f"<p><strong>Status changed from {old_status_name} to {status}</strong></p>"
                        raw_reason = data.get('reason')
                        if raw_reason and str(raw_reason).strip():
                            clean_reason = sanitize_html(str(raw_reason).strip())
                            note_content += f"<p><em>Reason:</em> {clean_reason}</p>"

                    ticket.notes.append(TicketNote(
                        ticket_id=ticket.id,
                        content=sanitize_html(note_content, allowed_tags=NOTE_ALLOWED_TAGS),
                        author_id=user_id,
                        is_internal=True
                    ))

            ticket.status = status
            if status.lower() in ['resolved', 'closed']:
                # Waktu resolve dicatat SEKALI saat pertama masuk Resolved/Closed.
                # Resolved -> Closed (mis. 2 hari kemudian) TIDAK menimpa resolved_at,
                # agar resolution time/SLA tidak membengkak mengikuti waktu close.
                was_done = str(old_status_name).strip().lower() in ('resolved', 'closed')
                if not (was_done and ticket.resolved_at):
                    ticket.resolved_at = TicketService.validate_resolved_at_working_hours(
                        datetime.now(timezone.utc)
                    )
                if status.lower() == 'resolved' and ticket.resolved_at:
                    # SLA membeku di momen resolved — sisa SLA saat reopen =
                    # sisa saat tiket di-resolve.
                    ticket.sla_paused_at = ticket.resolved_at
                # Auto-mark unread SLA & Deadline notifications as read saat tiket selesai
                try:
                    from app.models.notification import Notification
                    Notification.query.filter(
                        Notification.ticket_id == ticket.id,
                        Notification.type.in_(['sla_warning', 'sla_breached', 'deadline_warning', 'deadline_breached']),
                        Notification.is_read == False
                    ).update({'is_read': True}, synchronize_session=False)
                except Exception:
                    pass
            # Auto-assign: tiap perubahan status ke non-New berarti aktor
            # mengambil alih tiket — unassigned -> assignee = aktor.
            # (Status New = pool, boleh unassigned.)
            if (status_really_changed and str(status).strip().lower() != 'new'
                    and _auto_assign_resolver(ticket, actor) and user_id):
                ticket.notes.append(TicketNote(
                    ticket_id=ticket.id,
                    content=sanitize_html(
                        f"<p><strong>Otomatis di-assign ke '{actor.full_name}' saat mengubah status ke '{status}'</strong></p>"
                    ),
                    author_id=user_id,
                    is_internal=True
                ))

        if 'priority' in data:
            priority_val = str(data['priority']).strip().lower()
            if priority_val in TicketService._active_priority_names():
                if priority_val != str(ticket.priority).strip().lower():
                    # System note untuk Ticket History: "Prioritas diganti dari X menjadi Y — Reason: ..."
                    if user_id:
                        note_content = (
                            f"<p><strong>Prioritas diganti dari '{ticket.priority}' menjadi '{priority_val}'</strong></p>"
                        )
                        if priority_change_reason:
                            note_content += f"<p><em>Reason:</em> {sanitize_html(priority_change_reason)}</p>"
                        ticket.notes.append(TicketNote(
                            ticket_id=ticket.id,
                            content=sanitize_html(note_content, allowed_tags=NOTE_ALLOWED_TAGS),
                            author_id=user_id,
                            is_internal=True
                        ))
                    ticket.priority = priority_val
                    # PERBAIKAN: flag hanya di-set bila prioritas BENAR-BENAR
                    # berubah. Sebelumnya flag ini di-set di luar blok `if`,
                    # sehingga setiap form edit yang mengirim priority yang
                    # sama tetap memicu recalculation SLA deadline - dan
                    # ekstensi jam dari pause ikut hilang.
                    priority_changed = True

        if 'category' in data:
            new_category_val = str(data['category']).strip()
            if new_category_val:
                if new_category_val != str(ticket.category).strip():
                    # System note untuk Ticket History: selalu catat setiap
                    # perubahan (alasan hanya wajib untuk tiket taken).
                    if user_id:
                        note_content = (
                            f"<p><strong>Kategori diganti dari '{ticket.category}' menjadi '{new_category_val}'</strong></p>"
                        )
                        if category_change_reason:
                            note_content += f"<p><em>Reason:</em> {sanitize_html(category_change_reason)}</p>"
                        ticket.notes.append(TicketNote(
                            ticket_id=ticket.id,
                            content=sanitize_html(note_content, allowed_tags=NOTE_ALLOWED_TAGS),
                            author_id=user_id,
                            is_internal=True
                        ))
                    ticket.category = new_category_val
                    # PERBAIKAN: sama seperti priority - flag hanya di-set bila
                    # kategori benar-benar berubah (lihat catatan di blok priority).
                    category_changed = True

        if 'resolutionSummary' in data:
            ticket.resolution_summary = sanitize_html(str(data['resolutionSummary']).strip())

        if 'resolutionImageUrl' in data:
            ticket.resolution_image_url = data['resolutionImageUrl']

        if 'resolvedAt' in data and data['resolvedAt']:
            clean_str = str(data['resolvedAt']).replace('Z', '+00:00')
            dt_parsed = datetime.fromisoformat(clean_str)
            ticket.resolved_at = TicketService.validate_resolved_at_working_hours(dt_parsed)

        if 'deadline' in data or 'slaDeadline' in data:
            new_dl = data.get('deadline') or data.get('slaDeadline')
            if new_dl and str(new_dl).strip():
                clean_dl = str(new_dl).strip()
                try:
                    if clean_dl.endswith('Z') or '+' in clean_dl.split('T')[-1] or ('-' in clean_dl.split('T')[-1] and not clean_dl.split('T')[-1].startswith('-')):
                        dt_parsed = datetime.fromisoformat(clean_dl.replace('Z', '+00:00'))
                        ticket.sla_deadline = dt_parsed.astimezone(timezone.utc).replace(tzinfo=None)
                    else:
                        ticket.sla_deadline = datetime.fromisoformat(clean_dl)
                except Exception as e:
                    raise ValueError(f"Format deadline tidak valid: {str(e)}")
            elif new_dl is None:
                ticket.sla_deadline = None

        if 'assignedToId' in data:
            prev_assigned_id = ticket.assigned_to_id
            new_assigned_id = data['assignedToId']

            # Guard: role Management TIDAK boleh jadi assignee (view-only).
            if new_assigned_id:
                target_assignee = User.query.get(new_assigned_id)
                if target_assignee and target_assignee.role == 'Management':
                    raise ValueError(
                        "Role Management tidak bisa menerima tiket (assignee) — Management bersifat view-only."
                    )

            # Guard: lepas ke unassigned hanya bila status New (pool). Non-New
            # berarti sedang dikerjakan — melepasnya diam-diam menghilangkan
            # jejak pemegang tiket (silent unassign) sehingga dilarang.
            if not new_assigned_id and ticket.status.lower() != 'new':
                raise ValueError(
                    f"Tiket dengan status '{ticket.status}' tidak bisa dilepas ke unassigned — "
                    "hanya tiket New yang boleh unassigned."
                )

            ticket.assigned_to_id = new_assigned_id

            # Audit: tiap perubahan assignee via PUT dicatat agar Ticket History
            # selalu menjelaskan siapa pemegang tiket (format dikenal parser
            # history: transferred/taken/Assignee diganti).
            if str(prev_assigned_id) != str(new_assigned_id) and user_id:
                prev_user = User.query.get(prev_assigned_id) if prev_assigned_id else None
                new_user = User.query.get(new_assigned_id) if new_assigned_id else None
                prev_name = prev_user.full_name if prev_user else 'Unassigned'
                if prev_user and new_user:
                    assignee_note = f"<p><strong>Ticket transferred from {prev_name} to {new_user.full_name}</strong></p>"
                elif new_user:
                    assignee_note = f"<p><strong>Ticket taken by {new_user.full_name}</strong></p>"
                else:
                    assignee_note = f"<p><strong>Assignee diganti dari '{prev_name}' menjadi 'Unassigned'</strong></p>"
                raw_reason = data.get('reason') or data.get('adminReason')
                if raw_reason and str(raw_reason).strip():
                    assignee_note += f"<p><em>Reason:</em> {sanitize_html(str(raw_reason).strip())}</p>"
                ticket.notes.append(TicketNote(
                    ticket_id=ticket.id,
                    content=sanitize_html(assignee_note, allowed_tags=NOTE_ALLOWED_TAGS),
                    author_id=user_id,
                    is_internal=True
                ))
            
            # If assigned, change status from 'new' to master-data 'Assigned'
            # (exact case — dropdown Select cocok string persis; lowercase bikin
            # trigger kosong) + catat system note agar Ticket History terisi.
            if ticket.assigned_to_id and ticket.status.lower() == 'new':
                assigned_status = Status.query.filter(Status.name.ilike('%assigned%')).first()
                new_status_name = assigned_status.name if assigned_status else 'Assigned'
                assignee_user = User.query.get(ticket.assigned_to_id)
                assignee_name = assignee_user.full_name if assignee_user else 'staff'
                TicketService.add_note(
                    ticket_id=ticket.id,
                    content=(
                        f"<p><strong>Ticket assigned to {assignee_name}</strong></p>"
                        f"<p><small>Status changed from {old_status_name} to {new_status_name}</small></p>"
                    ),
                    author_id=user_id,
                    is_internal=True,
                    is_system_note=True
                )
                ticket.status = new_status_name
                
            is_design = TicketService.is_graphic_design_ticket(ticket)
            if ticket.assigned_to_id:
                now_utc = datetime.now(timezone.utc)
                # Untuk tiket IT, hitung SLA dari priority jika belum ada deadline.
                # Untuk Graphic Design / COC, deadline ditentukan oleh pembuat tiket, jangan ditimpa!
                if not is_design and (not prev_assigned_id or not ticket.sla_deadline):
                    hours = TicketService.get_sla_hours_for_ticket(ticket.priority, ticket.category)
                    ticket.sla_deadline = TicketService.calculate_business_deadline(now_utc, hours=hours)
                # Set taken_at only on first assignment
                if not prev_assigned_id and not ticket.taken_at:
                    ticket.taken_at = now_utc
                # Record first response if not yet recorded
                if not ticket.first_responded_at:
                    ticket.first_responded_at = now_utc
                    if ticket.response_deadline:
                        dl_aware = ticket.response_deadline if ticket.response_deadline.tzinfo else ticket.response_deadline.replace(tzinfo=timezone.utc)
                        ticket.response_sla_status = 'breached' if now_utc > dl_aware else 'good'
                    else:
                        ticket.response_sla_status = 'good'
            else:
                if not is_design:
                    ticket.sla_deadline = None
                ticket.taken_at = None
        elif (priority_changed or category_changed) and ticket.assigned_to_id:
            # Recalculate deadline from taken_at preserving business hours ONLY for IT tickets
            if not TicketService.is_graphic_design_ticket(ticket):
                hours = TicketService.get_sla_hours_for_ticket(ticket.priority, ticket.category)
                base_time = ticket.taken_at or ticket.created_at or datetime.now(timezone.utc)
                ticket.sla_deadline = TicketService.calculate_business_deadline(base_time, hours=hours)
            
        if 'collaboratorIds' in data:
            old_collab_names = set(u.full_name for u in ticket.collaborators)
            # Clear existing collaborators and add new ones (exclude primary assignee)
            ticket.collaborators = []
            for uid in data['collaboratorIds']:
                user = User.query.get(uid)
                if user and (not ticket.assigned_to_id or user.id != ticket.assigned_to_id):
                    ticket.collaborators.append(user)
            
            new_collab_names = set(u.full_name for u in ticket.collaborators)
            added_collabs = new_collab_names - old_collab_names
            removed_collabs = old_collab_names - new_collab_names
            change_msgs = []
            if added_collabs:
                change_msgs.append('Menambahkan collaborator: ' + ', '.join(sorted(added_collabs)))
            if removed_collabs:
                change_msgs.append('Menghapus collaborator: ' + ', '.join(sorted(removed_collabs)))
            if change_msgs:
                try:
                    note_author_id = int(user_id) if user_id else (actor.id if actor else (ticket.assigned_to_id or 1))
                    ticket.notes.append(TicketNote(
                        ticket_id=ticket.id,
                        content='; '.join(change_msgs),
                        author_id=note_author_id,
                        is_internal=True
                    ))
                except Exception as ne:
                    print('Warning: Failed to add collaborator note:', ne)

        # Guard: Tiket yang sudah di-assign tapi belum memiliki SLA deadline wajib diinisialisasi
        if ticket.assigned_to_id and not ticket.sla_deadline and str(ticket.status).strip().lower() not in ('resolved', 'closed'):
            now_utc = datetime.now(timezone.utc)
            if not ticket.taken_at:
                ticket.taken_at = now_utc
            hours = TicketService.get_sla_hours_for_ticket(ticket.priority, ticket.category)
            ticket.sla_deadline = TicketService.calculate_business_deadline(now_utc, hours=hours)
            if not ticket.first_responded_at:
                ticket.first_responded_at = now_utc
                if ticket.response_deadline:
                    dl_aware = ticket.response_deadline if ticket.response_deadline.tzinfo else ticket.response_deadline.replace(tzinfo=timezone.utc)
                    ticket.response_sla_status = 'breached' if now_utc > dl_aware else 'good'
                else:
                    ticket.response_sla_status = 'good'

        # Guard: Tiket yang sudah di-assign tapi belum memiliki SLA deadline wajib diinisialisasi
        if ticket.assigned_to_id and not ticket.sla_deadline and str(ticket.status).strip().lower() not in ('resolved', 'closed') and not is_design:
            now_utc = datetime.now(timezone.utc)
            if not ticket.taken_at:
                ticket.taken_at = now_utc
            hours = TicketService.get_sla_hours_for_ticket(ticket.priority, ticket.category)
            ticket.sla_deadline = TicketService.calculate_business_deadline(now_utc, hours=hours)
            if not ticket.first_responded_at:
                ticket.first_responded_at = now_utc
                if ticket.response_deadline:
                    dl_aware = ticket.response_deadline if ticket.response_deadline.tzinfo else ticket.response_deadline.replace(tzinfo=timezone.utc)
                    ticket.response_sla_status = 'breached' if now_utc > dl_aware else 'good'
                else:
                    ticket.response_sla_status = 'good'
        elif not ticket.assigned_to_id and not is_design:
            ticket.sla_deadline = None
            ticket.taken_at = None

        ticket.updated_at = datetime.now(timezone.utc)
        ticket.sla_status = TicketService.calculate_sla_status(
            ticket.sla_deadline,
            ticket.resolved_at,
            ticket.sla_paused_at,
            ticket.assigned_user,
            is_design=is_design,
            status=ticket.status,
            taken_at=ticket.taken_at
        )
        db.session.commit()

        # Transisi masuk Resolved via PUT -> feedback pending + email gabungan.
        if status_really_changed and str(ticket.status).strip().lower() == 'resolved':
            try:
                from app.services import feedback_service
                feedback_service.notify_ticket_resolved(ticket)
            except Exception as e:
                print(f"Failed to send resolved feedback email: {e}")

        # Transisi keluar Resolved -> feedback pending ditutup.
        if old_status_name.lower() == 'resolved' and str(ticket.status).strip().lower() != 'resolved':
            try:
                from app.services import feedback_service
                feedback_service.mark_pending_feedback_auto_closed(ticket)
                db.session.commit()
            except Exception:
                pass

        # ── Notifikasi Admin Override (best-effort, tidak memblokir update):
        # - assignee berubah: alasan dikirim ke pemilik LAMA + assignee BARU
        # - status / kategori berubah: alasan dikirim ke PEMILIK tiket saja
        if is_admin and ticket.taken_at and admin_reason:
            try:
                from app.services.notification_service import NotificationService

                assignee_changed = ticket.assigned_to_id != old_assigned_id

                # Perubahan assignee (tiket sudah diambil staff) -> dua pihak
                if assignee_changed:
                    NotificationService.notify_admin_assignee_change(
                        ticket, actor, old_assigned_id, ticket.assigned_to_id, admin_reason
                    )
                    ticket.transferred_at = datetime.now(timezone.utc)

                # Perubahan status -> pemilik tiket.
                # PENTING: jika assignee saja yang berubah, perubahan status
                # New->Assigned (atau Assigned tetap Assigned) adalah efek samping
                # oper, BUKAN override status terpisah — jangan kirim notif status ganda.
                status_changed_by_admin = ('status' in data and ticket.status != old_status_name)
                if status_changed_by_admin and not assignee_changed and ticket.assigned_to_id:
                    NotificationService.notify_admin_field_change(
                        ticket, actor, 'Status', old_status_name, ticket.status, admin_reason
                    )

                # Perubahan kategori (oleh admin) -> pemilik tiket.
                # System note untuk Ticket History sudah dibuat di blok update kategori.
                if str(ticket.category).strip() != str(old_category).strip() and ticket.assigned_to_id:
                    NotificationService.notify_admin_field_change(
                        ticket, actor, 'Kategori', old_category, ticket.category,
                        category_change_reason or admin_reason
                    )

                # Perubahan prioritas (oleh admin) -> pemilik tiket.
                # System note untuk Ticket History sudah dibuat di blok update priority.
                if str(ticket.priority).strip().lower() != str(old_priority_name).strip().lower() and ticket.assigned_to_id:
                    NotificationService.notify_admin_field_change(
                        ticket, actor, 'Prioritas', old_priority_name, ticket.priority,
                        priority_change_reason or admin_reason
                    )

                # Commit notifikasi (push hanya session.add tanpa commit)
                db.session.commit()
            except Exception as notif_err:
                db.session.rollback()
                print(f"Admin override notification failed: {notif_err}")

        # ── Notifikasi takeover oleh STAFF non-pemilik (alur Admin Override):
        # staff lain yang mengambil alih tiket WAJIB memberi alasan (divalidasi
        # di guard kepemilikan di atas). Pemilik lama harus diberi tahu supaya
        # tiket tidak hilang diam-diam dari meja kerjanya.
        if (not is_admin and actor and ticket.taken_at and admin_reason
                and old_assigned_id and ticket.assigned_to_id != old_assigned_id):
            try:
                from app.services.notification_service import NotificationService

                NotificationService.notify_admin_assignee_change(
                    ticket, actor, old_assigned_id, ticket.assigned_to_id, admin_reason,
                    actor_label='Staff'
                )
                ticket.transferred_at = datetime.now(timezone.utc)
                db.session.commit()
            except Exception as notif_err:
                db.session.rollback()
                print(f"Assignee takeover notification failed: {notif_err}")

        return ticket

    @staticmethod
    def delete_ticket(ticket_id, user_id=None):
        ticket = Ticket.query.get(ticket_id)
        if not ticket:
            return False

        # Hapus notifikasi terkait dulu — FK notifications.ticket_id tidak
        # cascade, tanpa ini DELETE tiket assigned selalu 500 (B7).
        from app.models.notification import Notification
        Notification.query.filter_by(ticket_id=ticket.id).delete(synchronize_session=False)

        # Log the activity atomically before deletion
        from app.utils.logging import log_activity
        log_activity(
            action="Ticket Deleted",
            details=f"Ticket {ticket.ticket_code} ({ticket.title}) was deleted",
            user_id=user_id,
            target_id=ticket.id,
            metadata={
                "ticket_code": ticket.ticket_code,
                "title": ticket.title,
                "submitter": ticket.submitter_name
            },
            auto_commit=False
        )

        db.session.delete(ticket)
        db.session.commit()
        return True

    @staticmethod
    def assign_ticket(ticket_id, user_id, transfer_reason=None, transferred_by_id=None):
        """Assign/take/oper tiket.

        - Take/assign biasa: user_id diisi, tiket belum punya assignee.
        - OPER (transfer): tiket sudah punya assignee (taken_at terisi) dan dioper
          ke user lain. Wajib disertai transfer_reason — alasan mengapa dioper.
          Reason tercatat sebagai note di Status History (timeline tiket).
        - Un-assign (user_id None): hanya boleh untuk tiket yang belum pernah
          diambil (taken_at kosong) dan belum selesai.
        """
        ticket = Ticket.query.get(ticket_id)
        if not ticket:
            return None, 'Ticket tidak ditemukan'

        # Guard: ticket yang sudah selesai (resolved/closed/completed) tidak bisa di-take/di-assign.
        # Harus ubah statusnya dulu dari resolved ke status lain sebelum bisa diambil.
        if user_id and ticket.status.lower() in ('resolved', 'closed', 'completed'):
            return None, f"Ticket dengan status '{ticket.status}' tidak bisa di-take/di-assign. Ubah statusnya terlebih dahulu dari '{ticket.status}' ke status lain."

        if user_id:
            user = User.query.get(user_id)
            if not user:
                return None, 'User tidak ditemukan'

            # Guard: role Management TIDAK boleh jadi assignee — view-only,
            # tidak berkaitan dengan pengerjaan tiket.
            if user.role == 'Management':
                return None, "Role Management tidak bisa menerima tiket (assignee) — Management bersifat view-only."

            prev_assignee = User.query.get(ticket.assigned_to_id) if ticket.assigned_to_id else None
            is_transfer = bool(prev_assignee) and prev_assignee.id != int(user_id)

            # ── Otoritas oper: hanya PEMILIK tiket saat ini atau Administrator
            # yang boleh mengoper/mengubah assignee. Staff lain (non-pemilik,
            # non-admin) tidak boleh mengambil alih tiket milik orang lain.
            actor = User.query.get(transferred_by_id) if transferred_by_id else None
            if prev_assignee and actor and not (
                actor.role == 'Administrator' or int(actor.id) == int(prev_assignee.id)
            ):
                return None, (
                    f"Unauthorized: tiket ini dipegang oleh '{prev_assignee.full_name}'. "
                    "Hanya pemilik tiket atau Administrator yang bisa mengoper/mengubah assignee."
                )

            # OPER (transfer) wajib ada alasan
            if is_transfer and not (transfer_reason and str(transfer_reason).strip()):
                return None, 'Alasan oper wajib diisi — jelaskan mengapa tiket ini dioper ke staff lain.'

            ticket.assigned_to_id = user_id

            # Postpone SLA deadline calculation until it is assigned (taken) - IT tickets only
            now_utc = datetime.now(timezone.utc)
            if not ticket.sla_deadline and not TicketService.is_graphic_design_ticket(ticket):
                hours = TicketService.get_sla_hours_for_ticket(ticket.priority, ticket.category)
                ticket.sla_deadline = TicketService.calculate_business_deadline(now_utc, hours=hours)
            # Set taken_at only on first assignment (marker "pernah diambil" —
            # tidak pernah direset, karena dipakai oleh LOCK status New)
            if not ticket.taken_at:
                ticket.taken_at = now_utc

            # Record first response if not yet recorded
            if not ticket.first_responded_at:
                ticket.first_responded_at = now_utc
                if ticket.response_deadline:
                    dl_aware = ticket.response_deadline if ticket.response_deadline.tzinfo else ticket.response_deadline.replace(tzinfo=timezone.utc)
                    ticket.response_sla_status = 'breached' if now_utc > dl_aware else 'good'
                else:
                    ticket.response_sla_status = 'good'

            # Timestamp oper — dipakai notification bell assignee baru
            if is_transfer:
                ticket.transferred_at = datetime.now(timezone.utc)

            # Try to find an "Assigned" status in master data, otherwise use 'Assigned'
            assigned_status = Status.query.filter(Status.name.ilike('%assigned%')).first()
            old_status_name = ticket.status
            old_status = Status.query.filter(Status.name.ilike(old_status_name)).first()
            # Status berubah (pending -> Assigned) lewat assign/oper juga harus resume/pause SLA
            TicketService._apply_sla_pause_transition(ticket, old_status, assigned_status, now_utc)
            if assigned_status:
                ticket.status = assigned_status.name
            else:
                ticket.status = 'Assigned'

            # Catat ke Status History:
            # - take biasa: "Ticket taken by X"
            # - oper: "Ticket transferred from X to Y — Reason: ..."
            author_id = transferred_by_id or user_id
            if author_id:
                if is_transfer:
                    note_content = (
                        f"<p><strong>Ticket transferred from {prev_assignee.full_name} to {user.full_name}</strong></p>"
                    )
                    if transfer_reason and str(transfer_reason).strip():
                        clean_reason = sanitize_html(str(transfer_reason).strip())
                        note_content += f"<p><em>Reason:</em> {clean_reason}</p>"
                    if old_status_name != ticket.status:
                        note_content += f"<p><small>Status changed from {old_status_name} to {ticket.status}</small></p>"
                else:
                    note_content = f"<p><strong>Ticket taken by {user.full_name}</strong></p>"
                    if old_status_name != ticket.status:
                        note_content += f"<p><small>Status changed from {old_status_name} to {ticket.status}</small></p>"

                TicketService.add_note(
                    ticket_id=ticket.id,
                    content=note_content,
                    author_id=author_id,
                    is_internal=True,
                    is_system_note=True
                )

            # ── Notifikasi in-app:
            # - take biasa        -> assignee baru: "assigned"
            # - oper sesama staff -> assignee baru: "transferred"
            # - oper OLEH ADMIN   -> pemilik LAMA: "admin_override" (alasan admin)
            #                       + assignee baru: "transferred"
            try:
                from app.services.notification_service import NotificationService
                actor = User.query.get(transferred_by_id) if transferred_by_id else None
                if is_transfer and actor and actor.role == 'Administrator' and prev_assignee:
                    # Admin mengoper tiket: kirim notifikasi khusus admin override ke kedua pihak (pemilik lama & assignee baru)
                    NotificationService.notify_admin_assignee_change(
                        ticket, actor, prev_assignee.id, user.id,
                        transfer_reason or '(tanpa alasan)'
                    )
                else:
                    NotificationService.notify_assigned(ticket, user, transfer_reason if is_transfer else None)
            except Exception as notif_err:
                print(f"Notification push failed: {notif_err}")
        else:
            # Un-assign: hanya boleh untuk tiket yang BELUM PERNAH diambil
            # (taken_at kosong). Tiket yang sudah pernah diambil harus dioper,
            # bukan dilepas kembali ke pool New.
            if ticket.taken_at:
                return None, "Tiket ini sudah pernah diambil dan tidak bisa dilepas kembali ke pool unassigned. Gunakan fitur oper (assign ke staff lain dengan alasan)."
            if ticket.status.lower() != 'new':
                return None, f"Tiket dengan status '{ticket.status}' tidak bisa dilepas ke unassigned — hanya tiket New yang boleh unassigned. Kembalikan statusnya ke New dulu bila memang belum dikerjakan."
            ticket.assigned_to_id = None
            if not TicketService.is_graphic_design_ticket(ticket):
                ticket.sla_deadline = None
                ticket.sla_status = 'good'
            ticket.taken_at = None
            # Revert to default status
            default_status = Status.query.filter_by(is_default=True).first()
            ticket.status = default_status.name if default_status else 'New'

        ticket.updated_at = datetime.now(timezone.utc)
        db.session.commit()
        return ticket, None

    @staticmethod
    def update_ticket_status(ticket_id, status, resolution_summary=None, resolved_at_str=None, reason=None, user_id=None, resolution_image_url=None):
        ticket = Ticket.query.get(ticket_id)
        if not ticket:
            return None

        # ── Guard: Waktu penyelesaian (resolved at) tidak boleh di masa depan
        if str(status).strip().lower() in ('resolved', 'closed') and resolved_at_str:
            try:
                clean_rs = str(resolved_at_str).replace('Z', '+00:00')
                dt_val = datetime.fromisoformat(clean_rs)
                now_utc = datetime.now(timezone.utc)
                if dt_val.tzinfo is not None:
                    if dt_val > now_utc + timedelta(minutes=2):
                        raise ValueError("Waktu penyelesaian (resolved at) tidak boleh di masa depan.")
                else:
                    if dt_val > datetime.utcnow() + timedelta(minutes=2):
                        raise ValueError("Waktu penyelesaian (resolved at) tidak boleh di masa depan.")
            except ValueError as ve:
                if "masa depan" in str(ve):
                    raise ve

        # ── Bisnis rule (LOCK New): tiket yang PERNAH diambil/di-assign
        # (indikator: taken_at terisi) TIDAK BOLEH dikembalikan ke status "New".
        # Jalur untuk berpindah tangan adalah OPER (assign ke staff lain dgn reason).
        if ticket.taken_at and ticket.status.lower() != 'new' and str(status).strip().lower() == 'new':
            raise ValueError(
                "Tiket yang sudah pernah diambil/di-assign tidak bisa dikembalikan ke status 'New'. "
                "Gunakan fitur oper: assign tiket ini ke staff lain (dengan alasan) jika ingin berpindah tangan."
            )

        # ── Admin override guard: Admin mengubah status tiket milik staff
        # (sudah diambil/di-assign) -> alasan WAJIB, dikirim sebagai notif ke pemilik.
        actor = User.query.get(user_id) if user_id else None
        is_admin = bool(actor) and actor.role == 'Administrator'
        old_status_name_snap = ticket.status

        # ── Otoritas kepemilikan: hanya Admin atau PEMILIK tiket saat ini yang
        # boleh mengubah status. Staff non-pemilik (sudah mengoper) DILARANG.
        if actor and not is_admin and ticket.assigned_to_id:
            if int(actor.id) != int(ticket.assigned_to_id):
                raise ValueError(
                    f"Unauthorized: tiket ini sudah dipegang/dioper ke "
                    f"'{ticket.assigned_user.full_name if ticket.assigned_user else 'staff lain'}'. "
                    "Hanya pemilik tiket atau Administrator yang bisa mengubah status."
                )

        if is_admin and ticket.taken_at and ticket.assigned_to_id and old_status_name_snap != status:
            is_resolved_target = str(status).strip().lower() in ('resolved', 'closed')
            has_summary = resolution_summary and str(resolution_summary).strip()
            if not (reason and str(reason).strip()):
                if is_resolved_target and has_summary:
                    reason = str(resolution_summary).strip()
                else:
                    raise ValueError(
                        "Alasan wajib diisi: Admin mengubah status tiket yang sedang dipegang staff. "
                        "Alasan akan dikirim sebagai notifikasi ke pemilik tiket."
                    )

        # ── Status berubah pada tiket taken oleh PEMILIK (non-admin) ->
        # alasan WAJIB (cermin update_ticket). Resolved/Closed dikecualikan
        # (summary berfungsi sebagai alasan; UI resolve selalu minta summary).
        if (not is_admin and ticket.taken_at and ticket.assigned_to_id
                and old_status_name_snap.lower() != str(status).strip().lower()
                and str(status).strip().lower() not in ('resolved', 'closed')):
            if not (reason and str(reason).strip()):
                raise ValueError(
                    "Alasan wajib diisi: mengubah status tiket yang sudah diambil/di-assign. "
                    "Alasan akan tercatat di Ticket History."
                )

        # Handle SLA Pausing - Hanya berlaku untuk tiket IT, TIDAK berlaku untuk tiket Graphic Design
        old_status_name = ticket.status
        old_status = Status.query.filter(Status.name.ilike(old_status_name)).first()
        new_status = Status.query.filter(Status.name.ilike(status)).first()
        is_design_status = TicketService.is_graphic_design_ticket(ticket)
        
        # Handle SLA Pausing
        TicketService._apply_sla_pause_transition(ticket, old_status, new_status)

        # Record first response if transitioning from New to active working state
        if not ticket.first_responded_at and str(old_status_name).strip().lower() == 'new' and str(status).strip().lower() != 'new':
            now_utc = datetime.now(timezone.utc)
            ticket.first_responded_at = now_utc
            if ticket.response_deadline:
                dl_aware = ticket.response_deadline if ticket.response_deadline.tzinfo else ticket.response_deadline.replace(tzinfo=timezone.utc)
                ticket.response_sla_status = 'breached' if now_utc > dl_aware else 'good'
            else:
                ticket.response_sla_status = 'good'
            
        # Log status change as note if status actually changed — tidy Reason.
        # KHUSUS transisi ke Resolved/Closed: format "Ticket resolved on <tanggal resolved>"
        # TANPA reason (alasan sudah ada di Resolution Summary), dan created_at note
        # mengikuti tanggal resolved custom (resolvedAt) bila diisi.
        if old_status_name != status and user_id:
            is_resolved_transition = str(status).strip().lower() in ('resolved', 'closed')
            resolved_note_at = None

            if is_resolved_transition:
                # Hitung resolved_at final (custom atau now) untuk timestamp note
                if resolved_at_str:
                    try:
                        clean_rs = resolved_at_str.replace('Z', '+00:00')
                        resolved_note_at = datetime.fromisoformat(clean_rs)
                    except ValueError:
                        resolved_note_at = None
                resolved_display = (
                    resolved_note_at.strftime('%d %b %Y %H:%M UTC') if resolved_note_at
                    else datetime.now(timezone.utc).strftime('%d %b %Y %H:%M UTC')
                )
                note_content = f"<p><strong>Ticket resolved on {resolved_display}</strong></p>"
                TicketService.add_note(
                    ticket_id=ticket.id,
                    content=note_content,
                    author_id=user_id,
                    is_internal=True,
                    is_system_note=True,
                    created_at=resolved_note_at,
                )
            else:
                note_content = f"<p><strong>Status changed from {old_status_name} to {status}</strong></p>"
                if reason and str(reason).strip():
                    clean_reason = sanitize_html(str(reason).strip())
                    note_content += f"<p><em>Reason:</em> {clean_reason}</p>"
                    
                TicketService.add_note(
                    ticket_id=ticket.id,
                    content=note_content,
                    author_id=user_id,
                    is_internal=True,
                    is_system_note=True
                )

        ticket.status = status

        # Tandai selesai untuk SEMUA status grup done (Resolved/Closed/Completed/
        # custom) — dulu hanya 'resolved' yang set resolved_at sehingga tiket Closed/
        # Completed hilang dari avg resolution & garis resolved di trend.
        from app.services.master_data_service import _infer_filter_group as _infer_group
        _master = Status.query.filter(db.func.lower(Status.name) == status.lower()).first()
        if _master is not None:
            _entering_group = _master.filter_group or _infer_group(_master.name, _master.is_default)
        else:
            _entering_group = _infer_group(status, False)
        _is_done_status = _entering_group == 'done'

        # Status lama masuk grup done? (resolved_at hanya di-stamp saat TRANSISI
        # non-done -> done; Resolved->Closed / Resolved->Resolved tidak menimpa).
        _old_master = Status.query.filter(db.func.lower(Status.name) == str(old_status_name_snap).lower()).first()
        if _old_master is not None:
            _old_group = _old_master.filter_group or _infer_group(_old_master.name, _old_master.is_default)
        else:
            _old_group = _infer_group(old_status_name_snap, False)
        _was_done = _old_group == 'done'

        if _is_done_status and (not _was_done or not ticket.resolved_at):
            # Masuk (atau re-enter setelah reopen) grup done: stamp waktu selesai.
            # Custom resolvedAt dari UI dipakai bila ada, selain itu now (UTC naive)
            # juga wajib lolos validasi jam kerja.
            dt_parsed = (
                datetime.fromisoformat(str(resolved_at_str).replace('Z', '+00:00'))
                if resolved_at_str else datetime.now(timezone.utc)
            )
            ticket.resolved_at = TicketService.validate_resolved_at_working_hours(dt_parsed)

        if status.lower() == 'resolved':
            if resolution_summary:
                ticket.resolution_summary = resolution_summary
            if resolution_image_url:
                ticket.resolution_image_url = resolution_image_url
            if ticket.resolved_at:
                # SLA membeku di momen resolved (bukan saat transisi diproses),
                # sehingga sisa SLA saat reopen = sisa saat tiket di-resolve.
                ticket.sla_paused_at = ticket.resolved_at


        # Auto-assign: tiap perubahan status ke non-New berarti aktor mengambil
        # alih tiket — unassigned -> assignee = aktor. (Status New = pool.)
        _status_moved = old_status_name_snap.lower() != str(status).strip().lower()
        if (_status_moved and str(status).strip().lower() != 'new'
                and _auto_assign_resolver(ticket, actor)):
            TicketService.add_note(
                ticket_id=ticket.id,
                content=f"<p><strong>Otomatis di-assign ke '{actor.full_name}' saat mengubah status ke '{status}'</strong></p>",
                author_id=user_id,
                is_internal=True,
                is_system_note=True
            )

        # Guard: Tiket yang sudah di-assign tapi belum memiliki SLA deadline wajib diinisialisasi
        is_design_status = TicketService.is_graphic_design_ticket(ticket)
        if ticket.assigned_to_id and not ticket.sla_deadline and str(status).strip().lower() not in ('resolved', 'closed') and not is_design_status:
            now_utc = datetime.now(timezone.utc)
            if not ticket.taken_at:
                ticket.taken_at = now_utc
            hours = TicketService.get_sla_hours_for_ticket(ticket.priority, ticket.category)
            ticket.sla_deadline = TicketService.calculate_business_deadline(now_utc, hours=hours)
            if not ticket.first_responded_at:
                ticket.first_responded_at = now_utc
                if ticket.response_deadline:
                    dl_aware = ticket.response_deadline if ticket.response_deadline.tzinfo else ticket.response_deadline.replace(tzinfo=timezone.utc)
                    ticket.response_sla_status = 'breached' if now_utc > dl_aware else 'good'
                else:
                    ticket.response_sla_status = 'good'
        elif not ticket.assigned_to_id and not is_design_status:
            ticket.sla_deadline = None
            ticket.taken_at = None

        ticket.updated_at = datetime.now(timezone.utc)
        ticket.sla_status = TicketService.calculate_sla_status(
            ticket.sla_deadline,
            ticket.resolved_at,
            ticket.sla_paused_at,
            ticket.assigned_user,
            is_design=is_design_status,
            status=status,
            taken_at=ticket.taken_at
        )
        db.session.commit()

        if status.lower() == 'resolved' and old_status_name_snap.lower() != 'resolved':
            try:
                from app.services import feedback_service
                feedback_service.notify_ticket_resolved(ticket)
            except Exception as e:
                print(f"Failed to send resolved feedback email: {e}")

        # Transisi keluar Resolved (mis. staff menutup manual tanpa menunggu
        # feedback, atau me-reopen lewat dropdown): feedback pending ditutup.
        if old_status_name_snap.lower() == 'resolved' and status.lower() != 'resolved':
            try:
                from app.services import feedback_service
                feedback_service.mark_pending_feedback_auto_closed(ticket)
                db.session.commit()
            except Exception:
                pass

        if str(status).strip().lower() in ('resolved', 'closed', 'completed'):
            try:
                from app.models.notification import Notification
                Notification.query.filter(
                    Notification.ticket_id == ticket.id,
                    Notification.type.in_(['sla_warning', 'sla_breached', 'deadline_warning', 'deadline_breached']),
                    Notification.is_read == False
                ).update({'is_read': True}, synchronize_session=False)
                db.session.commit()
            except Exception:
                pass

        # ── Notifikasi Admin Override (via endpoint /status):
        # Admin mengubah status tiket milik staff -> alasan dikirim ke PEMILIK tiket.
        if is_admin and ticket.taken_at and ticket.assigned_to_id and old_status_name_snap != ticket.status:
            try:
                from app.services.notification_service import NotificationService
                NotificationService.notify_admin_field_change(
                    ticket, actor, 'Status', old_status_name_snap, ticket.status,
                    reason or '(tanpa alasan)'
                )
                db.session.commit()
            except Exception as notif_err:
                db.session.rollback()
                print(f"Admin override notification failed: {notif_err}")

        return ticket

    @staticmethod
    def add_note(ticket_id, content, author_id, is_internal=False, image_url=None, is_system_note=False, created_at=None):
        ticket = Ticket.query.get(ticket_id)
        if not ticket:
            return None

        # System-generated notes (status changes) keep safe HTML formatting
        # User-written notes get all HTML stripped
        cleaned = sanitize_html(content, allowed_tags=NOTE_ALLOWED_TAGS if is_system_note else None)

        note = TicketNote(
            ticket_id=ticket_id,
            content=cleaned,
            author_id=author_id,
            image_url=image_url,
            is_internal=is_internal,
            **({"created_at": created_at} if created_at is not None else {})
        )
        
        db.session.add(note)

        # Record first response if an Agent/Admin writes a note on an unresponded ticket
        if not is_system_note and author_id and not ticket.first_responded_at:
            author = User.query.get(author_id)
            if author and getattr(author, 'role', None) in ('Agent', 'Administrator'):
                now_utc = datetime.now(timezone.utc)
                ticket.first_responded_at = now_utc
                if ticket.response_deadline:
                    dl_aware = ticket.response_deadline if ticket.response_deadline.tzinfo else ticket.response_deadline.replace(tzinfo=timezone.utc)
                    ticket.response_sla_status = 'breached' if now_utc > dl_aware else 'good'
                else:
                    ticket.response_sla_status = 'good'

        ticket.updated_at = datetime.now(timezone.utc)
        db.session.commit()
        return note

    @staticmethod
    @staticmethod
    def get_badge_counts(team_id=None, team_ids=None):
        """Badge segmented halaman Tickets saja — satu query GROUP BY status.

        Snapshot semua waktu atas scope daftar (team + kategori
        non-Development). Halaman Tickets hanya butuh angka ini; memanggil
        get_stats penuh (tren, breakdown, rata-rata resolusi) untuk itu
        membuat menu Tickets lambat. Grup mengikuti filter_group master +
        infer nama; 'closed'/'completed' selalu grup done.
        """
        from app.services.master_data_service import _infer_filter_group
        base_query = Ticket.query.filter(Ticket.category != DEV_CATEGORY)
        if team_id is not None:
            base_query = base_query.filter(Ticket.team_id == team_id)
        elif team_ids is not None:
            base_query = base_query.filter(Ticket.team_id.in_(team_ids))
        group_map = {}
        for st in Status.query.all():
            group_map[str(st.name).strip().lower()] = (
                st.filter_group or _infer_filter_group(st.name, st.is_default)
            )
        group_map['closed'] = 'done'
        group_map['completed'] = 'done'
        badge_counts = {'all': 0, 'new': 0, 'progress': 0, 'done': 0, 'pending': 0}
        badge_rows = base_query.with_entities(
            db.func.lower(Ticket.status), db.func.count(Ticket.id)
        ).group_by(db.func.lower(Ticket.status)).all()
        for status_name, count in badge_rows:
            key = str(status_name or '').strip().lower()
            group = group_map.get(key) or _infer_filter_group(key)
            if group not in badge_counts:
                group = 'progress'
            badge_counts[group] += count
            badge_counts['all'] += count
        return badge_counts

    def get_stats(user_id=None, days=7, start=None, end=None, team_id=None, team_ids=None):
        """Get ticket statistics for dashboard, optionally filtered by user/team."""
        base_query = Ticket.query.filter(Ticket.category != DEV_CATEGORY)
        if team_id is not None:
            base_query = base_query.filter(Ticket.team_id == team_id)
        elif team_ids is not None:
            base_query = base_query.filter(Ticket.team_id.in_(team_ids))
        if user_id:
            base_query = base_query.filter(Ticket.assigned_to_id == user_id)
            
        total = base_query.count()
        # Grup status mengikuti filter_group master data (sinkron dengan 3 tombol
        # segmented filter Tickets: New / Progress / Done). Fallback infer dari nama.
        from app.services.master_data_service import _infer_filter_group
        all_statuses = Status.query.all()
        
        new_status_names = []
        progress_status_names = []
        done_status_names = []
        pending_status_names = []
        for s in all_statuses:
            group = s.filter_group or _infer_filter_group(s.name, s.is_default)
            if group == 'new':
                new_status_names.append(s.name.lower())
            elif group == 'done':
                done_status_names.append(s.name.lower())
            elif group == 'pending':
                pending_status_names.append(s.name.lower())
            else:
                progress_status_names.append(s.name.lower())
        
        new = base_query.filter(db.func.lower(Ticket.status).in_(new_status_names)).count() if new_status_names else 0
        resolved = base_query.filter(db.func.lower(Ticket.status).in_(done_status_names)).count() if done_status_names else 0
        # Progress badge = tiket dengan status grup progress
        worked_on = base_query.filter(db.func.lower(Ticket.status).in_(progress_status_names)).count() if progress_status_names else 0
        # Pending badge = tiket dengan status grup pending
        pending = base_query.filter(db.func.lower(Ticket.status).in_(pending_status_names)).count() if pending_status_names else 0
        # Open = semua tiket yang belum selesai (total - done). Dinamis mengikuti
        # master — dulu hardcode ['new','assign',...] (typo, hilang Triaged/Pending).
        open_count = total - resolved
        assigned = total - new - resolved

        # Jendela eksplisit start/end (ISO YYYY-MM-DD, maks 366 hari) untuk mode
        # 1 bulan/quarter. Batas hari zona pelaporan (REPORT_TIMEZONE, default
        # Asia/Jakarta) agar selaras dengan tren. Parsing berhasil (window_ok,
        # walau rentang kosong seperti quarter future) -> breakdown kategori/
        # departemen/priority, tren, DAN kartu KPI dibatasi jendela; snapshot
        # status donut (new/workedOn/pending/assigned) tetap kondisi terkini.
        # Format salah -> jendela diabaikan (perilaku lama).
        report_tz = _report_tz()
        (window_start_utc, window_end_utc, window_ok, start_d, end_d,
         today) = _parse_window_bounds(start, end, days, report_tz)

        def _in_window(query):
            return _apply_window(query, window_ok, window_start_utc, window_end_utc)

        # Kohort KPI: kartu Total/Open dihitung dari tiket yang DIBUAT dalam
        # jendela (open = kohort yang statusnya masih belum done). Kartu
        # Resolved dihitung dari tiket yang DISELESAIKAN (resolved_at) dalam
        # jendela tanpa memandang tanggal dibuatnya — selaras garis tren.
        total, resolved, open_count, cohort_q = _calculate_cohort_kpi(
            base_query, window_ok, window_start_utc, window_end_utc, done_status_names
        )

        # Badge segmented halaman Tickets: snapshot SEMUA WAKTU atas scope yang
        # sama persis dengan daftar (team + kategori non-Development), TANPA
        # jendela — badge harus cocok dengan isi daftar di setiap tombol grup.
        # Grup mengikuti filter_group master + infer nama; 'closed'/'completed'
        # selalu grup done walau belum/tidak ada di master.
        badge_counts = TicketService.get_badge_counts(team_id=team_id, team_ids=team_ids) if not user_id else None
        if badge_counts is None:
            # Stats personal: badge mengikuti scope user seperti sebelumnya.
            badge_counts = {'all': 0, 'new': 0, 'progress': 0, 'done': 0, 'pending': 0}
            _gm = {str(x.name).strip().lower(): (x.filter_group or _infer_filter_group(x.name, x.is_default)) for x in all_statuses}
            _gm['closed'] = 'done'; _gm['completed'] = 'done'
            for _sn, _c in base_query.with_entities(db.func.lower(Ticket.status), db.func.count(Ticket.id)).group_by(db.func.lower(Ticket.status)).all():
                _k = str(_sn or '').strip().lower()
                _g = _gm.get(_k) or _infer_filter_group(_k)
                if _g not in badge_counts: _g = 'progress'
                badge_counts[_g] += _c; badge_counts['all'] += _c
        
        # SLA stats (kohort jendela bila window_ok)
        sla_base = cohort_q if cohort_q is not None else base_query
        breached = sla_base.filter_by(sla_status='breached').count()
        warning = sla_base.filter_by(sla_status='warning').count()
        
        # Priority breakdown (tiket BELUM selesai, DIBUAT dalam jendela bila ada)
        # — dinamis GROUP BY agar priority custom dari master ikut terhitung.
        prio_query = db.session.query(
            db.func.lower(Ticket.priority), db.func.count(Ticket.id)
        ).filter(Ticket.category != DEV_CATEGORY)
        if team_id is not None:
            prio_query = prio_query.filter(Ticket.team_id == team_id)
        elif team_ids is not None:
            prio_query = prio_query.filter(Ticket.team_id.in_(team_ids))
        if user_id:
            prio_query = prio_query.filter(Ticket.assigned_to_id == user_id)
        if done_status_names:
            prio_query = prio_query.filter(db.func.lower(Ticket.status).notin_(done_status_names))
        prio_query = _in_window(prio_query)
        by_priority = {name: count for name, count in prio_query.group_by(db.func.lower(Ticket.priority)).all() if name}

        # Category breakdown (tiket DIBUAT dalam jendela bila ada)
        cats_query = db.session.query(Ticket.category, db.func.count(Ticket.id)).filter(Ticket.category != DEV_CATEGORY)
        if team_id is not None:
            cats_query = cats_query.filter(Ticket.team_id == team_id)
        elif team_ids is not None:
            cats_query = cats_query.filter(Ticket.team_id.in_(team_ids))
        if user_id:
            cats_query = cats_query.filter(Ticket.assigned_to_id == user_id)
        cats_query = _in_window(cats_query)
        cats = cats_query.group_by(Ticket.category).all()
        by_category = {cat: count for cat, count in cats if cat}

        # Department breakdown (tiket DIBUAT dalam jendela bila ada)
        depts_query = db.session.query(Ticket.submitter_department, db.func.count(Ticket.id)).filter(Ticket.category != DEV_CATEGORY)
        if team_id is not None:
            depts_query = depts_query.filter(Ticket.team_id == team_id)
        elif team_ids is not None:
            depts_query = depts_query.filter(Ticket.team_id.in_(team_ids))
        if user_id:
            depts_query = depts_query.filter(Ticket.assigned_to_id == user_id)
        depts_query = _in_window(depts_query)
        depts = depts_query.group_by(Ticket.submitter_department).all()
        by_department = {dept: count for dept, count in depts if dept}

        # Trend data harian — batas hari zona pelaporan agar sesuai hari yang
        # dilihat user. `days` dari query param (default 7, maks 90). Tanpa
        # jendela valid -> loop N hari terakhir (legacy). Jendela kosong
        # (start > end, mis. quarter future) -> tren kosong, bukan fallback.
        if not window_ok:
            trend_days = [today - timedelta(days=i) for i in range(max(1, days) - 1, -1, -1)]
        elif end_d >= start_d:
            span = min((end_d - start_d).days + 1, 366)
            trend_days = [start_d + timedelta(days=i) for i in range(span) if start_d + timedelta(days=i) <= today]
        else:
            trend_days = []
        trend = _build_trend(base_query, trend_days, report_tz)
        
        # Avg dihitung dari tiket yang DISELESAIKAN dalam jendela (resolved_at,
        # selaras definisi kartu Resolved) — termasuk tiket lama yang selesai
        # dalam periode. Tanpa jendela: seluruh tiket done (legacy).
        # (basis taken_at fallback created_at, sama seperti legacy).
        if window_ok:
            resolved_all = base_query.filter(
                db.func.lower(Ticket.status).in_(done_status_names),
                Ticket.resolved_at >= window_start_utc,
                Ticket.resolved_at <= window_end_utc,
            ).with_entities(
                Ticket.resolved_at, Ticket.updated_at,
                Ticket.taken_at, Ticket.created_at,
            ).all() if done_status_names else []
        else:
            resolved_all_q = Ticket.query.filter(Ticket.category != DEV_CATEGORY).filter(db.func.lower(Ticket.status).in_(done_status_names))
            if team_id is not None:
                resolved_all_q = resolved_all_q.filter(Ticket.team_id == team_id)
            elif team_ids is not None:
                resolved_all_q = resolved_all_q.filter(Ticket.team_id.in_(team_ids))
            if user_id:
                resolved_all_q = resolved_all_q.filter(Ticket.assigned_to_id == user_id)
            resolved_all = resolved_all_q.with_entities(
                Ticket.resolved_at, Ticket.updated_at,
                Ticket.taken_at, Ticket.created_at,
            ).all()
        res_times = []
        for t in resolved_all:
            # Akhir: resolved_at, fallback updated_at (Closed/Completed lama tak set
            # resolved_at). Awal: taken_at, fallback created_at. Samakan ke naive UTC.
            end_time = t.resolved_at or t.updated_at
            start_time = t.taken_at or t.created_at
            if getattr(end_time, 'tzinfo', None) is not None:
                end_time = end_time.astimezone(timezone.utc).replace(tzinfo=None)
            if start_time and getattr(start_time, 'tzinfo', None) is not None:
                start_time = start_time.astimezone(timezone.utc).replace(tzinfo=None)
            if end_time and start_time:
                biz_mins = TicketService.calculate_business_duration_minutes(start_time, end_time)
                if biz_mins >= 0:
                    res_times.append(biz_mins / 60.0)
        
        avg_res_time = sum(res_times) / len(res_times) if res_times else 0
        
        return {
            'total': total,
            'open': open_count,
            'new': new,
            'assigned': assigned,
            'resolved': resolved,
            'workedOn': worked_on,
            'pending': pending,
            'avgResolutionTime': round(avg_res_time, 1),
            'sla': {
                'breached': breached,
                'warning': warning,
                'healthy': total - breached - warning
            },
            'byPriority': by_priority,
            'byCategory': by_category,
            'byDepartment': by_department,
            'trend': trend,
            'badgeCounts': badge_counts
        }
