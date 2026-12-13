"""Rider accounts and sign-in."""

from __future__ import annotations

import hashlib
import secrets


def hash_password(password: str, salt: bytes) -> str:
    """Slow key derivation so stolen hashes are expensive to guess."""
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def new_session_token() -> str:
    """Random token stored in the browser cookie after sign-in."""
    return secrets.token_urlsafe(32)


def is_adult(birth_year: int, this_year: int) -> bool:
    """Riders must be at least 18 years old."""
    return this_year - birth_year >= 18


def lock_after_failures(failed_logins: int) -> bool:
    """Block sign-in after five wrong passwords."""
    return failed_logins >= 5
