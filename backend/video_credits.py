"""Atomic AI video metering.

Each job is its debit. Failed jobs are excluded, and deleting a clip keeps
only the metering fields so neither operation can mint credits. A separate
system counter records estimated provider spend for *every* submission, even
after a failed request or a wiped workspace. No network I/O inside the lock.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, text

from backend import repo, video_pricing
from backend.auth import DEMO_SUFFIX
from backend.db import PaymentOrder, TenantDoc, TenantPlan, User

KIND = "ai_video"
_DELETED = "video_debit"
RUNNING = ("starting", "processing")


def _now():
    return datetime.now(timezone.utc)


@contextmanager
def _locked():
    """Serialise even the first reservation across server processes."""
    with repo._write_lock, repo._session() as s:
        if s.bind.dialect.name == "sqlite":
            s.execute(text("BEGIN IMMEDIATE"))
        else:
            s.execute(text("SELECT pg_advisory_xact_lock(735492518)"))
        yield s


def _paid_plan(s, tenant_id: str) -> str | None:
    plan = s.get(TenantPlan, tenant_id)
    if not plan or plan.plan not in ("pro", "team") or not repo._plan_active(plan):
        return None
    owner = s.scalar(select(User.email).where(User.tenant_id == tenant_id, User.role == "owner"))
    if not owner or owner.endswith(DEMO_SUFFIX):
        return None
    # Trials and referral-only grants also look like Pro in the plan table.
    if plan.expires_at and s.scalar(select(TenantDoc.id).where(
        TenantDoc.tenant_id == tenant_id, TenantDoc.kind.in_(("trial", "video_promo")),
        TenantDoc.doc["ends_at"].as_string() == plan.expires_at,
    ).limit(1)):
        return None
    return plan.plan


def paid_member(tenant_id: str) -> bool:
    with repo._session() as s:
        return bool(_paid_plan(s, tenant_id))


def _cents(amount) -> int:
    return int(Decimal(str(amount)) * 100)


def _budget(s, now, policy):
    month = now.strftime("%Y-%m")
    kind = f"video_budget:{month}"
    row = s.scalar(select(TenantDoc).where(
        TenantDoc.tenant_id == repo.SYSTEM_TENANT, TenantDoc.kind == kind))
    unit = _cents(policy["unit_usd"])
    if row is None:
        # Seed once from clips submitted before the upgrade, including failures.
        durations = s.scalars(select(TenantDoc.doc["duration"].as_integer()).where(
            TenantDoc.kind.in_((KIND, _DELETED)), TenantDoc.created_at.startswith(month)))
        spent = sum(2 if d == 10 else 1 for d in durations) * unit
        row = TenantDoc(tenant_id=repo.SYSTEM_TENANT, kind=kind,
                        created_at=now.isoformat(), doc={"cents": spent})
        s.add(row)
    spent = row.doc["cents"]
    available = max(0, _cents(policy["monthly_usd"]) - spent) // unit
    return row, dict(month=month, limit_usd=policy["monthly_usd"], reserved_usd=spent / 100,
                     unit_usd=policy["unit_usd"], available_points=available)


def budget_status() -> dict:
    with _locked() as s:
        return _budget(s, _now(), video_pricing.policy())[1]


def _balance(s, tenant_id, budget, policy):
    plan = _paid_plan(s, tenant_id)
    limit = policy[plan] if plan else 0
    # Count all paid packs, including those from earlier subscription periods.
    extra = s.scalar(select(func.sum(PaymentOrder.video_points)).where(
        PaymentOrder.tenant_id == tenant_id, PaymentOrder.plan == "video_pack",
        PaymentOrder.status == "paid")) or 0
    used = running = 0
    jobs = s.execute(select(TenantDoc.created_at, TenantDoc.doc["status"].as_string(),
                            TenantDoc.doc["duration"].as_integer(), TenantDoc.doc["extra"].as_integer())
                     .where(TenantDoc.tenant_id == tenant_id, TenantDoc.kind.in_((KIND, _DELETED))))
    for created, status, duration, purchased in jobs:
        if status == "failed":
            continue
        running += int(status in RUNNING)
        extra -= purchased or 0
        if created.startswith(budget["month"]):
            used += (2 if duration == 10 else 1) - (purchased or 0)
    available = budget["available_points"]
    return running, dict(paid_member=bool(plan), used=used, limit=limit, extra=max(0, extra),
                         remaining=(max(0, limit - used) + max(0, extra)) if plan else 0,
                         budget_available=available >= 1, max_duration=5 * min(2, available),
                         can_buy=bool(plan) and available >= policy["pack_points"],
                         pack_points=policy["pack_points"], pack_myr=policy["pack_myr"])


def summary(tenant_id: str) -> dict:
    with _locked() as s:
        policy = video_pricing.policy()
        _, budget = _budget(s, _now(), policy)
        return _balance(s, tenant_id, budget, policy)[1]


def open_pack_order(**fields) -> dict:
    """Serialize pack checkout with other purchases and the last video debit."""
    tenant_id = fields["tenant_id"]
    with _locked() as s:
        if not _paid_plan(s, tenant_id):
            raise HTTPException(403, "An active paid membership is required to buy video credits.")
        policy = video_pricing.policy()
        _, budget = _budget(s, _now(), policy)
        if budget["available_points"] < policy["pack_points"]:
            raise HTTPException(503, "Video credit purchases are temporarily paused.")
        # Two tabs can both pass the earlier checkout check before either inserts.
        existing = s.scalar(select(PaymentOrder).where(
            PaymentOrder.tenant_id == tenant_id, PaymentOrder.plan == "video_pack",
            PaymentOrder.status.in_(repo.ORDER_OPEN)))
        if existing:
            if existing.status != "submitted" and (existing.payment_method != fields["payment_method"]
                                                    or existing.qr_version != fields["qr_version"]):
                raise HTTPException(409, "Review the existing order before changing payment method.")
            return repo._order_to_dict(existing)
        order = PaymentOrder(**fields, video_points=policy["pack_points"])
        s.add(order)
        s.flush()
        return repo._order_to_dict(order)


def reserve(tenant_id: str, job: dict, allow_extra: bool, max_extra: int | None = None) -> tuple[dict, bool]:
    """Persist both debits before contacting the provider. Return (job, is_new)."""
    with _locked() as s:
        if job.get("request_id"):
            previous = s.scalar(select(TenantDoc).where(
                TenantDoc.tenant_id == tenant_id, TenantDoc.kind.in_((KIND, _DELETED)),
                TenantDoc.doc["request_id"].as_string() == job["request_id"]))
            if previous:
                if previous.kind == _DELETED:
                    raise HTTPException(409, "This video request was already deleted.")
                return repo._doc_to_dict(previous), False
        now, policy = _now(), video_pricing.policy()
        counter, budget = _budget(s, now, policy)
        running, balance = _balance(s, tenant_id, budget, policy)
        points = job["duration"] // 5
        extra = max(0, points - max(0, balance["limit"] - balance["used"]))
        if not balance["paid_member"]:
            raise HTTPException(402, "AI video requires an active paid Pro or Team plan.")
        if budget["available_points"] < points:
            raise HTTPException(503, "The monthly AI video budget is too low for this duration.")
        if balance["remaining"] < points:
            raise HTTPException(402, "Not enough AI video credits. Buy a credit pack or wait for the monthly reset.")
        if extra and (not allow_extra or (max_extra is not None and extra > max_extra)):
            raise HTTPException(409, "Confirm use of purchased AI video credits before generating.")
        if running >= 3:
            raise HTTPException(409, "Three videos are already being generated — wait for one to finish.")
        counter.doc = {"cents": counter.doc["cents"] + points * _cents(policy["unit_usd"])}
        row = TenantDoc(tenant_id=tenant_id, kind=KIND, created_at=now.isoformat(),
                        doc={**job, "extra": extra})
        s.add(row)
        s.flush()
        return repo._doc_to_dict(row), True


def _job(s, tenant_id, job_id):
    row = s.get(TenantDoc, job_id)
    if not row or row.tenant_id != tenant_id or row.kind != KIND:
        raise HTTPException(404, "Video not found")
    return row


def claim_poll(tenant_id: str, job_id: int) -> tuple[dict, bool]:
    """Lease one status check/download. A crashed worker's lease expires."""
    with _locked() as s:
        row = _job(s, tenant_id, job_id)
        now = _now()
        if row.doc["status"] not in RUNNING or row.doc.get("lease", "") > now.isoformat():
            return repo._doc_to_dict(row), False
        # A concurrent poll during the original provider POST has no ID yet.
        if not row.doc.get("prediction_id") and now - datetime.fromisoformat(row.created_at) < timedelta(minutes=3):
            return repo._doc_to_dict(row), False
        row.doc = {**row.doc, "lease": (now + timedelta(minutes=6)).isoformat()}
        return repo._doc_to_dict(row), True


def save(tenant_id: str, job: dict) -> dict:
    """Only the current worker can finish a running job. Terminal states stick."""
    with _locked() as s:
        row = _job(s, tenant_id, job["id"])
        if row.doc["status"] in RUNNING and row.doc.get("lease") == job.get("lease"):
            row.doc = {k: v for k, v in job.items() if k not in ("id", "created_at", "lease")}
        return repo._doc_to_dict(row)


def remove(tenant_id: str, job_id: int) -> dict:
    with _locked() as s:
        row = _job(s, tenant_id, job_id)
        if row.doc["status"] in RUNNING:
            raise HTTPException(409, "Wait for the video to finish before deleting it.")
        # A legacy clip may be deleted before anyone has opened the new studio.
        if "extra" not in row.doc:
            _budget(s, _now(), video_pricing.policy())
        job = repo._doc_to_dict(row)
        row.kind = _DELETED
        row.doc = {k: job.get(k) for k in ("status", "duration", "extra", "request_id")}
        return job
