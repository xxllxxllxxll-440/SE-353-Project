"""Small CSRF check for forms that change restaurant data."""

import hmac
import secrets

from flask import abort, request, session


def csrf_token():
    # Generate and persist a random per-session token on first use.
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


def check_csrf():
    # Compare submitted form token against session token in constant time to prevent timing attacks.
    submitted = request.form.get("_csrf_token", "")
    expected = session.get("_csrf_token", "")
    if not submitted or not expected or not hmac.compare_digest(submitted, expected):
        abort(400, description="The form expired. Refresh and try again.")