"""Public plan terms and the read-only, anonymous landing page forecast."""
import pytest
from fastapi.testclient import TestClient

from backend import aivideo, billing, main, payments

client = TestClient(main.app)


def test_public_catalog_tracks_checkout_and_quotas(monkeypatch):
    monkeypatch.setitem(billing.PLANS["pro"], "price_myr", 35)
    config = client.get("/app-config").json()
    assert config["qr_enabled"] is payments.enabled()
    assert config["video_enabled"] is aivideo.enabled()
    assert config["plans"].keys() == billing.PLANS.keys()
    for key, plan in billing.PLANS.items():
        assert config["plans"][key] == {
            "monthly": payments.list_price(key, 1), "yearly": payments.list_price(key, 12),
            "seats": plan["seats"], "runs": plan["monthly_optimizations"],
            "chats": plan["monthly_agent_messages"], "videos": plan["monthly_ai_videos"],
        }
    monkeypatch.setattr(payments, "enabled", lambda: False)
    assert client.get("/app-config").json()["qr_enabled"] is False


def test_preview_is_cached_and_does_not_use_a_workspace(monkeypatch):
    def forbid(*args, **kwargs):
        pytest.fail("Public previews must not access private libraries or consume quota")

    main._landing_preview.cache_clear()
    monkeypatch.setattr(main.repo, "kols_all", forbid)
    monkeypatch.setattr(main.calibration, "factor", forbid)
    monkeypatch.setattr(main, "check_and_consume_optimize", forbid)
    preview = client.get("/app-config").json()["preview"]
    assert [p["budget"] for p in preview] == [1000, 2500, 5000, 7500, 10000]
    for p in preview:
        assert set(p) == {"budget", "cost", "gmv", "roi", "count"}
        assert 0 < p["cost"] <= p["budget"]
        assert p["count"] > 0 and p["gmv"] > 0
        assert p["roi"] == round(p["gmv"] / p["cost"], 4)
    monkeypatch.setattr(main.tenancy, "load_template_seed", forbid)
    assert client.get("/app-config?budget=123").json()["preview"] == preview


@pytest.mark.parametrize("seed", [[], [{"category": "beauty", "country": "MY"}]])
def test_missing_or_invalid_seed_does_not_break_config(monkeypatch, seed):
    main._landing_preview.cache_clear()
    monkeypatch.setattr(main.tenancy, "load_template_seed", lambda: seed)
    try:
        config = client.get("/app-config").json()
        assert config["preview"] == []
        assert "email_enabled" in config and "plans" in config
    finally:
        main._landing_preview.cache_clear()
