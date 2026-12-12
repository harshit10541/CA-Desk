"""Signed, expiring tokens. A Principal is only ever built from one of these.

Purposes are separate (different salts), so a client-link token can never be
replayed as a staff session, and so on.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from cadesk.domain.errors import ActionError, ErrorCode
from cadesk.domain.principal import Principal, PrincipalKind

STAFF_SESSION = "staff-session"
CLIENT_LINK = "client-link"  # sent to the client; exchanged for a client session
CLIENT_SESSION = "client-session"  # bound to one call
UPLOAD = "upload"

TTL = {
    STAFF_SESSION: 12 * 3600,
    CLIENT_LINK: 3 * 24 * 3600,
    CLIENT_SESSION: 2 * 3600,
    UPLOAD: 7 * 24 * 3600,
}


class TokenSigner:
    def __init__(self, secret_key: str) -> None:
        self._s = URLSafeTimedSerializer(secret_key)

    def sign(self, purpose: str, payload: dict[str, Any]) -> str:
        return self._s.dumps(payload, salt=purpose)

    def verify(self, purpose: str, token: str) -> dict[str, Any]:
        try:
            return self._s.loads(token, salt=purpose, max_age=TTL[purpose])
        except SignatureExpired:
            raise ActionError(ErrorCode.FORBIDDEN, "This link has expired.") from None
        except BadSignature:
            raise ActionError(ErrorCode.FORBIDDEN, "This link is not valid.") from None

    # -- principals ---------------------------------------------------------

    def staff_token(self, firm_id: str, user_id: str, role: str) -> str:
        return self.sign(STAFF_SESSION, {"f": firm_id, "u": user_id, "r": role})

    def staff_principal(self, token: str) -> Principal:
        p = self.verify(STAFF_SESSION, token)
        return Principal(kind=PrincipalKind(p["r"]), firm_id=p["f"], subject_id=p["u"])

    def client_link_token(self, firm_id: str, client_id: str, call_id: str) -> str:
        return self.sign(CLIENT_LINK, {"f": firm_id, "c": client_id, "k": call_id})

    def client_session_token(self, firm_id: str, client_id: str, call_id: str) -> str:
        return self.sign(CLIENT_SESSION, {"f": firm_id, "c": client_id, "k": call_id})

    def client_principal(self, token: str, purpose: str = CLIENT_SESSION) -> Principal:
        p = self.verify(purpose, token)
        return Principal.client(p["f"], p["c"], p["k"])


# --- passwords -------------------------------------------------------------------


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
    return hmac.compare_digest(digest.hex(), digest_hex)
