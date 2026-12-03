"""Sign-in and roles: who may change the network, and that the audit trail records the signed-in person.

    cd backend && python -m pytest -q tests/test_auth.py
"""
import os
import sys

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_aegis.db")
os.environ.setdefault("LIVE_WEATHER", "0")
os.environ.setdefault("GEMINI_API_KEY", "")
os.environ["AUTH_ENABLED"] = "1"
os.environ.pop("AEGIS_USERS", None)  # use the built-in demo accounts
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

fastapi_testclient = pytest.importorskip("fastapi.testclient")

from app import auth  # noqa: E402
from app.config import settings  # noqa: E402

settings.auth_enabled = True


@pytest.fixture(scope="module")
def client():
    from app.main import app

    with fastapi_testclient.TestClient(app) as c:
        yield c


def _token(c, user):
    r = c.post("/api/auth/login", json={"username": user, "password": user})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_token_round_trip_and_tamper():
    tok = auth.issue({"username": "u", "role": "controller", "name": "U"})
    assert auth.verify(tok)["role"] == "controller"
    body, sig = tok.split(".")
    assert auth.verify(f"{body}.{sig[:-2]}xx") is None
    assert auth.verify("garbage") is None


def test_wrong_password_rejected(client):
    assert client.post("/api/auth/login", json={"username": "controller", "password": "nope"}).status_code == 401


def test_changes_need_sign_in(client):
    assert client.post("/api/clock", json={"action": "pause"}).status_code == 401
    assert client.post("/api/reset").status_code == 401


def test_role_ladder(client):
    viewer, controller, supervisor = (_token(client, u) for u in ("viewer", "controller", "supervisor"))
    assert client.post("/api/clock", json={"action": "pause"}, headers=viewer).status_code == 403
    assert client.post("/api/clock", json={"action": "resume"}, headers=controller).status_code == 200
    assert client.post("/api/reset", headers=controller).status_code == 403
    assert client.post("/api/reset", headers=supervisor).status_code == 200


def test_audit_records_signed_in_user_not_body(client):
    sup = _token(client, "supervisor")
    client.post("/api/reset", headers=sup)
    # a name sent by the browser never reaches the audit trail
    ctl = _token(client, "controller")
    r = client.post("/api/disruptions/does-not-exist/decision", json={"action": "reject", "controller": "Someone Else"}, headers=ctl)
    assert r.status_code == 404
    actors = [a["actor"] for a in client.get("/api/audit").json()]
    assert "human:Vikram Iyer (supervisor)" in actors
    assert not any("Someone Else" in a for a in actors)


def test_me_lists_demo_accounts_without_passwords(client):
    me = client.get("/api/auth/me").json()
    assert me["auth_enabled"] is True and me["user"] is None
    assert {u["role"] for u in me["demo_users"]} == {"viewer", "controller", "supervisor"}
    assert all("password" not in u for u in me["demo_users"])


def test_help_desk_needs_sign_in(client):
    pnr = client.get("/api/sample-pnrs").json()[0]["pnr"]
    h = client.post(f"/api/passengers/{pnr}/handoff", json={"lang": "en", "chat": []}).json()
    assert client.get("/api/handoffs").status_code == 401
    url = f"/api/handoffs/{h['id']}/reply"
    assert client.post(url, json={"text": "hi"}).status_code == 401
    assert client.post(url, json={"text": "hi"}, headers=_token(client, "viewer")).status_code == 403
    assert client.post(url, json={"text": "hi"}, headers=_token(client, "controller")).json()[0]["messages"][-1]["text"] == "hi"
    r = client.post(f"/api/passengers/{pnr}/needs", json={"need": "unaccompanied_minor", "on": True})
    assert r.status_code == 409 and r.json()["detail"]["message"]
