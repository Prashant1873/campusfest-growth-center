import secrets
from uuid import uuid4

from fastapi import HTTPException, Request


def session_scenario(request: Request) -> str:
    return request.session.setdefault("scenario_id", uuid4().hex)


def csrf_token(request: Request) -> str:
    return request.session.setdefault("csrf_token", secrets.token_urlsafe(24))


def require_csrf(request: Request, value: str) -> None:
    expected = request.session.get("csrf_token")
    if not expected or not value or not secrets.compare_digest(expected, value):
        raise HTTPException(403, "This form expired. Reload the page and try again.")
