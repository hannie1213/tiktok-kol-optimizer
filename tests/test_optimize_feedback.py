"""Budget feedback and metering on a fresh Free workspace."""
import uuid

import pytest
from fastapi.testclient import TestClient

from backend import main, tenancy


@pytest.fixture
def merchant(monkeypatch):
    monkeypatch.setattr(tenancy, "load_template_seed", lambda: [])
    client = TestClient(main.app)
    account = client.post("/auth/register", json={
        "email": f"budget-{uuid.uuid4().hex}@example.com", "password": "secret123",
    })
    assert account.status_code == 200, account.text
    client.headers["Authorization"] = f"Bearer {account.json()['token']}"
    # The cheaper creator in another market must not distort the minimum.
    for country, cost in [("MY", 400), ("MY", 150.75), ("TH", 50)]:
        r = client.post("/kols/add", json={
            "name": f"Creator {cost}", "country": country, "category": "toys",
            "followers": 100000, "engagement_rate": 0, "cost": cost,
        })
        assert r.status_code == 200, r.text
    return client


def runs(client):
    return client.get("/billing/info").json()["usage"]["optimize_runs"]


@pytest.mark.parametrize("country, count, minimum", [("MY", 2, 150.75), ("SG", 0, None)])
def test_unaffordable_or_missing_creators_skip_solvers_and_quota(merchant, monkeypatch, country, count, minimum):
    def unexpected_solver(*args, **kwargs):
        pytest.fail("No feasible creator, so no solver should run")

    monkeypatch.setattr(main, "simulated_annealing", unexpected_solver)
    r = merchant.post("/optimize", json={"budget": 150.74, "category": "toys", "countries": [country]})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["candidates"] == count
    assert data.get("min_cost") == minimum
    assert data["best_algorithm"] == "none"
    assert data["selected_kols"] == [] and data["results"] == {}
    assert data["total_cost"] == data["total_gmv"] == data["roi"] == 0
    assert runs(merchant) == 0


def test_exact_budget_with_zero_engagement_returns_reasons_and_charges_once(merchant):
    payload = {"budget": 150.75, "countries": ["MY"], "category": "toys"}
    r = merchant.post("/optimize", json=payload)
    assert r.status_code == 200, r.text
    data = r.json()
    assert "min_cost" not in data
    assert data["total_cost"] == payload["budget"]
    assert len(data["results"]) == 6
    selected, = data["selected_kols"]
    assert selected["engagement_rate"] == 0
    for lang in ("en", "zh"):
        assert any("0.0%" in text for text in selected["reasons_i18n"][lang])
    assert merchant.post("/optimize-plans", json=payload).status_code == 200
    assert runs(merchant) == 1
