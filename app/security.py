"""Session-bound CSRF checks for HTML forms and same-origin requests."""
import secrets
from flask import request, session, abort


def install_guards(app):
    def csrf_token():
        return session.setdefault('_csrf', secrets.token_urlsafe(32))

    app.jinja_env.globals['csrf_token'] = csrf_token

    @app.before_request
    def guard():
        if request.method in ('GET','HEAD','OPTIONS'):
            return
        provided = request.headers.get('X-CSRFToken') or request.form.get('csrf_token','')
        if not provided or not secrets.compare_digest(provided.encode(), csrf_token().encode()):
            abort(400, description='Your session changed. Reload the page before saving.')

    @app.after_request
    def private(response):
        if request.endpoint != 'static':
            response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        return response
