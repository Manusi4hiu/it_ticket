from flask import Blueprint, request, jsonify
from app.models.system_log import SystemLog
from app.models.team import Team
from app.models.master_data import Department
from app.utils.decorators import admin_required
from app.services.master_data_service import MasterDataService

settings_bp = Blueprint('settings', __name__)

# ── Cache master data untuk loader detail tiket ─────────────────────────────
# Loader detail dulu menembak 6 request (tiket + agents + priorities +
# statuses + categories + holidays); master data nyaris tidak berubah tetapi
# ikut mengantre di slot gunicorn yang sedikit. Endpoint gabungan
# /ticket-detail-meta mengembalikan semuanya dalam 1 request, dan bagian
# master-nya di-cache per proses maksimal 60 detik. Cache dibuang seketika
# bila ada mutasi master lewat blueprint ini (after_request di bawah);
# worker lain menyusul maksimal 60 detik (TTL). Agents TIDAK di-cache karena
# memuat presence/break yang berubah-ubah.
import copy as _copy
import threading as _threading
import time as _time

_MASTER_CACHE_TTL_SECONDS = 60
_master_cache = {'expires_at': 0.0, 'data': None}
_master_cache_lock = _threading.Lock()


def _invalidate_master_cache():
    with _master_cache_lock:
        _master_cache['expires_at'] = 0.0
        _master_cache['data'] = None


@settings_bp.after_request
def _invalidate_master_cache_on_mutation(response):
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and response.status_code < 300:
        _invalidate_master_cache()
    return response


def _master_data_cached():
    now = _time.monotonic()
    with _master_cache_lock:
        if _master_cache['data'] is not None and now < _master_cache['expires_at']:
            return _copy.deepcopy(_master_cache['data'])
    data = {
        'priorities': [p.to_dict() for p in MasterDataService.get_priorities()],
        'statuses': [s.to_dict() for s in MasterDataService.get_statuses()],
        'categories': [c.to_dict() for c in MasterDataService.get_categories()],
        'holidays': [h.to_dict() for h in MasterDataService.get_holidays()],
        'teams': [t.to_dict() for t in Team.query.order_by(Team.name).all()],
        'departments': [d.to_dict() for d in Department.query.order_by(Department.name).all()],
    }
    with _master_cache_lock:
        _master_cache['data'] = data
        _master_cache['expires_at'] = _time.monotonic() + _MASTER_CACHE_TTL_SECONDS
    return _copy.deepcopy(data)


def _agents_for_detail(current_user):
    """Daftar agents dengan scoping team yang sama seperti GET /users/agents."""
    from app.services.user_service import UserService
    from app.utils.permissions import get_user_team_ids, is_administrator

    users = UserService.get_agents()
    if not is_administrator(current_user):
        ids = get_user_team_ids(current_user)
        users = [u for u in users if any(t.id in ids for t in u.teams)]
    return [{
        'id': u.id,
        'name': u.full_name,
        'username': u.username,
        'email': u.email,
        'phone': u.phone,
        'isActive': u.is_active if u.is_active is not None else True,
        'isOnBreak': u.is_on_break or False,
        'presenceStatus': u.to_dict().get('presenceStatus', 'online'),
        'customStatusMessage': u.to_dict().get('customStatusMessage'),
        'teams': [{'id': t.id, 'name': t.name, 'code': t.code} for t in u.teams],
    } for u in users]


@settings_bp.route('/ticket-detail-meta', methods=['GET'])
def get_ticket_detail_meta():
    """Master data + agents untuk halaman detail tiket dalam satu request.

    Tamu (tanpa login, mode tracking publik) hanya menerima statuses —
    sama seperti loader lama yang melewatkan endpoint khusus staff.
    """
    from flask_jwt_extended import verify_jwt_in_request, get_jwt_identity
    from app.utils.permissions import get_current_user

    current_user = None
    try:
        verify_jwt_in_request(optional=True)
        if get_jwt_identity():
            current_user = get_current_user()
    except Exception:
        current_user = None

    master = _master_data_cached()
    if not current_user:
        return jsonify({'success': True, 'data': {
            'agents': [],
            'priorities': [],
            'statuses': master['statuses'],
            'categories': [],
            'holidays': [],
            'teams': [],
            'departments': [],
        }})
    return jsonify({'success': True, 'data': {
        'agents': _agents_for_detail(current_user),
        'priorities': master['priorities'],
        'statuses': master['statuses'],
        'categories': master['categories'],
        'holidays': master['holidays'],
        'teams': master['teams'],
        'departments': master['departments'],
    }})

# --- TEAMS ---

@settings_bp.route('/teams', methods=['GET'])
def get_teams():
    teams = Team.query.order_by(Team.name).all()
    return jsonify({'success': True, 'data': [t.to_dict() for t in teams]})

@settings_bp.route('/teams', methods=['POST'])
@admin_required
def create_team():
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'error': 'No data provided'}), 400
    if not data.get('name') or not data.get('code'):
        return jsonify({'success': False, 'error': 'name dan code diperlukan'}), 400
    if Team.query.filter_by(code=data['code']).first():
        return jsonify({'success': False, 'error': 'Team code sudah ada'}), 400
    team = Team(
        name=data['name'],
        code=data['code'],
        slug=data.get('slug'),
        description=data.get('description'),
        is_active=data.get('isActive', True),
    )
    from app import db
    db.session.add(team)
    db.session.commit()
    return jsonify({'success': True, 'data': team.to_dict()})

@settings_bp.route('/teams/<int:id>', methods=['PUT'])
@admin_required
def update_team(id):
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'error': 'No data provided'}), 400
    team = Team.query.get(id)
    if not team:
        return jsonify({'success': False, 'error': 'Team not found'}), 404
    if 'name' in data: team.name = data['name']
    if 'code' in data: team.code = data['code']
    if 'slug' in data: team.slug = data['slug']
    if 'description' in data: team.description = data['description']
    if 'isActive' in data: team.is_active = data['isActive']
    from app import db
    db.session.commit()
    return jsonify({'success': True, 'data': team.to_dict()})

@settings_bp.route('/teams/<int:id>', methods=['DELETE'])
@admin_required
def delete_team(id):
    from app import db
    from app.models.ticket import Ticket
    team = db.session.get(Team, id)
    if not team:
        return jsonify({'success': False, 'error': 'Team not found'}), 404
    # Safety: jangan hapus team yang masih memiliki tiket
    ticket_count = Ticket.query.filter_by(team_id=id).count()
    if ticket_count > 0:
        return jsonify({
            'success': False,
            'error': f'Team masih memiliki {ticket_count} tiket. Pindahkan atau hapus tiket terlebih dahulu.'
        }), 409
    # Safety: jangan hapus team yang masih memiliki anggota (cegah FK user_teams error)
    member_count = len(team.members)
    if member_count > 0:
        return jsonify({
            'success': False,
            'error': f'Team masih memiliki {member_count} anggota. Keluarkan semua anggota terlebih dahulu.'
        }), 409
    db.session.delete(team)
    db.session.commit()
    return jsonify({'success': True})

# --- CATEGORIES ---

@settings_bp.route('/categories', methods=['GET'])
def get_categories():
    categories = MasterDataService.get_categories()
    return jsonify({'success': True, 'data': [c.to_dict() for c in categories]})

@settings_bp.route('/categories', methods=['POST'])
@admin_required
def create_category():
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    category, error = MasterDataService.create_category(data)
    if error:
        return jsonify({'success': False, 'error': error}), 400

    return jsonify({'success': True, 'data': category.to_dict()})

@settings_bp.route('/categories/<id>', methods=['PUT'])
@admin_required
def update_category(id):
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    category, error = MasterDataService.update_category(id, data)
    if error:
        return jsonify({'success': False, 'error': error}), 400 if error != 'Category not found' else 404

    return jsonify({'success': True, 'data': category.to_dict()})

@settings_bp.route('/categories/<id>', methods=['DELETE'])
@admin_required
def delete_category(id):
    success = MasterDataService.delete_category(id)
    if not success:
        return jsonify({'success': False, 'error': 'Category not found'}), 404
    return jsonify({'success': True})

# --- OUTPUTS ---

@settings_bp.route('/outputs', methods=['GET'])
def get_outputs():
    outputs = MasterDataService.get_outputs()
    return jsonify({'success': True, 'data': [o.to_dict() for o in outputs]})

@settings_bp.route('/outputs', methods=['POST'])
@admin_required
def create_output():
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    output, error = MasterDataService.create_output(data)
    if error:
        return jsonify({'success': False, 'error': error}), 400

    return jsonify({'success': True, 'data': output.to_dict()})

@settings_bp.route('/outputs/<id>', methods=['PUT'])
@admin_required
def update_output(id):
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    output, error = MasterDataService.update_output(id, data)
    if error:
        return jsonify({'success': False, 'error': error}), 400 if error != 'Output not found' else 404

    return jsonify({'success': True, 'data': output.to_dict()})

@settings_bp.route('/outputs/<id>', methods=['DELETE'])
@admin_required
def delete_output(id):
    success = MasterDataService.delete_output(id)
    if not success:
        return jsonify({'success': False, 'error': 'Output not found'}), 404
    return jsonify({'success': True})

# --- PRIORITIES ---

@settings_bp.route('/priorities', methods=['GET'])
def get_priorities():
    priorities = MasterDataService.get_priorities()
    return jsonify({'success': True, 'data': [p.to_dict() for p in priorities]})

@settings_bp.route('/priorities', methods=['POST'])
@admin_required
def create_priority():
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    priority, error = MasterDataService.create_priority(data)
    if error:
        return jsonify({'success': False, 'error': error}), 400

    return jsonify({'success': True, 'data': priority.to_dict()})

@settings_bp.route('/priorities/<id>', methods=['PUT'])
@admin_required
def update_priority(id):
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    priority, error = MasterDataService.update_priority(id, data)
    if error:
        return jsonify({'success': False, 'error': error}), 400 if error != 'Priority not found' else 404

    return jsonify({'success': True, 'data': priority.to_dict()})

@settings_bp.route('/priorities/<id>', methods=['DELETE'])
@admin_required
def delete_priority(id):
    success = MasterDataService.delete_priority(id)
    if not success:
        return jsonify({'success': False, 'error': 'Priority not found'}), 404
    return jsonify({'success': True})

# --- SLA POLICIES ---

@settings_bp.route('/sla-policies', methods=['GET'])
def get_sla_policies():
    policies = MasterDataService.get_sla_policies()
    return jsonify({'success': True, 'data': [p.to_dict() for p in policies]})

@settings_bp.route('/sla-policies', methods=['POST'])
@admin_required
def create_sla_policy():
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400
    # BUG 7 fix: validate hours >0 and priority/category existence
    for field in ['responseTimeMinutes', 'response_time_minutes', 'resolutionTimeHours', 'resolution_time_hours']:
        if field in data and data[field] is not None:
            try:
                if float(data[field]) <= 0:
                    return jsonify({'success': False, 'error': f'{field} must be > 0'}), 400
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': f'{field} must be a number'}), 400
    policy, error = MasterDataService.create_sla_policy(data)
    if error:
        return jsonify({'success': False, 'error': error}), 400
    return jsonify({'success': True, 'data': policy.to_dict()})

@settings_bp.route('/sla-policies/<id>', methods=['PUT'])
@admin_required
def update_sla_policy(id):
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400
    for field in ['responseTimeMinutes', 'response_time_minutes', 'resolutionTimeHours', 'resolution_time_hours']:
        if field in data and data[field] is not None:
            try:
                if float(data[field]) <= 0:
                    return jsonify({'success': False, 'error': f'{field} must be > 0'}), 400
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': f'{field} must be a number'}), 400

    policy, error = MasterDataService.update_sla_policy(id, data)
    if error:
        return jsonify({'success': False, 'error': error}), 404

    return jsonify({'success': True, 'data': policy.to_dict()})

@settings_bp.route('/sla-policies/<id>', methods=['DELETE'])
@admin_required
def delete_sla_policy(id):
    success = MasterDataService.delete_sla_policy(id)
    if not success:
        return jsonify({'success': False, 'error': 'SLA Policy not found'}), 404
    return jsonify({'success': True})

# --- DEPARTMENTS ---

@settings_bp.route('/departments', methods=['GET'])
def get_departments():
    page = request.args.get('page', default=None, type=int)
    limit = request.args.get('limit', default=None, type=int)
    departments = MasterDataService.get_departments(page=page, limit=limit)
    return jsonify({'success': True, 'data': [d.to_dict() for d in departments]})

@settings_bp.route('/departments', methods=['POST'])
@admin_required
def create_department():
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    department, error = MasterDataService.create_department(data)
    if error:
        return jsonify({'success': False, 'error': error}), 400

    return jsonify({'success': True, 'data': department.to_dict()})

@settings_bp.route('/departments/<id>', methods=['PUT'])
@admin_required
def update_department(id):
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    department, error = MasterDataService.update_department(id, data)
    if error:
        return jsonify({'success': False, 'error': error}), 400 if 'exists' in error else 404

    return jsonify({'success': True, 'data': department.to_dict()})

@settings_bp.route('/departments/<id>', methods=['DELETE'])
@admin_required
def delete_department(id):
    success = MasterDataService.delete_department(id)
    if not success:
        return jsonify({'success': False, 'error': 'Department not found'}), 404
    return jsonify({'success': True})

# --- STATUSES ---

@settings_bp.route('/statuses', methods=['GET'])
def get_statuses():
    statuses = MasterDataService.get_statuses()
    return jsonify({'success': True, 'data': [s.to_dict() for s in statuses]})

@settings_bp.route('/statuses', methods=['POST'])
@admin_required
def create_status():
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    status, error = MasterDataService.create_status(data)
    if error:
        return jsonify({'success': False, 'error': error}), 400

    return jsonify({'success': True, 'data': status.to_dict()})

@settings_bp.route('/statuses/<id>', methods=['PUT'])
@admin_required
def update_status(id):
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    status, error = MasterDataService.update_status(id, data)
    if error:
        return jsonify({'success': False, 'error': error}), 400 if error != 'Status not found' else 404

    return jsonify({'success': True, 'data': status.to_dict()})

@settings_bp.route('/statuses/<id>', methods=['DELETE'])
@admin_required
def delete_status(id):
    success, error = MasterDataService.delete_status(id)
    if not success:
        return jsonify({'success': False, 'error': error or 'Status not found'}), 404 if error != 'Cannot delete status that is currently in use by tickets' else 400
    return jsonify({'success': True})

@settings_bp.route('/statuses/reorder', methods=['PUT'])
@admin_required
def reorder_statuses():
    """Reorder status columns for the dev board (admin only).
    Body: {"order": [<status_id>, <status_id>, ...]}
    """
    data = request.get_json()
    if not data or 'order' not in data or not isinstance(data['order'], list):
        return jsonify({'success': False, 'error': 'order array is required'}), 400

    order_list = data['order']
    if not order_list:
        return jsonify({'success': False, 'error': 'order array cannot be empty'}), 400

    # Validate integer IDs and uniqueness
    try:
        int_ids = [int(sid) for sid in order_list]
    except (ValueError, TypeError):
        return jsonify({'success': False, 'error': 'All IDs in order must be valid integers'}), 400

    if len(int_ids) != len(set(int_ids)):
        return jsonify({'success': False, 'error': 'Duplicate IDs detected in order array'}), 400

    from app import db
    from app.models.master_data import Status

    # Validate that all IDs exist
    existing_statuses = Status.query.filter(Status.id.in_(int_ids)).all()
    if len(existing_statuses) != len(int_ids):
        return jsonify({'success': False, 'error': 'One or more status IDs do not exist'}), 400

    status_map = {s.id: s for s in existing_statuses}
    try:
        for idx, sid in enumerate(int_ids):
            status_map[sid].order = idx + 1
        db.session.commit()
        updated = MasterDataService.get_statuses()
        return jsonify({'success': True, 'data': [s.to_dict() for s in updated]})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Failed to reorder statuses'}), 500

# --- BREAK SETTING (satu baris, diubah admin) ---

@settings_bp.route('/break', methods=['GET'])
def get_break_setting():
    setting = MasterDataService.get_break_setting()
    return jsonify({'success': True, 'data': setting.to_dict()})

@settings_bp.route('/break', methods=['PUT'])
@admin_required
def update_break_setting():
    data = request.get_json()
    if not data:
         return jsonify({'success': False, 'error': 'No data provided'}), 400

    setting, error = MasterDataService.update_break_setting(data)
    if error:
        return jsonify({'success': False, 'error': error}), 400

    return jsonify({'success': True, 'data': setting.to_dict()})

# --- HOLIDAYS ---

@settings_bp.route('/holidays', methods=['GET'])
def get_holidays():
    holidays = MasterDataService.get_holidays()
    meta = MasterDataService.get_holiday_sync_metadata()
    return jsonify({'success': True, 'data': [h.to_dict() for h in holidays], 'meta': meta})

@settings_bp.route('/holidays/sync', methods=['POST'])
@admin_required
def sync_holidays():
    count, error = MasterDataService.sync_holidays_from_api()
    if error:
        return jsonify({'success': False, 'error': error}), 502
    holidays = MasterDataService.get_holidays()
    meta = MasterDataService.get_holiday_sync_metadata()
    return jsonify({
        'success': True,
        'message': f'Berhasil menyinkronkan {count} hari libur nasional & cuti bersama dari API ke database dan file project server.',
        'count': count,
        'meta': meta,
        'data': [h.to_dict() for h in holidays]
    })

@settings_bp.route('/holidays/cron-test', methods=['POST'])
@admin_required
def test_holiday_cron():
    """Trigger annual holiday cron logic to test end-of-year execution"""
    from app.services.holiday_cron_service import run_annual_holiday_sync
    from flask import current_app
    success, result = run_annual_holiday_sync(current_app._get_current_object())
    if not success:
        return jsonify({'success': False, 'error': result}), 500
    meta = MasterDataService.get_holiday_sync_metadata()
    return jsonify({
        'success': True,
        'message': f'Cron job simulasi berhasil dieksekusi. Menyinkronkan {result} hari libur dan mencatat log sistem.',
        'count': result,
        'meta': meta
    })

@settings_bp.route('/holidays', methods=['POST'])
@admin_required
def create_holiday():
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'error': 'No data provided'}), 400
    holiday, error = MasterDataService.create_holiday(data)
    if error:
        return jsonify({'success': False, 'error': error}), 400
    return jsonify({'success': True, 'data': holiday.to_dict()})

@settings_bp.route('/holidays/<int:id>', methods=['PUT'])
@admin_required
def update_holiday(id):
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'error': 'No data provided'}), 400
    holiday, error = MasterDataService.update_holiday(id, data)
    if error:
        return jsonify({'success': False, 'error': error}), 400 if error != 'Holiday not found' else 404
    return jsonify({'success': True, 'data': holiday.to_dict()})

@settings_bp.route('/holidays/<int:id>', methods=['DELETE'])
@admin_required
def delete_holiday(id):
    success = MasterDataService.delete_holiday(id)
    if not success:
        return jsonify({'success': False, 'error': 'Holiday not found'}), 404
    return jsonify({'success': True})

# --- SYSTEM LOGS ---

@settings_bp.route('/logs', methods=['GET'])
@admin_required
def get_logs():
    """Get all system logs for administrators"""
    # Logic in route for now (simple query) or move to service if needed later
    logs = SystemLog.query.order_by(SystemLog.timestamp.desc()).limit(500).all()
    return jsonify({
        'success': True,
        'data': [log.to_dict() for log in logs]
    })
