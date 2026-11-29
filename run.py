"""Local development entry point (Windows: `py run.py`).

On first start it applies the database migrations and seeds the default
settings, super admin and demo courts, so a fresh clone runs immediately.
"""
import os

from app import create_app, db

app = create_app()


def _prepare_database():
    from flask_migrate import upgrade
    from sqlalchemy import inspect
    with app.app_context():
        upgrade()
        from app.models.settings import Settings
        if inspect(db.engine).has_table('settings') and not Settings.query.first():
            from seed import run_seed
            run_seed()


if __name__ == '__main__':
    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
        _prepare_database()
    port = int(os.getenv('PORT', 5000))
    host = os.getenv('HOST', '127.0.0.1')
    print(f'Alpago running on http://{host}:{port}  (admin: /admin, POS: /pos)')
    app.run(host=host, port=port, debug=app.config.get('DEBUG', False))
