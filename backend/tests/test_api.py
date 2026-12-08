from __future__ import annotations

from fastapi.testclient import TestClient


def test_health(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_index_served(client: TestClient):
    r = client.get("/")
    assert r.status_code == 200
    assert "BKS" in r.text


def test_requires_auth(client: TestClient):
    for path in (
        "/api/portfolio/positions",
        "/api/portfolio/bond?key=RU000A000000",
        "/api/dashboard/summary",
        "/api/advisor/recommendations",
    ):
        r = client.get(path)
        assert r.status_code in (401, 403), f"{path} -> {r.status_code}"


def test_session_and_dashboard(client: TestClient, auth: dict[str, str]):
    r = client.get("/api/dashboard/summary", headers=auth)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["capital"] > 0
    assert data["weighted_ytm"] > 0
    assert data["issuers"], "должны быть эмитенты портфеля"
    assert any(i["issuer"] for i in data["issuers"])


def test_positions_and_transactions(client: TestClient, auth: dict[str, str]):
    r = client.get("/api/portfolio/positions", headers=auth)
    assert r.status_code == 200
    positions = r.json()
    assert positions, "тестовый портфель должен содержать позиции"
    assert all(p["current_price"] for p in positions)

    r = client.get("/api/portfolio/transactions", headers=auth)
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_bond_card(client: TestClient, auth: dict[str, str]):
    r = client.get("/api/portfolio/positions", headers=auth)
    positions = r.json()
    bond = next((p for p in positions if p["kind"] == "bond"), None)
    assert bond, "в тестовом портфеле должна быть облигация"

    key = bond["isin"] or bond["ticker"]
    r = client.get("/api/portfolio/bond", params={"key": key}, headers=auth)
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["kind"] == "bond"
    assert card["quantity"] > 0
    assert card["value"] > 0
    assert card["meta"] is not None, "должны быть метаданные MOEX"
    assert card["coupon"]["future"]["count"] > 0, "по графику есть будущие купоны"
    assert card["coupon"]["upcoming"][0]["amount"] > 0
    assert card["stats"]["invested"] is not None
    assert isinstance(card["positions"], list) and card["positions"]

    # по тикеру (SECID) карточка тоже находится
    ticker = card["ticker"]
    if ticker and ticker != key:
        r = client.get("/api/portfolio/bond", params={"key": ticker}, headers=auth)
        assert r.status_code == 200, r.text

    r = client.get("/api/portfolio/bond", params={"key": "RU0000000000"}, headers=auth)
    assert r.status_code == 404


def test_settings_roundtrip(client: TestClient, auth: dict[str, str]):
    r = client.get("/api/settings", headers=auth)
    assert r.status_code == 200
    settings = r.json()
    assert "max_issuer_share" in settings
    assert "ladder_issuer_targets" in settings

    new_targets = {"Тест Эмитент": 120, "ОФЗ": 300}
    r = client.put(
        "/api/settings",
        headers=auth,
        json={"max_issuer_share": 0.15, "ladder_issuer_targets": new_targets},
    )
    assert r.status_code == 200, r.text

    r = client.get("/api/settings", headers=auth)
    assert r.json()["ladder_issuer_targets"] == new_targets
    assert r.json()["max_issuer_share"] == 0.15

    # вернуть как было, чтобы не ломать остальные тесты
    client.put(
        "/api/settings",
        headers=auth,
        json={"max_issuer_share": settings["max_issuer_share"], "ladder_issuer_targets": settings["ladder_issuer_targets"]},
    )


def test_advisor_two_strategies(client: TestClient, auth: dict[str, str]):
    r = client.get("/api/advisor/recommendations", headers=auth)
    assert r.status_code == 200, r.text
    data = r.json()

    # лесенка
    ladder = data["ladder"]
    assert "issuer_targets" in ladder and "issuer_summary" in ladder
    for item in ladder["issuer_summary"]:
        assert {"issuer", "target_qty", "current_qty", "buy_qty"} <= set(item)

    # купонный доход / план
    r = client.get(
        "/api/advisor/plan",
        params={"target_monthly_coupon": 30000, "horizon_months": 24, "monthly_contribution": 15000},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["allocation"], "план должен распределять по бумагам/долям"
    assert "issuer" in plan["allocation"][0] and "share_pct" in plan["allocation"][0]
    assert plan["contribution_schedule"], "нужен помесячный график взносов"
    assert isinstance(plan["maturity_replacements"], list)


def test_advisor_goal(client: TestClient, auth: dict[str, str]):
    r = client.get(
        "/api/advisor/goal",
        params={"target_monthly_coupon": 20000, "assumed_ytm": 14},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["target_monthly_coupon"] == 20000
    assert body["required_additional_capital"] is not None


def test_ladder_persisted_via_api(client: TestClient, auth: dict[str, str]):
    targets = {"Газпром капитал": 100, "ЛУКОЙЛ": 200, "Минфин России": 300, "Сбербанк": 150}
    r = client.post("/api/advisor/ladder", headers=auth, json={"issuer_targets": targets})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["issuer_targets"] == targets
    assert isinstance(body["issuer_summary"], list)

    # перечитали заново — цели на месте
    r = client.get("/api/advisor/recommendations", headers=auth)
    assert r.json()["settings"]["ladder_issuer_targets"] == targets
    r = client.get("/api/settings", headers=auth)
    assert r.json()["ladder_issuer_targets"] == targets


def test_bks_sync_without_token_is_400(client: TestClient, auth: dict[str, str]):
    r = client.post("/api/bks/sync", headers=auth)
    assert r.status_code == 400
    assert "token" in r.json()["detail"].lower()


def test_bks_status(client: TestClient, auth: dict[str, str]):
    r = client.get("/api/bks/status", headers=auth)
    assert r.status_code == 200
    assert r.json()["connected"] is False


def test_calendar_weeks_52(client: TestClient, auth: dict[str, str]):
    r = client.get("/api/dashboard/calendar/weeks?weeks=52", headers=auth)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["weeks_count"] == 52
    assert len(data["weeks"]) == 52
    assert data["weeks"][0]["label"]
    assert all(w["start"] <= w["end"] for w in data["weeks"])

    paid = [w for w in data["weeks"] if w["has_payment"]]
    assert paid, "в тестовом портфеле должны быть купоны в ближайшие 52 недели"
    assert data["payment_weeks"] == len(paid)
    assert abs(sum(w["amount"] for w in data["weeks"]) - data["total"]) < 0.01
    assert all(i["amount"] > 0 for w in paid for i in w["items"])
