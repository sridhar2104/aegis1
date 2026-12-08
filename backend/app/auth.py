"""Sign-in and roles for the Control Tower.

Three roles, each a superset of the one before:
* viewer      read everything, ask the explainer, nothing that changes the network
* controller  approve or re-plan recovery plans, run scenarios, move work orders, pause the clock
* supervisor  everything a controller can do, plus reject all plans (hand over to manual) and reset the day

Tokens are stateless HMAC-signed JSON (no extra dependency). The signer's name and role are what the audit
trail records for every decision; the browser cannot claim to be someone else.

Users come from AEGIS_USERS ("user:password:role:Display Name;..."). The password may be a hash made with
`python -m app.auth hash <password>` (recommended); a plain one is hashed when the server starts, so no password
is kept or compared in the clear. Without AEGIS_USERS, three demo users exist:
controller/controller, supervisor/supervisor, viewer/viewer. AUTH_ENABLED=0 turns sign-in off: every request
then acts as an anonymous duty controller (the behaviour before sign-in existed).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time

from fastapi import Header, HTTPException

from .config import settings

ROLES = ("viewer", "controller", "supervisor")
RANK = {r: i for i, r in enumerate(ROLES)}

_DEFAULT_USERS = "controller:controller:controller:Asha Rao;supervisor:supervisor:supervisor:Vikram Iyer;viewer:viewer:viewer:Guest viewer"


HASH_PREFIX = "pbkdf2_sha256"
HASH_ITER = 200_000


def hash_password(password: str, salt: str | None = None, iterations: int = HASH_ITER) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations)
    return f"{HASH_PREFIX}${iterations}${salt}${dk.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, _ = stored.split("$", 3)
        return hmac.compare_digest(hash_password(password or "", salt, int(iterations)), stored)
    except ValueError:
        return False


def _load_users() -> dict[str, dict]:
    users: dict[str, dict] = {}
    for item in (os.getenv("AEGIS_USERS") or _DEFAULT_USERS).split(";"):
        parts = item.strip().split(":", 3)
        if len(parts) < 3 or parts[2] not in RANK:
            continue
        pw = parts[1] if parts[1].startswith(HASH_PREFIX + "$") else hash_password(parts[1])
        users[parts[0]] = {"username": parts[0], "password_hash": pw, "role": parts[2],
                           "name": parts[3] if len(parts) > 3 and parts[3] else parts[0]}
    return users


USERS = _load_users()
USING_DEMO_USERS = not os.getenv("AEGIS_USERS")
# a random secret means tokens end when the server restarts; set AUTH_SECRET to keep sessions across restarts
_SECRET = (os.getenv("AUTH_SECRET") or secrets.token_hex(32)).encode()
TOKEN_TTL = int(os.getenv("AUTH_TOKEN_TTL", str(12 * 3600)))
ANONYMOUS = {"username": "duty", "name": "Duty Controller", "role": "controller"}


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# Revoked sessions. shortcut: kept in memory, so a restart with a fixed AUTH_SECRET forgets them; move to the DB
# if tokens must stay revoked across restarts.
_revoked: dict[str, float] = {}          # token id -> its expiry (pruned once expired)
_revoked_before: dict[str, float] = {}   # username -> tokens issued before this time are void
_revoke_lock = threading.Lock()


def issue(user: dict) -> str:
    now = time.time()
    body = _b64(json.dumps({"u": user["username"], "r": user["role"], "n": user["name"], "iat": now,
                            "jti": secrets.token_hex(8), "exp": int(now) + TOKEN_TTL}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_SECRET, body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify(token: str) -> dict | None:
    try:
        body, sig = token.split(".", 1)
        good = _b64(hmac.new(_SECRET, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(_unb64(body))
        if data.get("exp", 0) < time.time() or data.get("r") not in RANK:
            return None
        if data.get("jti") in _revoked or data.get("iat", 0) < _revoked_before.get(data["u"], 0):
            return None
        return {"username": data["u"], "role": data["r"], "name": data.get("n") or data["u"],
                "jti": data.get("jti"), "exp": data["exp"]}
    except Exception:
        return None


def login(username: str, password: str) -> dict | None:
    u = USERS.get(username or "")
    if not u:
        check_password(password or "", _DUMMY_HASH)  # same work for unknown users: no username probing by timing
        return None
    if not check_password(password or "", u["password_hash"]):
        return None
    return {"username": u["username"], "role": u["role"], "name": u["name"]}


_DUMMY_HASH = hash_password(secrets.token_hex(8))


def revoke(user: dict) -> None:
    """Sign out: this token stops working at once."""
    with _revoke_lock:
        now = time.time()
        for k in [k for k, exp in _revoked.items() if exp < now]:
            del _revoked[k]
        if user.get("jti"):
            _revoked[user["jti"]] = user.get("exp", now + TOKEN_TTL)


def revoke_all(username: str) -> None:
    """Supervisor: end every session of this user (lost laptop, person left the shift)."""
    _revoked_before[username] = time.time()


def current_user(authorization: str | None) -> dict | None:
    if not settings.auth_enabled:
        return dict(ANONYMOUS)
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return verify(authorization[7:].strip())


def require(role: str):
    """FastAPI dependency: the signed-in user, who must hold at least `role`."""

    def dep(authorization: str | None = Header(default=None)) -> dict:
        user = current_user(authorization)
        if not user:
            raise HTTPException(401, "Sign in to do this.")
        if RANK[user["role"]] < RANK[role]:
            raise HTTPException(403, f"Your role ({user['role']}) can't do this. It needs a {role}.")
        return user

    return dep


def actor(user: dict) -> str:
    """How a person appears in the audit trail and approvals: name (role)."""
    return f"{user['name']} ({user['role']})"


def public(user: dict | None) -> dict | None:
    """The user as the browser sees it (no token id)."""
    return user and {k: user[k] for k in ("username", "role", "name")}


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "hash":
    print(hash_password(sys.argv[2]))
