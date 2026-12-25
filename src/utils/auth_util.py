"""
Passwords are kept with Argon2id, as OWASP recommends. The ones from before are with
bcrypt, and change the next time that the person logs in.
"""

import bcrypt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi.concurrency import run_in_threadpool

MAX_PASSWORD_LENGTH = 128
BCRYPT_BYTES = 72
"""It never looked at what comes after"""

_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)
NO_PASSWORD = "none"
"""Of who only logs in with an account of somewhere else. Nothing is right for it"""
_NOBODY = _hasher.hash("the password of nobody")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a plain password against a hashed password.
    """
    if hashed_password.startswith("$2"):
        password = plain_password.encode()[:BCRYPT_BYTES]
        return b"\0" not in password and bcrypt.checkpw(
            password, hashed_password.encode()
        )
    try:
        return _hasher.verify(hashed_password, plain_password)
    except (VerificationError, InvalidHashError):
        return False


async def verify_password_of(password: str, hashed_password: str | None) -> bool:
    """
    The same, without stopping the other requests. Without a user it takes as long, or a
    quick answer would say that there is no account with this email.
    """
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    known = hashed_password if hashed_password != NO_PASSWORD else None
    right = await run_in_threadpool(verify_password, password, known or _NOBODY)
    return right and known is not None


def needs_new_hash(hashed_password: str) -> bool:
    return hashed_password.startswith("$2") or _hasher.check_needs_rehash(
        hashed_password
    )


def get_password_hash(password: str) -> str:
    """
    Hash a password.
    """
    return _hasher.hash(password)
