"""Stateless, per-user sessions.

After the Strava OAuth exchange we put the user's own Strava access token
inside an encrypted, signed session token (Fernet) and hand it to the browser.
The server stores nothing, so:
  * users can never see each other's data (no shared token file),
  * sessions survive Render restarts / redeploys and work with several workers,
  * the session dies when the Strava access token expires (~6 h); the refresh
    token is never kept.
"""
import base64
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Header, HTTPException

from src import config

# Hard upper bound, in case Strava ever returns a longer-lived token.
MAX_SESSION_SECONDS = 6 * 3600
# Stop accepting a session a bit before Strava's token actually expires.
EXPIRY_MARGIN_SECONDS = 60

_fernet = Fernet(
    base64.urlsafe_b64encode(hashlib.sha256(config.SECRET_KEY.encode()).digest())
)


@dataclass(frozen=True)
class Session:
    athlete_id: int
    access_token: str
    expires_at: int


def create_session_token(athlete_id: int, access_token: str, expires_at: int) -> str:
    payload = json.dumps(
        {"aid": athlete_id, "at": access_token, "exp": int(expires_at)},
        separators=(",", ":"),
    )
    return _fernet.encrypt(payload.encode()).decode()


def read_session_token(token: str) -> Optional[Session]:
    try:
        raw = _fernet.decrypt(token.encode(), ttl=MAX_SESSION_SECONDS)
        data = json.loads(raw)
        session = Session(int(data["aid"]), str(data["at"]), int(data["exp"]))
    except (InvalidToken, ValueError, KeyError, TypeError):
        return None
    if session.expires_at - EXPIRY_MARGIN_SECONDS <= time.time():
        return None
    return session


def require_session(authorization: Optional[str] = Header(default=None)) -> Session:
    """FastAPI dependency: `Authorization: Bearer <session token>`."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="not_authenticated")
    session = read_session_token(authorization[7:].strip())
    if session is None:
        raise HTTPException(status_code=401, detail="session_expired")
    return session
