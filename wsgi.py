"""Production entry point: gunicorn wsgi:app"""
from werkzeug.middleware.proxy_fix import ProxyFix

from app import create_app

app = create_app('production')
# nginx sits in front (deploy/nginx-alpago.conf): trust its one hop for the client IP and https,
# so links built with _external=True start with https:// and rate limits see the real visitor.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
