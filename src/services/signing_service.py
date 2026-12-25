"""
The keys that sign the logins of the apps. They are made here, change by themselves, and
are encrypted in the database, so there is no setting to fill in.
"""

import base64
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi.concurrency import run_in_threadpool
from fastapi_async_sqlalchemy import db
from sqlalchemy import select, text

from src.configs.envs import Config
from src.database.models.openid import SigningKey

ALGORITHM = "RS256"
"""The one that every library of OpenID Connect has to know"""
CHANGE_AFTER = timedelta(days=90)
SHOWN = 3
"""How many public keys the apps see, so that a new one doesn't end what is signed"""
LOCK = 4_172_025


def _box() -> Fernet:
    derived = HKDF(hashes.SHA256(), 32, None, b"arta signing keys").derive(
        Config.AUTH.SECRET_KEY.encode()
    )
    return Fernet(base64.urlsafe_b64encode(derived))


def _make() -> tuple[str, dict[str, Any]]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    return _box().encrypt(pem).decode(), {"kty": "RSA", "n": public["n"], "e": "AQAB"}


class SigningService:
    @staticmethod
    async def sign(claims: dict[str, Any]) -> str:
        kid, pem = await SigningService._current()
        return await run_in_threadpool(
            jwt.encode, claims, pem, ALGORITHM, headers={"kid": kid}
        )

    @staticmethod
    async def public_keys() -> list[dict[str, Any]]:
        await SigningService._current()
        newest = select(SigningKey).order_by(SigningKey.id.desc()).limit(SHOWN)
        return [
            {**key.public_jwk, "kid": key.kid, "use": "sig", "alg": ALGORITHM}
            for key in await db.session.scalars(newest)
        ]

    @staticmethod
    async def _current() -> tuple[str, bytes]:
        found = await SigningService._newest()
        if not found:
            # Only one instance makes it, and the others wait and use it
            await db.session.execute(
                text("select pg_advisory_xact_lock(:n)"), {"n": LOCK}
            )
            found = await SigningService._newest()
        if not found:
            private_key, public_jwk = await run_in_threadpool(_make)
            await SigningKey.new(
                kid=secrets.token_hex(8), private_key=private_key, public_jwk=public_jwk
            )
            found = await SigningService._newest()
        return found

    @staticmethod
    async def _newest() -> tuple[str, bytes] | None:
        key = await db.session.scalar(
            select(SigningKey).order_by(SigningKey.id.desc()).limit(1)
        )
        if not key or datetime.now(timezone.utc) - key.created_at > CHANGE_AFTER:
            return None
        try:
            return key.kid, _box().decrypt(key.private_key.encode())
        except InvalidToken:
            return None  # SECRET_KEY changed
