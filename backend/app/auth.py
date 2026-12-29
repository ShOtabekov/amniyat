import hashlib
import hmac
import os
import secrets

from .db import Session, Token, User


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt.hex() + ":" + dk.hex()


def verify_password(pw: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split(":")
        dk = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False


def issue_token(user_id: int) -> str:
    tok = secrets.token_urlsafe(32)
    with Session() as s:
        s.add(Token(token=tok, user_id=user_id))
        s.commit()
    return tok


def user_for_token(tok: str | None):
    if not tok:
        return None
    with Session() as s:
        row = s.get(Token, tok)
        if not row:
            return None
        return s.get(User, row.user_id)
