"""A1 (Phase 8.4.1): the session is extended by the operator's activity only,
and never lasts more than 7 days."""

from datetime import datetime, timedelta, timezone

import pytest
from jose import jwt

from app import auth
from app.core.security import get_secret_key

EXTEND = "/api/v1/auth/session/extend"
CREDENTIALS = {"username": "admin", "password": "correct-horse-battery"}


@pytest.fixture()
def signed_in(client):
    client.post("/api/v1/setup/admin", json=CREDENTIALS)
    return client


def _claims(client) -> dict:
    return jwt.get_unverified_claims(client.cookies[auth.SESSION_COOKIE_NAME])


def _use(client, **claims) -> None:
    """Replaces the session cookie by one with these claims."""
    client.cookies.clear()
    token = jwt.encode({"sub": "admin", **claims}, get_secret_key(), algorithm=auth.AUTH_ALGORITHM)
    client.cookies.set(auth.SESSION_COOKIE_NAME, token)


def _now() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def test_activity_extends_the_session_and_reading_does_not(signed_in):
    _use(signed_in, exp=_now() + 60, auth_time=_now() - 3600)
    for path in ("/api/v1/auth/me", "/api/v1/external-backups/runs", "/api/v1/disks"):
        response = signed_in.get(path)
        assert response.status_code == 200 and "set-cookie" not in response.headers, path

    response = signed_in.post(EXTEND)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" in cookie
    assert auth.SESSION_COOKIE_NAME not in response.text and "ey" not in response.text  # no token in the body


def test_the_session_never_lasts_more_than_seven_days(signed_in):
    started = _now() - int(timedelta(days=7).total_seconds()) + 600  # 10 minutes left
    _use(signed_in, exp=_now() + 300, auth_time=started)
    response = signed_in.post(EXTEND)
    assert response.status_code == 200
    token = response.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    claims = jwt.get_unverified_claims(token)
    assert claims["auth_time"] == started  # an extension never restarts the 7 days
    assert claims["exp"] == started + int(timedelta(days=7).total_seconds())

    _use(signed_in, exp=_now() + 3600, auth_time=_now() - int(timedelta(days=7).total_seconds()) - 1)
    assert signed_in.get("/api/v1/auth/me").status_code == 401
    assert signed_in.post(EXTEND).status_code == 401


def test_a_session_opened_before_this_version_can_be_extended(signed_in):
    _use(signed_in, exp=_now() + 600)
    token = signed_in.post(EXTEND).headers["set-cookie"].split(";")[0].split("=", 1)[1]
    claims = jwt.get_unverified_claims(token)
    assert claims["auth_time"] <= _now()
    assert claims["exp"] > _now() + 3600


def test_only_a_live_session_of_this_page_is_extended(signed_in):
    assert signed_in.post(EXTEND, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert signed_in.post(EXTEND, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    _use(signed_in, exp=_now() - 1, auth_time=_now() - 3600)
    assert signed_in.post(EXTEND).status_code == 401
    signed_in.cookies.clear()
    assert signed_in.post(EXTEND).status_code == 401
    assert signed_in.get(EXTEND).status_code in (404, 405)  # never by a link


def test_the_real_time_stream_ends_with_the_session(signed_in, monkeypatch):
    """Otherwise the page of an expired session would look alive for an hour."""
    from app.api.routes import events as route

    seen = {}

    async def stream(*_args, max_seconds=None, **_kwargs):
        seen["max"] = max_seconds
        yield ": end\n\n"

    monkeypatch.setattr(route.events, "event_stream", stream)
    _use(signed_in, exp=_now() + 120, auth_time=_now() - 60)
    assert signed_in.get("/api/v1/events").status_code == 200
    assert 100 < seen["max"] <= 121
