from __future__ import annotations

from fastapi.testclient import TestClient


def test_register_login_and_update_account(client: TestClient):
    email, password = "account-test@example.com", "secret-pass-1"
    r = client.post("/api/auth/register", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    assert r.json()["has_bks_token"] is False

    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == email

    new_email, new_password = "account-updated@example.com", "secret-pass-2"
    r = client.patch(
        "/api/auth/me",
        headers=headers,
        json={"current_password": password, "email": new_email, "new_password": new_password},
    )
    assert r.status_code == 200, r.text
    assert r.json()["email"] == new_email

    assert client.post("/api/auth/login", json={"email": new_email, "password": new_password}).status_code == 200
    assert client.post("/api/auth/login", json={"email": new_email, "password": password}).status_code == 401


def test_update_account_rejects_wrong_password(client: TestClient):
    email, password = "wrong-pass@example.com", "secret-pass-1"
    client.post("/api/auth/register", json={"email": email, "password": password})
    token = client.post("/api/auth/login", json={"email": email, "password": password}).json()["access_token"]
    r = client.patch(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
        json={"current_password": "not-the-password", "new_password": "another-pass-2"},
    )
    assert r.status_code == 400
