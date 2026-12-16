"""Minimal in-process rate limiter (no extra dependency).

Good for a single gunicorn worker group on one VPS. If you scale to several
servers, swap this for Flask-Limiter with a Redis backend.
"""
import time
import threading
from collections import defaultdict, deque
from functools import wraps

from flask import request, jsonify, flash, redirect

_hits = defaultdict(deque)
_lock = threading.Lock()


def _client_ip():
    # Behind nginx, ProxyFix (wsgi.py) has already set remote_addr to the visitor's IP. Reading
    # X-Forwarded-For here would trust whatever the visitor sent and let them dodge the limit.
    return request.remote_addr or 'unknown'


def rate_limit(limit: int, per_seconds: int, scope: str = None):
    """Allow `limit` calls per `per_seconds` per client IP for the decorated view."""
    def decorator(view):
        key_scope = scope or view.__name__

        @wraps(view)
        def wrapper(*args, **kwargs):
            now = time.monotonic()
            key = (key_scope, _client_ip())
            with _lock:
                q = _hits[key]
                while q and now - q[0] > per_seconds:
                    q.popleft()
                if len(q) >= limit:
                    retry = int(per_seconds - (now - q[0])) + 1
                    if request.is_json or request.accept_mimetypes.best == 'application/json':
                        resp = jsonify({'success': False,
                                        'message': 'Too many requests. Please wait a moment and try again.'})
                        resp.status_code = 429
                        resp.headers['Retry-After'] = str(retry)
                        return resp
                    flash('Too many requests. Please wait a moment and try again.', 'warning')
                    return redirect(request.referrer or '/'), 302
                q.append(now)
            return view(*args, **kwargs)
        return wrapper
    return decorator
