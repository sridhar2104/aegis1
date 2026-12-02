"""Sign-in and roles for the Control Tower.

Three roles, each a superset of the one before:
* viewer      read everything, ask the explainer, nothing that changes the network
* controller  approve or re-plan recovery plans, run scenarios, move work orders, pause the clock
* supervisor  everything a controller can do, plus reject all plans (hand over to manual) and reset the day

Tokens are stateless HMAC-signed JSON (no extra dependency). The signer's name and role are what the audit
trail records for every decision; the browser cannot claim to be someone else.

Users come from AEGIS_USERS ("user:password:role:Display Name;..."). Without it, three demo users exist:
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
import time

from fastapi import Header, HTTPException

from .config import settings

ROLES = ("viewer", "controller", "supervisor")
RANK = {r: i for i, r in enumerate(ROLES)}

_DEFAULT_USERS = "controller:controller:controller:Asha Rao;supervisor:supervisor:supervisor:Vikram Iyer;viewer:viewer:viewer:Guest viewer"


def _load_users() -> dict[str, dict]:
    users: dict[str, dict] = {}
    for item in (os.getenv("AEGIS_USERS") or _DEFAULT_USERS).split(";"):
        parts = item.strip().split(":", 3)
        if len(parts) < 3 or parts[2] not in RANK:
            continue
        users[parts[0]] = {"username": parts[0], "password": parts[1], "role": parts[2],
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


def issue(user: dict) -> str:
    body = _b64(json.dumps({"u": user["username"], "r": user["role"], "n": user["name"],
                            "exp": int(time.time()) + TOKEN_TTL}, separators=(",", ":")).encode())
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
        return {"username": data["u"], "role": data["r"], "name": data.get("n") or data["u"]}
    except Exception:
        return None


def login(username: str, password: str) -> dict | None:
    u = USERS.get(username or "")
    if not u or not hmac.compare_digest(u["password"].encode(), (password or "").encode()):
        return None
    return {"username": u["username"], "role": u["role"], "name": u["name"]}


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
