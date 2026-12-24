"""Session authentication for the operator UI.

* Accounts live in the `users` table (see app/services/users.py).
* Login sets a signed JWT in an HttpOnly, SameSite=Lax cookie (Secure unless
  AUTH_COOKIE_SECURE=false). The browser never sees the token, so it cannot be
  read by injected scripts; SameSite=Lax keeps it off cross-site writes, and
  unsafe methods must come from this origin (`require_same_origin`).
* A session lasts `auth_token_expire_minutes`. The page asks for more only when
  the operator really uses it (`POST /auth/session/extend`), up to
  MAX_SESSION_DAYS after the sign-in: reading data never extends anything.
* There is no switch to disable authentication.
"""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from jose import JWTError, jwt
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import get_secret_key, validate_secret_key
from app.db.session import get_db
from app.services.users import authenticate, get_user, set_user_language

SESSION_COOKIE_NAME = "pbo_session"
AUTH_ALGORITHM = "HS256"
MAX_AUTH_TOKEN_EXPIRE_MINUTES = 180
MAX_SESSION_DAYS = 7

router = APIRouter(prefix="/auth", tags=["auth"])

# Lightweight in-process login lockout. Deployments run one uvicorn worker, so
# a module-level dict is enough to slow down brute force on the admin account.
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 300
_login_attempts_lock = Lock()
_login_attempts: dict[str, list[float]] = defaultdict(list)


def _login_client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _prune_attempts(key: str, now: float) -> list[float]:
    attempts = [attempt for attempt in _login_attempts[key] if now - attempt < LOGIN_WINDOW_SECONDS]
    _login_attempts[key] = attempts
    return attempts


def _assert_login_not_locked_out(key: str) -> None:
    now = time.monotonic()
    with _login_attempts_lock:
        attempts = _prune_attempts(key, now)
        if len(attempts) >= LOGIN_MAX_ATTEMPTS:
            # The lock ends when the oldest counted failure leaves the window:
            # the login screen tells how long to wait (Retry-After, seconds).
            retry_after = max(1, int(LOGIN_WINDOW_SECONDS - (now - attempts[0])) + 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"code": "login_locked", "message": "Too many failed login attempts. Try again later.", "retry_after": retry_after},
                headers={"Retry-After": str(retry_after)},
            )


def _register_failed_login(key: str) -> int:
    """Counts a failure; returns how many attempts are left before the lock."""
    now = time.monotonic()
    with _login_attempts_lock:
        attempts = _prune_attempts(key, now)
        attempts.append(now)
        return max(0, LOGIN_MAX_ATTEMPTS - len(attempts))


def reset_login_attempts() -> None:
    with _login_attempts_lock:
        _login_attempts.clear()


class SessionInfo(BaseModel):
    username: str
    expires_at: datetime | None = None
    # UI language stored for this account (None: not chosen yet).
    language: str | None = None


class PreferencesUpdate(BaseModel):
    language: Literal["en", "fr"]


def validate_auth_settings() -> None:
    """Fail startup early when the signing/encryption key is unsafe."""
    validate_secret_key()


def _token_lifetime() -> timedelta:
    minutes = get_settings().auth_token_expire_minutes
    return timedelta(minutes=max(5, min(int(minutes), MAX_AUTH_TOKEN_EXPIRE_MINUTES)))


def _session_end(auth_time: datetime) -> datetime:
    return auth_time + timedelta(days=MAX_SESSION_DAYS)


def _create_access_token(username: str, auth_time: datetime) -> tuple[str, datetime]:
    """`auth_time` = the sign-in, kept from one extension to the next."""
    expires_at = min(datetime.now(timezone.utc) + _token_lifetime(), _session_end(auth_time))
    claims = {"sub": username, "exp": expires_at, "auth_time": int(auth_time.timestamp())}
    return jwt.encode(claims, get_secret_key(), algorithm=AUTH_ALGORITHM), expires_at


# Lax, not Strict: browsers withhold Strict cookies on navigations they deem
# cross-site (a link from the Proxmox UI, a chat, a bookmark manager, opening an
# API URL from another app…), so `/api/v1/...` opened in a tab answered
# "Not authenticated" while the page's own fetch() calls worked. Lax still
# keeps the cookie off cross-site POST/PUT/PATCH/DELETE (CSRF), and
# `require_same_origin` rejects unsafe cookie requests from another origin.
SESSION_COOKIE_SAMESITE = "lax"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def require_same_origin(request: Request) -> None:
    """Defense in depth for cookie-authenticated writes: only what the browser
    labels `same-origin` (the UI) or `none` (typed by the user) goes through.
    `same-site` is refused too: SameSite=Lax sends the cookie to every host and
    port of the same domain, so another app next to PBO could write.

    Without the header the request is accepted: browsers leave it out on plain
    http:// (AUTH_COOKIE_SECURE=false), old ones and scripts (curl) never send
    it. SameSite=Lax still blocks cross-site writes there. The page and the API
    share the public address, so a reverse proxy changes nothing; Origin is not
    compared with Host because a proxy may rewrite Host."""
    if request.method not in UNSAFE_METHODS or SESSION_COOKIE_NAME not in request.cookies:
        return
    site = request.headers.get("sec-fetch-site", "").strip().lower()
    if site and site not in {"same-origin", "none"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Request from another site refused.")


def start_session(
    response: Response, username: str, *, language: str | None = None, auth_time: datetime | None = None
) -> SessionInfo:
    now = datetime.now(timezone.utc)
    token, expires_at = _create_access_token(username, auth_time or now)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=round((expires_at - now).total_seconds()),
        httponly=True,
        secure=get_settings().auth_cookie_secure,
        samesite=SESSION_COOKIE_SAMESITE,
        path="/",
    )
    return SessionInfo(username=username, expires_at=expires_at, language=language)


def end_session(response: Response) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=get_settings().auth_cookie_secure,
        samesite=SESSION_COOKIE_SAMESITE,
    )


credentials_exception = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
)


def _read_session(request: Request) -> tuple[object, datetime, datetime]:
    """(username, sign-in, expiry) of a session cookie that is still valid."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise credentials_exception
    try:
        payload = jwt.decode(token, get_secret_key(), algorithms=[AUTH_ALGORITHM])
    except JWTError:
        raise credentials_exception from None
    expires_at = datetime.fromtimestamp(payload.get("exp") or 0, timezone.utc)
    if "auth_time" in payload:
        auth_time = datetime.fromtimestamp(payload["auth_time"], timezone.utc)
    else:  # opened before the extension existed: it had its full lifetime
        auth_time = min(expires_at - _token_lifetime(), datetime.now(timezone.utc))
    if _session_end(auth_time) <= datetime.now(timezone.utc):
        raise credentials_exception
    return payload.get("sub"), auth_time, expires_at


def session_seconds_left(request: Request) -> float:
    return (_read_session(request)[2] - datetime.now(timezone.utc)).total_seconds()


def get_current_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> str:
    """Validate the session cookie and return the username of an existing account."""
    require_same_origin(request)
    username = _read_session(request)[0]
    if not isinstance(username, str) or get_user(db, username) is None:
        raise credentials_exception
    return username


CurrentUser = Annotated[str, Depends(get_current_user)]


@router.post("/token", response_model=SessionInfo)
def login(
    request: Request,
    response: Response,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[Session, Depends(get_db)],
) -> SessionInfo:
    """Check username/password and open a cookie session."""
    client_key = _login_client_key(request)
    _assert_login_not_locked_out(client_key)

    user = authenticate(db, form_data.username, form_data.password)
    if user is None:
        remaining = _register_failed_login(client_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "login_invalid", "message": "Incorrect username or password", "attempts_left": remaining, "lock_minutes": LOGIN_WINDOW_SECONDS // 60},
        )

    return start_session(response, user.username, language=user.language)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response) -> Response:
    end_session(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/session/extend", response_model=SessionInfo)
def extend_session(request: Request, response: Response, username: CurrentUser) -> SessionInfo:
    """The operator is using the page (A1, Phase 8.4.1). Only the page calls it,
    after a click or a key: neither the stream nor the refreshes do."""
    return start_session(response, username, auth_time=_read_session(request)[1])


@router.get("/me", response_model=SessionInfo)
def me(username: CurrentUser, db: Annotated[Session, Depends(get_db)]) -> SessionInfo:
    user = get_user(db, username)
    return SessionInfo(username=username, language=user.language if user else None)


@router.put("/me/preferences", response_model=SessionInfo)
def update_preferences(
    payload: PreferencesUpdate, username: CurrentUser, db: Annotated[Session, Depends(get_db)]
) -> SessionInfo:
    """UI language of this account (also kept in localStorage before login)."""
    user = set_user_language(db, username, payload.language)
    return SessionInfo(username=username, language=user.language if user else None)
