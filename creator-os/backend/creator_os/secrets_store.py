"""Encrypted secret storage (Fernet). Used for OAuth tokens and API keys that the
owner enters in the dashboard. The encryption key lives only in the server
environment (CREATOR_OS_ENCRYPTION_KEY); it is never stored in the database."""
from __future__ import annotations

import json

from cryptography.fernet import Fernet

from .config import get_settings
from .db import SecretRecord, session, utcnow


class SecretsUnavailable(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = get_settings().encryption_key.get_secret_value()
    if not key:
        raise SecretsUnavailable("Set CREATOR_OS_ENCRYPTION_KEY (python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())').")
    return Fernet(key.encode())


def put(name: str, value: dict | str) -> None:
    blob = _fernet().encrypt(json.dumps(value).encode()).decode()
    with session() as s:
        rec = s.get(SecretRecord, name)
        if rec:
            rec.ciphertext, rec.updated_at = blob, utcnow()
        else:
            s.add(SecretRecord(name=name, ciphertext=blob))


def get(name: str):
    with session() as s:
        rec = s.get(SecretRecord, name)
        if not rec:
            return None
        data = rec.ciphertext
    return json.loads(_fernet().decrypt(data.encode()))


def delete(name: str) -> None:
    with session() as s:
        rec = s.get(SecretRecord, name)
        if rec:
            s.delete(rec)


def names() -> list[str]:
    with session() as s:
        return [r.name for r in s.query(SecretRecord).all()]


def resolve(name: str, env_value: str) -> str:
    """Environment value wins; otherwise a dashboard-entered encrypted value."""
    if env_value:
        return env_value
    try:
        v = get(name)
    except SecretsUnavailable:
        return ""
    return v if isinstance(v, str) else ""
