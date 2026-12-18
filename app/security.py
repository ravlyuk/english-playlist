from datetime import timedelta

import jwt
from pwdlib import PasswordHash

from app.database import utc_now

_JWT_ALGORITHM = "HS256"
_password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _password_hasher.verify(password, password_hash)


def create_session_token(user_id: int, secret_key: str, ttl: timedelta) -> str:
    issued_at = utc_now()
    payload = {"sub": str(user_id), "iat": issued_at, "exp": issued_at + ttl}
    return jwt.encode(payload, secret_key, algorithm=_JWT_ALGORITHM)


def decode_session_token(token: str, secret_key: str) -> int | None:
    try:
        payload = jwt.decode(token, secret_key, algorithms=[_JWT_ALGORITHM])
        return int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None
