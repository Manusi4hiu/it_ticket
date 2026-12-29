import os
from flask import Flask, send_from_directory, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_cors import CORS
from flask_jwt_extended import JWTManager
from datetime import timedelta

from app.config import config

db = SQLAlchemy()
migrate = Migrate()
jwt = JWTManager()


def create_app(config_name=None, config_overrides=None):
    """Application factory"""
    if config_name is None:
        config_name = os.getenv('FLASK_ENV', 'development')

    # Fail fast on misconfigured production deployments
    if config_name == 'production':
        from app.config import ProductionConfig
        ProductionConfig.validate()

    app = Flask(__name__)
    app.config.from_object(config[config_name])
    if config_overrides:
        app.config.update(config_overrides)

    # File upload limit: 5MB max per upload
    app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024

    # JWT Configuration
    app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(hours=24)

    # JWT error handlers — return 401 for invalid/tampered tokens
    @jwt.invalid_token_loader
    def invalid_token_callback(reason):
        return {'success': False, 'error': 'Invalid token: ' + reason}, 401

    @jwt.unauthorized_loader
    def missing_token_callback(reason):
        return {'success': False, 'error': 'Authorization required: ' + reason}, 401

    @jwt.expired_token_loader
    def expired_token_callback(jwt_header, jwt_payload):
        return {'success': False, 'error': 'Token has expired'}, 401

    @jwt.token_in_blocklist_loader
    def check_if_token_revoked(jwt_header, jwt_payload: dict) -> bool:
        from app.routes.auth import jwt_blocklist
        jti = jwt_payload.get("jti")
        return jti in jwt_blocklist if jti else False

    @jwt.revoked_token_loader
    def revoked_token_callback(jwt_header, jwt_payload):
        return {'success': False, 'error': 'Token has been revoked'}, 401

    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)

    # CORS configuration — normalize origin even if FRONTEND_URL includes a subpath
    from urllib.parse import urlsplit
    frontend_url = os.getenv('FRONTEND_URL', 'http://localhost:5173').strip()
    parsed_fe = urlsplit(frontend_url)
    frontend_origin = f"{parsed_fe.scheme}://{parsed_fe.netloc}" if parsed_fe.scheme and parsed_fe.netloc else frontend_url
    extra_origins = [o.strip() for o in os.getenv('CORS_ORIGINS', '').split(',') if o.strip()]
    allowed_origins = list(dict.fromkeys([frontend_origin, *extra_origins]))
    CORS(app, resources={
        r"/api/*": {
            "origins": allowed_origins,
            "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            "allow_headers": ["Content-Type", "Authorization", "X-Idempotency-Key"],
            "supports_credentials": True
        }
    })

    # Import models for migrations
    from app.models import user, ticket, master_data, system_log, notification, push_subscription, team, ticket_feedback

    # Register blueprints
    from app.routes.auth import auth_bp
    from app.routes.tickets import tickets_bp
    from app.routes.users import users_bp
    from app.routes.settings import settings_bp
    from app.routes.notifications import notifications_bp

    app.register_blueprint(auth_bp, url_prefix='/api/auth')
    app.register_blueprint(tickets_bp, url_prefix='/api/tickets')
    app.register_blueprint(users_bp, url_prefix='/api/users')
    app.register_blueprint(settings_bp, url_prefix='/api/settings')
    app.register_blueprint(notifications_bp, url_prefix='/api/notifications')

    # ─────────────────────────────────────────────────────────────────
    # GUARD GLOBAL: akun nonaktif / dihapus TIDAK boleh memakai tokennya
    # ─────────────────────────────────────────────────────────────────
    # MASALAH: `is_active` hanya dicek saat login (auth_service.login).
    # Setelah itu setiap request hanya memvalidasi signature JWT, sehingga
    # token milik akun yang SUDAH DINONAKTIFKAN (atau dihapus) tetap sah
    # sampai kedaluwarsa (24 jam). Admin mengira akses sudah dicabut,
    # padahal sebenarnya tidak.
    #
    # SOLUSI: satu titik pemeriksaan di sebelum_request, sehingga SEMUA
    # endpoint terlindungi (tidak ada endpoint yang bisa terlewat karena
    # lupa memasang dekorator).
    #
    # Request tanpa token (endpoint publik: submit-ticket, track-ticket)
    # TIDAK tersentuh - guard ini hanya berlaku bila token ditemukan.
    @app.before_request
    def enforce_active_user():
        from flask_jwt_extended import verify_jwt_in_request, get_jwt_identity

        try:
            verify_jwt_in_request(optional=True)
            identity = get_jwt_identity()
        except Exception:
            # Token tidak valid / kedaluwarsa / rusak -> biarkan @jwt_required()
            # yang menolak dengan pesan error standard JWT.
            return None

        if identity is None:
            # Tamu (tanpa login) - endpoint publik tetap bisa diakses.
            return None

        # Ambil user LANGSUNG dari database.
        # `populate_existing()` memaksa attribute di-refresh dari DB, sehingga
        # status is_active SELALU yang terbaru - penting karena status ini bisa
        # berubah di tengah sesi (admin menonaktifkan akun) tanpa invalidate
        # token yang sudah terbit sebelumnya.
        # Catatan: hasil query ini juga mengisi identity map SQLAlchemy, jadi
        # pemanggilan User.query.get() berikutnya di route/decorator TIDAK
        # menambah query (hanya 1 query user per request).
        from app.models.user import User
        try:
            user_pk = int(identity)
        except (TypeError, ValueError):
            user_pk = identity
        user = db.session.query(User).filter(User.id == user_pk) \
                          .populate_existing().first()

        if user is None:
            return jsonify({
                'success': False,
                'error': 'Akun Anda tidak ditemukan atau sudah dihapus. Silakan login kembali.'
            }), 401

        if not user.is_active:
            return jsonify({
                'success': False,
                'error': 'Akun Anda telah dinonaktifkan. Hubungi Administrator.'
            }), 401

        return None

    # Timing respons untuk diagnosis halaman lambat (header saja, tanpa log).
    import time as _time
    @app.before_request
    def _start_timer():
        from flask import g
        g._t0 = _time.perf_counter()

    @app.after_request
    def _add_timing_header(response):
        from flask import g
        t0 = getattr(g, '_t0', None)
        if t0 is not None:
            response.headers['X-Response-Time-Ms'] = str(int((_time.perf_counter() - t0) * 1000))
        return response

    # Serve uploaded static files (needed in production where DEBUG=False)
    @app.route('/static/uploads/<path:filename>')
    def serve_upload(filename):
        upload_dir = os.path.join(app.root_path, 'static', 'uploads')
        return send_from_directory(upload_dir, filename)

    # Health check endpoint
    @app.route('/api/health')
    def health_check():
        return {'status': 'healthy', 'message': 'IT Ticket Backend is running'}

    # Error JSON global: kegagalan tak terduga di API membalas JSON
    # {success:false, error:...} sesuai format error API yang sudah ada,
    # bukan halaman HTML default Flask (penyebab toast frontend
    # "Server returned 500 (Non-JSON)"). Flask tidak mencatat traceback
    # untuk exception yang tertangani handler, jadi dicatat eksplisit di
    # sini agar stack trace tetap ada di log server. Error HTTP (4xx/405
    # dsb.) diteruskan ke perilaku bawaan tanpa diubah.
    @app.errorhandler(Exception)
    def handle_unexpected_error(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return e
        app.logger.exception('Unhandled API error: %s', e)
        try:
            db.session.rollback()
        except Exception:
            pass
        return jsonify({
            'success': False,
            'error': 'Terjadi kesalahan internal pada server. Silakan coba lagi.'
        }), 500

    # Start annual holiday cron scheduler (runs once per year on Dec 31)
    try:
        from app.services.holiday_cron_service import start_holiday_cron_scheduler
        start_holiday_cron_scheduler(app)
    except Exception as e:
        print(f"Warning: Failed to start holiday cron scheduler: {e}")

    # Start background SLA monitor so Web Push warnings/breaches fire even with all mobile tabs closed
    try:
        from app.services.sla_cron_service import start_sla_cron_scheduler
        start_sla_cron_scheduler(app)
    except Exception as e:
        print(f"Warning: Failed to start SLA push monitor scheduler: {e}")
    # Start break auto-end scheduler (cek tiap menit)
    try:
        from app.services.break_service import start_break_auto_end_scheduler
        start_break_auto_end_scheduler(app)
    except Exception as e:
        print(f"Warning: Failed to start break auto-end scheduler: {e}")

    # Start feedback auto-close scheduler: tiket Resolved >24 jam tanpa
    # respons submitter -> Closed otomatis (cek tiap menit).
    try:
        from app.services.feedback_service import start_feedback_autoclose_scheduler
        start_feedback_autoclose_scheduler(app)
    except Exception as e:
        print(f"Warning: Failed to start feedback auto-close scheduler: {e}")

    return app
