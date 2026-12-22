"""Alpago — padel venue website, booking, admin panel and POS."""
import os
import secrets
from datetime import datetime

import click

from flask import Flask, session, request, abort, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect, CSRFError, generate_csrf
from dotenv import load_dotenv

load_dotenv()

db = SQLAlchemy()
login_manager = LoginManager()
migrate = Migrate()
csrf = CSRFProtect()

ASSET_VERSION = '1.0.0'


def _asset_version(static_dir):
    """Cache-busting token: changes whenever a CSS/JS file changes."""
    latest = 0
    for sub in ('css', 'js'):
        folder = os.path.join(static_dir, sub)
        if os.path.isdir(folder):
            for name in os.listdir(folder):
                latest = max(latest, int(os.path.getmtime(os.path.join(folder, name))))
    return f'{ASSET_VERSION}.{latest}'

# Endpoint prefixes that belong to an optional module.
MODULE_ENDPOINTS = {
    'store': ('store.',),
    'training': ('main.training', 'admin.lesson', 'public.coach', 'public.lesson'),
    'tournaments': ('admin.tournament', 'public.tournament'),
    'members': ('admin.member', 'admin.card_type', 'admin.offer', 'public.card', 'pos.member', 'pos.card', 'main.membership'),
}


def create_app(config_name=None):
    from app.config import CONFIGS

    config_name = config_name or os.getenv('FLASK_ENV_NAME') or (
        'production' if os.getenv('FLASK_ENV') == 'production' else 'development')

    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(CONFIGS.get(config_name, CONFIGS['development']))
    os.makedirs(app.instance_path, exist_ok=True)

    if not app.config.get('SECRET_KEY'):
        if config_name == 'production':
            raise RuntimeError('SECRET_KEY must be set in production (see .env.example).')
        # Dev only: persist a random key so sessions survive restarts.
        key_file = os.path.join(app.instance_path, '.dev_secret_key')
        if not os.path.exists(key_file):
            with open(key_file, 'w') as fh:
                fh.write(secrets.token_hex(32))
        with open(key_file) as fh:
            app.config['SECRET_KEY'] = fh.read().strip()

    app.config['ASSET_V'] = _asset_version(app.static_folder)

    db.init_app(app)
    migrate.init_app(app, db, directory=os.path.join(os.path.dirname(app.root_path), 'migrations'),
                     render_as_batch=True)
    login_manager.init_app(app)
    csrf.init_app(app)

    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Please sign in to continue.'
    login_manager.login_message_category = 'warning'

    from app import models  # noqa: F401  (registers every model)

    # ---------------- Blueprints ----------------
    from app.routes.main import main_bp
    from app.routes.booking import booking_bp
    from app.routes.store import store_bp
    from app.routes.admin import admin_bp
    from app.routes.auth import auth_bp
    from app.routes.pos import pos_bp
    from app.routes.public_ops import public_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(booking_bp, url_prefix='/booking')
    app.register_blueprint(store_bp, url_prefix='/store')
    app.register_blueprint(admin_bp, url_prefix='/admin')
    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(pos_bp, url_prefix='/pos')
    app.register_blueprint(public_bp)
    from app.routes.play import play_bp
    app.register_blueprint(play_bp)
    from app.routes.gifts import gift_bp
    app.register_blueprint(gift_bp)

    from app.models.user import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    # ---------------- Language + modules ----------------
    from app.models.settings import Settings
    from app.translations import get_translation
    from app.translations_legacy import legacy_text
    from app.utils.formatting import format_iqd, format_hour, format_clock

    def current_settings():
        from flask import g
        if 'alp_settings' not in g:
            try:
                g.alp_settings = Settings.query.first()
            except Exception:
                g.alp_settings = None
        return g.alp_settings

    app.current_settings = current_settings

    def module_on(key):
        s = current_settings()
        if s is None:
            from app.models.settings import Settings as S
            col = S.__table__.c.get(f'module_{key}')
            return bool(col.default.arg) if col is not None and col.default is not None else False
        return s.module_on(key)

    app.module_on = module_on

    @app.before_request
    def ensure_language_and_modules():
        if 'lang' not in session:
            session['lang'] = 'en'
        ep = request.endpoint or ''
        for key, prefixes in MODULE_ENDPOINTS.items():
            if ep.startswith(prefixes) and not module_on(key):
                if request.path.startswith('/admin/api') or request.is_json:
                    return jsonify({'success': False, 'message': f'The {key} module is turned off.'}), 404
                abort(404)

    from app.utils.site_photos import photo_url as site_photo_url

    def _wa_number(settings):
        """Venue WhatsApp as wa.me digits; a local Iraqi number (07xx) gets the 964 country code."""
        raw = ((settings.whatsapp or settings.phone or '') if settings else '')
        digits = ''.join(ch for ch in raw if ch.isdigit())
        if digits.startswith('00'):
            digits = digits[2:]
        elif digits.startswith('0'):
            digits = '964' + digits[1:]
        return digits

    @app.context_processor
    def inject_globals():
        settings = current_settings()
        current_lang = session.get('lang', 'en')

        from app.services import site_content, site_extras

        def t(key):
            # Website texts edited in Admin > Website win over the built-in ones.
            edited = site_content.text(key, current_lang)
            return edited if edited is not None else get_translation(key, current_lang)

        def L(text):  # Arabic-only text inherited from the cloned templates
            return legacy_text(text, current_lang)

        return {
            't': t,
            'L': L,
            'settings': settings,
            'language_names': {'en': 'EN', 'ar': 'عربي', 'ku': 'کوردی'},
            'language_full_names': {'en': 'English', 'ar': 'العربية', 'ku': 'کوردی'},
            'languages': ['en', 'ar', 'ku'],
            'current_lang': current_lang,
            'is_rtl': current_lang in ('ar', 'ku'),
            'modules': settings.modules if settings else {k: module_on(k) for k in
                                                          ('store', 'sheets', 'training', 'tournaments', 'members')},
            'module_on': module_on,
            'csrf_token': generate_csrf,
            'asset_v': app.config['ASSET_V'] if not app.debug else _asset_version(app.static_folder),
            'site_name': (settings.site_name if settings and settings.site_name else 'Alpago'),
            'site_photo': lambda slot: site_photo_url(app.static_folder, slot),
            'wa_number': _wa_number(settings),
            'now_year': datetime.now().year,
            'site_colors': site_content.colors,
            'section_on': site_content.section_on,
            'bar_on': site_content.bar_on,
            'sponsors': site_content.sponsors,
            'hero_video': site_content.hero_video,
            'x_flag': site_extras.flag,
        }

    app.jinja_env.filters['iqd'] = format_iqd
    app.jinja_env.filters['hour'] = format_hour
    app.jinja_env.filters['clock'] = format_clock

    # ---------------- Errors ----------------
    @app.errorhandler(CSRFError)
    def handle_csrf_error(e):
        if request.is_json or request.path.startswith(('/admin/api', '/booking/api', '/pos/')) \
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'message': 'Session expired. Please reload the page.'}), 400
        from flask import flash, redirect
        flash('Your session expired. Please try again.', 'warning')
        return redirect(request.referrer or '/')

    @app.errorhandler(404)
    def not_found(e):
        from flask import render_template
        if request.path.startswith(('/admin/api', '/booking/api', '/api/')):
            return jsonify({'success': False, 'message': 'Not found'}), 404
        return render_template('errors/404.html'), 404

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        return resp

    # ---------------- CLI ----------------
    @app.cli.command('seed')
    def seed_command():
        """Create default settings, super admin and demo courts (idempotent)."""
        from seed import run_seed
        run_seed()

    @app.cli.command('backup')
    @click.option('--kind', default='manual', type=click.Choice(['manual', 'deploy', 'daily']))
    @click.option('--files/--no-files', default=False, help='Also archive the uploaded photos.')
    def backup_command(kind, files):
        """Copy the database (and photos) into instance/backups now. Used by deploy.sh before migrating."""
        from app.services import backup_service
        try:
            entry = backup_service.run(kind, with_files=files)
        except backup_service.BackupError as exc:
            raise click.ClickException(str(exc))
        print(f'Backup made: {entry["path"]} ({max(1, entry["size"] // 1024)} KB)')

    @app.cli.command('wallet-tap-keys')
    def wallet_tap_keys_command():
        """Make the key pair for phone tap (Apple VAS / Google Smart Tap) in instance/wallet/."""
        from app.services.wallet import make_tap_keys
        print(make_tap_keys(os.path.join(app.instance_path, 'wallet')))

    # ---------------- Background reminders ----------------
    if app.config.get('ENABLE_SCHEDULER') and not app.testing \
            and os.environ.get('WERKZEUG_RUN_MAIN', 'true') == 'true':
        try:
            from app.services.reminder_scheduler import start_scheduler
            start_scheduler(app)
        except Exception as exc:  # scheduler is optional
            app.logger.warning('Reminder scheduler not started: %s', exc)

    return app
