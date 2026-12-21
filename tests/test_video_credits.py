"""Cross-workspace video cost and point accounting, with no real provider calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timezone
import uuid

from fastapi import HTTPException
import pytest

from backend import repo, video_credits as credits, video_pricing


def _tenant():
    tenant = uuid.uuid4().hex
    repo.user_create(f"{tenant}@paid.example", "dummy", tenant, "")
    repo.plan_set(tenant, "pro")
    return tenant


def _month(monkeypatch, m):
    monkeypatch.setattr(credits, "_now", lambda: datetime(2060, m, 1, tzinfo=timezone.utc))


def _attempt(tenant, duration=5, rid=None):
    try:
        return credits.reserve(tenant, {"duration": duration, "status": "starting", "request_id": rid}, True)
    except HTTPException as e:
        return e.status_code


def test_parallel_requests_cannot_overspend_last_global_credit(monkeypatch):
    _month(monkeypatch, 1)
    monkeypatch.setenv("VIDEO_MONTHLY_BUDGET_USD", "0.25")
    tenants = [_tenant() for _ in range(4)]
    # Independent workers do not share a Python mutex. Exercise the DB lock alone.
    monkeypatch.setattr(repo, "_write_lock", nullcontext())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_attempt, tenants))
    assert results.count(503) == 3
    assert credits.budget_status()["reserved_usd"] == 0.25
    for tenant in tenants:
        repo.tenant_wipe(tenant)
    assert credits.budget_status()["reserved_usd"] == 0.25


def test_parallel_reservations_and_stale_poll_results(monkeypatch):
    _month(monkeypatch, 2)
    tenant = _tenant()
    with ThreadPoolExecutor(max_workers=4) as pool:
        duplicate = list(pool.map(lambda _: _attempt(tenant, rid="same-request"), range(4)))
        assert sum(new for _, new in duplicate) == 1
        jobs = list(pool.map(lambda _: _attempt(tenant, duration=10), range(4)))
    assert jobs.count(402) == 3
    assert credits.summary(tenant)["used"] == 3
    assert credits.budget_status()["reserved_usd"] == 0.75
    first = duplicate[0][0]
    credits.save(tenant, {**first, "prediction_id": "pred"})
    job, claimed = credits.claim_poll(tenant, first["id"])
    assert claimed and not credits.claim_poll(tenant, first["id"])[1]
    credits.save(tenant, {**job, "status": "failed"})
    stale = credits.save(tenant, {**job, "status": "succeeded"})
    assert stale["status"] == "failed" and credits.summary(tenant)["used"] == 2


def test_migration_counts_old_jobs_and_preserves_purchased_credits_across_months(monkeypatch):
    _month(monkeypatch, 3)
    tenant = _tenant()
    for status in ("succeeded", "failed"):
        repo.doc_add(tenant, credits.KIND, {"status": status, "duration": 10}, credits._now().isoformat())
    assert credits.summary(tenant)["used"] == 2
    assert credits.budget_status()["reserved_usd"] == 1
    repo.order_create(tenant_id=tenant, order_no=uuid.uuid4().hex[:12], email="owner@example.com",
                      plan="video_pack", months=0, video_points=5, amount=20, status="paid")
    job, _ = _attempt(tenant, duration=10)
    credits.save(tenant, {**job, "status": "succeeded"})
    credits.remove(tenant, job["id"])
    assert credits.summary(tenant)["extra"] == 4 and credits.summary(tenant)["used"] == 3
    monkeypatch.setenv("VIDEO_COST_PER_5S_USD", "0.31")
    assert credits.budget_status()["reserved_usd"] == 1.5  # never reprice a past reservation
    _month(monkeypatch, 4)
    assert credits.budget_status()["reserved_usd"] == 0
    assert credits.summary(tenant)["remaining"] == 7
    repo.plan_set(tenant, "free")
    assert credits.summary(tenant)["extra"] == 4 and credits.summary(tenant)["remaining"] == 0
    repo.plan_set(tenant, "team")
    assert credits.summary(tenant)["remaining"] == 16


def test_no_implicitly_free_provider_calls(monkeypatch):
    _month(monkeypatch, 5)
    assert video_pricing.policy() == dict(pro=3, team=12, pack_points=5, pack_myr=20,
                                          monthly_usd=20, unit_usd=0.25)
    monkeypatch.setenv("VIDEO_MONTHLY_BUDGET_USD", "0")
    assert _attempt(_tenant()) == 503
    for value in ("nan", "0", "-1", "0.001"):
        monkeypatch.setenv("VIDEO_COST_PER_5S_USD", value)
        with pytest.raises(ValueError):
            video_pricing.policy()
