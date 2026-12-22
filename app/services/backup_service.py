"""Automatic backups of the database and the uploaded photos.

- Every night (from 04:00 venue time) a consistent copy of the SQLite database is made with SQLite's own
  backup API (safe while the app is running), checked with PRAGMA integrity_check, gzipped and kept in
  instance/backups (or BACKUP_DIR). The last 14 nightly copies are kept, plus the first copy of each of
  the last 6 months.
- Once a week the uploaded photos (static/uploads, product and coach images) are archived too; the last
  4 archives are kept.
- A copy is also made before every deploy (`flask --app wsgi backup --kind deploy`) and when a super
  admin presses "Back up now". The last 10 of each are kept.
- A copy on the same disk does not survive a disk failure, so every `x_backup_email_days` days the
  nightly copy is emailed to the monthly report addresses (needs SMTP in .env). A super admin can also
  download any copy from Admin > Backups.
- Anything that goes wrong is shown on the Backups page and sent to admins as a notification.
"""
import gzip
import os
import re
import shutil
import sqlite3
import tarfile
from datetime import datetime, timedelta

from flask import current_app

from app import db

KINDS = ('daily', 'manual', 'deploy')
KEEP_DAILY = 14
KEEP_MONTHLY = 6
KEEP_OTHER = 10
KEEP_FILES = 4
RUN_FROM_HOUR = 4                        # venue time: after closing, before the first booking
MAX_EMAIL_BYTES = 20 * 1024 * 1024
NAME_RE = re.compile(r'^alpago-(db|files)-(\d{4}-\d{2}-\d{2})-(\d{4})-(daily|manual|deploy|weekly)\.(db\.gz|tar\.gz)$')


class BackupError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Where things are
# ---------------------------------------------------------------------------
def backup_dir():
    path = os.getenv('BACKUP_DIR', '').strip() or os.path.join(current_app.instance_path, 'backups')
    os.makedirs(path, exist_ok=True)
    return path


def database_path():
    """The SQLite file, or None when the app runs on another database."""
    uri = current_app.config.get('SQLALCHEMY_DATABASE_URI') or ''
    if not uri.startswith('sqlite:///'):
        return None
    path = uri[len('sqlite:///'):]
    return path if os.path.isfile(path) else None


def upload_dirs():
    static = os.path.join(current_app.root_path, 'static')
    return [p for p in (os.path.join(static, 'uploads'), os.path.join(static, 'images', 'products'),
                        os.path.join(static, 'images', 'coaches')) if os.path.isdir(p)]


def _now():
    from app.services import site_extras
    return site_extras.now().replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Status (kept as site options so every worker sees it)
# ---------------------------------------------------------------------------
def _set(key, value):
    from app.models.site_content import SiteOption
    from app.services import site_content
    try:
        db.session.merge(SiteOption(key=key, value=value or ''))
        db.session.commit()
    except Exception:
        db.session.rollback()
    site_content.forget()


def _get(key):
    from app.services import site_content
    return site_content.opt(key, '') or ''


def status():
    """What the Backups page and the dashboard show."""
    files = listing()
    dbs = [f for f in files if f['what'] == 'db']
    last = dbs[0] if dbs else None
    now = _now()
    age_h = (now - last['when']).total_seconds() / 3600 if last else None
    from app.services.monthly_report import recipients, smtp_config
    from app.models.settings import Settings
    s = Settings.query.first()
    return {
        'supported': database_path() is not None, 'db_path': database_path(),
        'last': last, 'age_hours': age_h, 'stale': age_h is None or age_h > 36,
        'error': _get('bk_last_error'), 'error_at': _get('bk_last_error_at'),
        'emailed_at': _get('bk_last_email'), 'email_error': _get('bk_last_email_error'),
        'email_days': _email_days(), 'email_to': recipients(s), 'smtp': bool(smtp_config()),
        'folder': backup_dir(), 'files': files,
        'total_bytes': sum(f['size'] for f in files),
    }


def _email_days():
    from app.services import site_extras
    return site_extras.number('x_backup_email_days')


# ---------------------------------------------------------------------------
# Listing and rotation
# ---------------------------------------------------------------------------
def listing():
    out = []
    folder = backup_dir()
    for name in os.listdir(folder):
        m = NAME_RE.match(name)
        if not m:
            continue
        path = os.path.join(folder, name)
        out.append({'name': name, 'what': m.group(1), 'kind': m.group(4), 'size': os.path.getsize(path),
                    'when': datetime.strptime(f'{m.group(2)} {m.group(3)}', '%Y-%m-%d %H%M'), 'path': path})
    out.sort(key=lambda f: (f['when'], f['name']), reverse=True)
    return out


def path_of(name):
    """Full path of a listed backup; None for anything else (no paths from the outside)."""
    for f in listing():
        if f['name'] == name:
            return f['path']
    return None


def prune():
    """Keep 14 nightly copies plus the first of each of the last 6 months, 10 manual and 10 deploy copies,
    and 4 photo archives. Returns the names removed."""
    files = listing()
    keep = set()
    daily = [f for f in files if f['what'] == 'db' and f['kind'] == 'daily']
    keep.update(f['name'] for f in daily[:KEEP_DAILY])
    months = {}
    for f in sorted(daily, key=lambda f: f['when']):
        months.setdefault(f['when'].strftime('%Y-%m'), f['name'])
    keep.update(sorted(months.items(), reverse=True)[i][1] for i in range(min(KEEP_MONTHLY, len(months))))
    for kind in ('manual', 'deploy'):
        keep.update(f['name'] for f in [f for f in files if f['what'] == 'db' and f['kind'] == kind][:KEEP_OTHER])
    keep.update(f['name'] for f in [f for f in files if f['what'] == 'files'][:KEEP_FILES])
    gone = []
    for f in files:
        if f['name'] not in keep:
            try:
                os.remove(f['path'])
                gone.append(f['name'])
            except OSError:
                pass
    return gone


# ---------------------------------------------------------------------------
# Making a copy
# ---------------------------------------------------------------------------
def _stamp(kind, what, ext, when=None):
    when = when or _now()
    return f'alpago-{what}-{when:%Y-%m-%d-%H%M}-{kind}.{ext}'


def backup_database(kind='manual', when=None):
    """Make, check and gzip a copy of the database. Returns the listing entry of the new file."""
    if kind not in KINDS:
        raise BackupError(f'Unknown backup kind: {kind}')
    src_path = database_path()
    if not src_path:
        raise BackupError('The database is not a SQLite file, so this page cannot copy it. '
                          'Use your database server\'s own backups.')
    folder = backup_dir()
    name = _stamp(kind, 'db', 'db.gz', when)
    final = os.path.join(folder, name)
    tmp = os.path.join(folder, f'.tmp-{os.getpid()}-{name[:-3]}')
    try:
        src = sqlite3.connect(src_path, timeout=30)
        dst = sqlite3.connect(tmp)
        try:
            with dst:
                src.backup(dst)
            check = dst.execute('PRAGMA integrity_check').fetchone()[0]
            tables = dst.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        finally:
            dst.close()
            src.close()
        if check != 'ok':
            raise BackupError(f'The copy failed its integrity check: {check}')
        if tables < 5:
            raise BackupError('The copy has almost no tables; it was not kept.')
        with open(tmp, 'rb') as fin, gzip.open(final + '.part', 'wb', compresslevel=6) as fout:
            shutil.copyfileobj(fin, fout, 1024 * 1024)
        os.replace(final + '.part', final)
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError(f'Could not copy the database: {exc}') from exc
    finally:
        for p in (tmp, final + '.part'):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    return next(f for f in listing() if f['name'] == name)


def backup_files(when=None):
    """Archive the uploaded photos. Returns the listing entry, or None when there is nothing to archive."""
    dirs = upload_dirs()
    if not dirs:
        return None
    folder = backup_dir()
    name = _stamp('weekly', 'files', 'tar.gz', when)
    final = os.path.join(folder, name)
    static = os.path.join(current_app.root_path, 'static')
    try:
        with tarfile.open(final + '.part', 'w:gz') as tar:
            for d in dirs:
                tar.add(d, arcname=os.path.relpath(d, static))
        os.replace(final + '.part', final)
    except Exception as exc:
        if os.path.exists(final + '.part'):
            os.remove(final + '.part')
        raise BackupError(f'Could not archive the photos: {exc}') from exc
    return next(f for f in listing() if f['name'] == name)


def restore_check(path):
    """Open a backup file and count its bookings: proves it can be restored. Returns the booking count."""
    tmp = path + '.check'
    try:
        with gzip.open(path, 'rb') as fin, open(tmp, 'wb') as fout:
            shutil.copyfileobj(fin, fout)
        con = sqlite3.connect(tmp)
        try:
            if con.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise BackupError('integrity check failed')
            return con.execute('SELECT count(*) FROM booking').fetchone()[0]
        finally:
            con.close()
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ---------------------------------------------------------------------------
# Email (the copy that survives a disk failure)
# ---------------------------------------------------------------------------
def email_copy(entry):
    """Send a database copy to the monthly report addresses."""
    import smtplib
    import ssl
    from email.message import EmailMessage
    from email.utils import formataddr, make_msgid
    from app.models.settings import Settings
    from app.services.monthly_report import recipients, smtp_config
    cfg = smtp_config()
    s = Settings.query.first()
    to = recipients(s)
    if not cfg:
        raise BackupError('Email is not set up on the server (SMTP_HOST in .env).')
    if not to:
        raise BackupError('Add an email address under Settings, Monthly report.')
    if entry['size'] > MAX_EMAIL_BYTES:
        raise BackupError('The backup is too large to email. Download it from the Backups page instead.')
    site = (s.site_name if s else None) or 'Alpago'
    msg = EmailMessage()
    msg['Subject'] = f'{site} · Database backup · {entry["when"]:%d %b %Y}'
    msg['From'] = formataddr((site, cfg['sender']))
    msg['To'] = ', '.join(to)
    msg['Message-ID'] = make_msgid(domain=(cfg['sender'].split('@')[-1] or None))
    msg.set_content(
        f'Attached is a copy of the {site} database from {entry["when"]:%d %b %Y %H:%M}.\n\n'
        'Keep this email: if the server is ever lost, this file brings back the bookings, members, gift cards '
        'and sales up to that moment. It contains customer details, so do not forward it.\n\n'
        'How to restore it is explained on Admin > Backups.\n')
    with open(entry['path'], 'rb') as fh:
        msg.add_attachment(fh.read(), maintype='application', subtype='gzip', filename=entry['name'])
    ctx = ssl.create_default_context()
    try:
        if cfg['ssl']:
            server = smtplib.SMTP_SSL(cfg['host'], cfg['port'], context=ctx, timeout=60)
        else:
            server = smtplib.SMTP(cfg['host'], cfg['port'], timeout=60)
            server.ehlo()
            if server.has_extn('starttls'):
                server.starttls(context=ctx)
                server.ehlo()
        with server:
            if cfg['user']:
                server.login(cfg['user'], cfg['password'])
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise BackupError(f'Could not send the email: {exc}') from exc
    return to


def _email_due(now):
    days = _email_days()
    if days <= 0:
        return False
    last = _get('bk_last_email')
    try:
        return not last or now - datetime.strptime(last, '%Y-%m-%d %H:%M') >= timedelta(days=days) - timedelta(hours=2)
    except ValueError:
        return True


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------
def _alert(message):
    try:
        from app.services.notify import notify_admins
        notify_admins(title='Backup failed', message=message[:300], url='/admin/backups', ntype='backup')
    except Exception as exc:
        print('Notify error:', exc)
    try:
        from app.services.push_service import send_push_to_admins
        send_push_to_admins(title='Backup failed', body=message[:180], url='/admin/backups')
    except Exception as exc:
        print('Admin push error:', exc)


def run(kind='manual', with_files=False, now=None):
    """Make a copy now (and optionally a photo archive), prune old ones. Raises BackupError."""
    now = now or _now()
    try:
        entry = backup_database(kind, when=now)
        if with_files:
            backup_files(when=now)
        prune()
    except BackupError as exc:
        _set('bk_last_error', str(exc))
        _set('bk_last_error_at', now.strftime('%Y-%m-%d %H:%M'))
        raise
    _set('bk_last_error', '')
    return entry


def run_nightly(app, now=None):
    """Hourly scheduler job: once a venue day, from 04:00, copy the database (photos on Mondays, or when the
    last archive is a week old), prune, and email a copy when it is due."""
    with app.app_context():
        try:
            now = now or _now()
            if now.hour < RUN_FROM_HOUR or not database_path():
                return None
            today = now.strftime('%Y-%m-%d')
            if any(f['what'] == 'db' and f['kind'] == 'daily' and f['when'].strftime('%Y-%m-%d') == today
                   for f in listing()):
                return None
            files = [f for f in listing() if f['what'] == 'files']
            weekly = not files or (now - files[0]['when']) >= timedelta(days=6, hours=12)
            try:
                entry = run('daily', with_files=weekly, now=now)
            except BackupError as exc:
                if _get('bk_alerted') != today:
                    _set('bk_alerted', today)
                    _alert(str(exc))
                print('Nightly backup failed:', exc)
                return None
            if _email_due(now):
                try:
                    email_copy(entry)
                    _set('bk_last_email', now.strftime('%Y-%m-%d %H:%M'))
                    _set('bk_last_email_error', '')
                except BackupError as exc:
                    _set('bk_last_email_error', str(exc))
                    print('Backup email not sent:', exc)
            print(f'Nightly backup made: {entry["name"]} ({entry["size"] // 1024} KB)')
            return entry
        except Exception as exc:
            db.session.rollback()
            print('Backup job error:', exc)
            return None
        finally:
            db.session.remove()
