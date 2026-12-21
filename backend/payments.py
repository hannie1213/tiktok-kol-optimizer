"""
QR-code payments — scan, pay, submit the reference, get activated.

A static receiving QR (TNG or Alipay) cannot tell a server that
money arrived, so activation is confirmed by the operator. This module makes
that one click instead of a chat conversation:

  1. Merchant picks a plan and term or a video credit pack, then a payment method.
     (For TNG subscriptions a few sen are knocked off the price so no two open orders share an
     amount; the operator can then spot the payment in the wallet history
     by amount alone.)
  2. Merchant scans the QR, pays exactly that amount, and submits the
     transaction reference shown in their banking / wallet app.
  3. Operator sees the order in the console (and by email when
     OPERATOR_EMAIL + SMTP are set), checks it against the wallet, and
     confirms → credits are issued, or the plan is activated for the paid term
     and the merchant is emailed. Rejecting returns the order to the merchant with a note.

Paid terms expire: the plan lapses to Free at the end of the term
(repo.plan_get), and paying again while active extends from the current end.

Configuration: PAY_PAYEE_NAME, OPERATOR_EMAIL (backend/settings.py). The
receiving QR code is uploaded by the operator in the admin console and kept in
the database — never in the repository or a public URL. The feature is on
once a QR code has been uploaded; signed-in merchants fetch the image from
GET /billing/pay-qr.

Endpoints
---------
  GET  /billing/pay-config               Is QR payment on; payee, currency, prices
  POST /billing/orders                   Create (or reuse) an order
  GET  /billing/orders                   My recent orders
  POST /billing/orders/{no}/submit       "I've paid" + transaction reference
  POST /billing/orders/{no}/proof        Attach a payment screenshot (image, max 2 MB)
  POST /billing/orders/{no}/cancel       Withdraw an unpaid order
  GET  /billing/pay-qr                   The receiving QR image (signed-in accounts only)
  POST /admin/pay-qr                     Operator: upload / replace the QR image
  DELETE /admin/pay-qr                   Operator: remove it (turns scan-to-pay off)
  GET  /admin/orders                     Operator: orders (default: awaiting confirmation)
  POST /admin/orders/{no}/confirm        Operator: payment received → activate
  POST /admin/orders/{no}/reject         Operator: not received (with a note)
  GET  /admin/orders/{no}/proof          Operator: the merchant's payment screenshot

A 12-month term is priced at 10 months (two months free). Screenshots are
for the operator's eyes only: reading the amount off an image automatically
would need OCR that is unreliable across dozens of bank and e-wallet apps, so
the operator still checks the wallet. When TELEGRAM_BOT_TOKEN and
TELEGRAM_CHAT_ID are set, every submission also pings the operator on
Telegram (backend/notify.py).
"""
import base64
import logging
import random
import re
import secrets
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend import fx, growth, mailer, notify, ratelimit, repo, settings, video_pricing
from backend.admin import _audit, _require_admin
from backend.auth import DEMO_SUFFIX, current_user, require_owner, require_tenant
from backend.billing import PLANS, TERMS, term_end
from backend.service_config import get_config

router = APIRouter()
log = logging.getLogger("kol.pay")

# The expired legacy "pay_qr" may be either wallet. Never relabel or serve it.
Wallet = Literal["tng", "alipay"]
_CURRENCIES = {"tng": "MYR", "alipay": "CNY"}
_QR_MAX_BYTES = 2 * 1024 * 1024
_QR_TYPES = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp"}
_PENDING_TTL = timedelta(hours=24)       # unpaid orders lapse after this
_MAX_OPEN_ORDERS = 3
_ORDER_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O, 1/I
_REFERENCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 \-_/.]{3,63}$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _qr(method: Wallet) -> Optional[dict]:
    doc = repo.system_get("pay_qr." + method)
    return doc if doc and doc.get("data") else None


def payee():
    return get_config('payment').get('payee', settings.PAY_PAYEE_NAME)


def enabled() -> bool:
    return any(_qr(method) for method in _CURRENCIES)


def _sniff(data: bytes) -> Optional[str]:
    for magic, mime in _QR_TYPES.items():
        if data.startswith(magic) and (mime != "image/webp" or data[8:12] == b"WEBP"):
            return mime
    return None


def store_qr(data: bytes, method: Wallet = "tng", recipient: str = "") -> dict:
    """Validate and save the receiving QR image (used by the admin upload)."""
    if not data:
        raise HTTPException(status_code=422, detail="The file is empty.")
    if len(data) > _QR_MAX_BYTES:
        raise HTTPException(status_code=413, detail="The image is larger than 2 MB.")
    mime = _sniff(data)
    if not mime:
        raise HTTPException(status_code=422, detail="Upload a PNG, JPEG or WebP image.")
    now = _now().isoformat()
    repo.system_set("pay_qr." + method, {
        "mime": mime, "data": base64.b64encode(data).decode("ascii"), "size": len(data),
        "updated_at": now, "recipient": recipient,
    }, now)
    return {"mime": mime, "size": len(data), "updated_at": now}


def list_price(plan: str, months: int) -> float:
    """Price of a term in MYR, before the uniqueness discount.
    A year is billed as 10 months."""
    return round(PLANS[plan]["price_myr"] * (10 if months == 12 else months), 2)


def _prices(method: Wallet, rate: Optional[dict] = None) -> dict:
    prices = {pid: {str(m): list_price(pid, m) for m in TERMS}
              for pid, p in PLANS.items() if p["price_myr"] > 0}
    prices["video_pack"] = {"0": video_pricing.policy()["pack_myr"]}
    if method == "tng":
        return prices
    if not rate:
        return {}
    # Convert the entire discounted term, never a rounded monthly CNY price.
    factor = Decimal(rate["rate"])
    return {pid: {m: float((Decimal(str(base)) * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                  for m, base in terms.items()} for pid, terms in prices.items()}


def _quote_id(rate: dict) -> str:
    return f"{rate['date']}:{rate['rate']}"


def _unique_amount(plan: str, months: int) -> float:
    """List price minus 1–49 sen, distinct from every other open order."""
    base = list_price(plan, months)
    taken = repo.order_open_amounts(settings.PAY_CURRENCY)
    choices = [round(base - c / 100, 2) for c in range(1, 50)]
    free = [a for a in choices if a not in taken and a > 0]
    if not free:
        raise HTTPException(status_code=503,
                            detail="Too many payments are in progress — please try again in a few minutes.")
    return random.choice(free)


def _order_no() -> str:
    return "LM" + "".join(secrets.choice(_ORDER_ALPHABET) for _ in range(6))


def _expire_stale():
    repo.orders_expire_pending((_now() - _PENDING_TTL).isoformat())


def _public(o: dict) -> dict:
    """An order as its owner sees it."""
    return {k: o[k] for k in ("order_no", "plan", "months", "amount", "currency", "status",
                              "reference", "note", "created_at", "submitted_at", "decided_at",
                              "payment_method", "recipient", "qr_version", "fx", "video_points")} | {
        "plan_name": "AI video credits" if o["plan"] == "video_pack" else PLANS.get(o["plan"], {}).get("name", o["plan"])}


def _own_order(order_no: str, tenant_id: str) -> dict:
    o = repo.order_get(order_no.strip().upper())
    if not o or o["tenant_id"] != tenant_id:        # same answer for "not yours"
        raise HTTPException(status_code=404, detail="Order not found")
    return o


# ── Merchant side ─────────────────────────────────────────────────
class OrderRequest(BaseModel):
    plan: str = Field(..., max_length=16)
    months: int = 1
    payment_method: Wallet = "tng"
    qr_version: Optional[str] = Field(None, max_length=40)
    fx_quote: Optional[str] = Field(None, max_length=64)


class SubmitRequest(BaseModel):
    reference: str = Field("", max_length=64)     # may be blank when a screenshot is attached


@router.get("/billing/pay-config")
def pay_config(video_pack: bool = False, tenant_id: str = Depends(require_tenant)):
    methods = {}
    for method, currency in _CURRENCIES.items():
        if qr := _qr(method):
            rate = fx.current_rate() if method == "alipay" else None
            methods[method] = {
                "currency": currency, "payee": qr.get("recipient") or (payee() if method == "tng" else None),
                "qr_image": f"/billing/pay-qr?method={method}&version={quote(qr['updated_at'])}",
                "version": qr["updated_at"], "prices": _prices(method, rate),
                "fx": rate, "fx_quote": _quote_id(rate) if rate else None,
            }
    # Recheck before showing an unpaid pack QR, including when resuming an
    # old order. Previously paid customers can still send their reference.
    pack_available = False
    if video_pack:
        from backend import aivideo, video_credits
        user = current_user()
        pack_available = bool(user and user["role"] == "owner" and aivideo.enabled()
                              and video_credits.summary(tenant_id)["can_buy"])
    # Single-code clients may only use the MYR checkout.
    tng = methods.get("tng", {})
    return {
        "enabled": bool(methods), "methods": methods,
        "pack_points": video_pricing.policy()["pack_points"], "pack_available": pack_available,
        "qr_image": "/billing/pay-qr" if tng else None,
        "payee": tng.get("payee"), "currency": "MYR",
        "terms": list(TERMS), "prices": tng.get("prices", {}),
    }


@router.get("/billing/pay-qr")
def pay_qr(method: Wallet = "tng", version: Optional[str] = None, _t: str = Depends(require_tenant)):
    """Never mix a new recipient or price with a previously opened checkout."""
    qr = _qr(method)
    if qr and version and version != qr["updated_at"]:
        raise HTTPException(409, "Payment details changed. Reopen checkout.")
    if not qr:
        raise HTTPException(status_code=404, detail="Scan-to-pay is not set up.")
    return Response(base64.b64decode(qr["data"]), media_type=qr.get("mime") or "image/png",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/billing/orders")
def create_order(req: OrderRequest, tenant_id: str = Depends(require_owner)):
    """Start a payment. Asking again for the same plan and term returns the
    order already open, so reopening the dialog doesn't change the amount."""
    method = req.payment_method
    qr = _qr(method)
    if not qr:
        raise HTTPException(status_code=503, detail="QR payment is not available right now — contact us to upgrade.")
    if req.qr_version is not None and req.qr_version != qr["updated_at"]:
        raise HTTPException(409, "Payment details changed. Reopen checkout.")
    is_pack = req.plan == "video_pack"
    if is_pack:
        if req.months != 0:
            raise HTTPException(422, "Video credit packs have no subscription term.")
    elif req.plan not in PLANS or PLANS[req.plan]["price_myr"] <= 0:
        raise HTTPException(status_code=422, detail=f"Unknown paid plan: {req.plan}")
    elif req.months not in TERMS:
        raise HTTPException(status_code=422, detail=f"months must be one of {list(TERMS)}")
    user = repo.user_find_by_tenant(tenant_id)
    if not user or user["email"].endswith(DEMO_SUFFIX):
        raise HTTPException(status_code=403,
                            detail="Create a free account first — demo sessions can't buy a plan.")

    _expire_stale()
    open_orders = [o for o in repo.orders_for_tenant(tenant_id) if o["status"] in repo.ORDER_OPEN]
    for o in open_orders:
        if o["plan"] == req.plan and o["months"] == req.months:
            if o["status"] == "submitted" or (o["payment_method"] == method and o["qr_version"] == qr["updated_at"]):
                return _public(o)
            raise HTTPException(409, "Review the existing order before changing payment method.")
    if len(open_orders) >= _MAX_OPEN_ORDERS:
        raise HTTPException(status_code=409,
                            detail="You already have payments in progress — finish or cancel one first.")
    # Existing orders above retain their exact amount and can still be submitted
    # for review if the FX feed or video provider is currently unavailable.
    snapshot = None
    if method == "alipay":
        rate = fx.current_rate()
        if not rate:
            raise HTTPException(503, "Alipay exchange rate unavailable. Retry later or use TNG.")
        if req.fx_quote != _quote_id(rate):
            raise HTTPException(409, "Exchange rate updated. Review the new amount before paying.")
        snapshot = {**rate, "base_myr": _prices("tng")[req.plan][str(req.months)]}
        amount = _prices(method, rate)[req.plan][str(req.months)]
    elif is_pack:
        amount = video_pricing.policy()["pack_myr"]
    else:
        amount = _unique_amount(req.plan, req.months)
    create = repo.order_create
    if is_pack:
        from backend import aivideo, video_credits
        if not aivideo.enabled():
            raise HTTPException(503, "Video credit purchases are temporarily paused.")
        create = video_credits.open_pack_order
    ratelimit.enforce("order", tenant_id, limit=10, window=3600)

    order = create(
        order_no=_order_no(), tenant_id=tenant_id, email=user["email"], plan=req.plan,
        months=req.months, payment_method=method, qr_version=qr["updated_at"],
        recipient=qr.get("recipient") or (payee()[:100] if method == "tng" else None),
        amount=amount, fx=snapshot,
        currency=_CURRENCIES[method], status="pending", created_at=_now().isoformat())
    log.info("order created %s plan=%s months=%s", order["order_no"], req.plan, req.months)
    return _public(order)


@router.get("/billing/orders")
def my_orders(tenant_id: str = Depends(require_tenant)):
    _expire_stale()
    proofs = {d.get("order_no") for d in repo.docs_list(tenant_id, _PROOF, limit=50)}
    return {"orders": [_public(o) | {"has_proof": o["order_no"] in proofs} for o in repo.orders_for_tenant(tenant_id)]}


@router.post("/billing/orders/{order_no}/submit")
def submit_order(order_no: str, req: SubmitRequest, background: BackgroundTasks,
                 tenant_id: str = Depends(require_owner)):
    """The merchant has paid: record the transaction reference and queue the
    order for the operator. A rejected order can be corrected and resubmitted."""
    order = _own_order(order_no, tenant_id)
    ratelimit.enforce("order-submit", tenant_id, limit=10, window=3600)
    reference = " ".join(req.reference.split())
    has_proof = _proof(tenant_id, order["order_no"]) is not None
    if not reference and has_proof:
        reference = None
    elif not _REFERENCE_RE.match(reference):
        raise HTTPException(status_code=422,
                            detail="Enter the transaction reference from your payment receipt (4–64 letters or digits).")
    if reference and repo.order_reference_used(reference, order["order_no"]):
        raise HTTPException(status_code=409,
                            detail="This transaction reference was already used for another order.")

    updated = repo.order_update(order["order_no"], expect_status=("pending", "rejected"),
                                status="submitted", reference=reference, note=None,
                                submitted_at=_now().isoformat())
    if updated is None:
        raise HTTPException(status_code=409, detail=f"This order is already {order['status']}.")
    log.info("order submitted %s", updated["order_no"])
    if recipient := mailer.operator_email():
        background.add_task(mailer.send_order_to_operator, recipient, updated,
                            mailer.base_url())
    if notify.enabled():
        background.add_task(notify.order_submitted, updated, mailer.base_url(), has_proof)
    return _public(updated)


# ── Payment screenshots ───────────────────────────────────────────
_PROOF = "pay_proof"


def _proof(tenant_id: str, order_no: str) -> Optional[dict]:
    return next((d for d in repo.docs_list(tenant_id, _PROOF, limit=50) if d.get("order_no") == order_no), None)


@router.post("/billing/orders/{order_no}/proof")
async def upload_proof(order_no: str, file: UploadFile = File(...), tenant_id: str = Depends(require_owner)):
    """Attach a screenshot of the payment receipt. Replaces an earlier one."""
    order = _own_order(order_no, tenant_id)
    if order["status"] not in ("pending", "rejected", "submitted"):
        raise HTTPException(status_code=409, detail=f"This order is already {order['status']}.")
    ratelimit.enforce("order-proof", tenant_id, limit=20, window=3600)
    data = await file.read(_QR_MAX_BYTES + 1)
    if len(data) > _QR_MAX_BYTES:
        raise HTTPException(status_code=413, detail="The screenshot is larger than 2 MB.")
    mime = _sniff(data)
    if not mime:
        raise HTTPException(status_code=422, detail="Upload a PNG, JPEG or WebP image.")
    old = _proof(tenant_id, order["order_no"])
    if old:
        repo.doc_delete(tenant_id, _PROOF, old["id"])
    now = _now().isoformat()
    repo.doc_add(tenant_id, _PROOF, {"order_no": order["order_no"], "mime": mime,
                                     "data": base64.b64encode(data).decode("ascii"), "size": len(data)}, now)
    return {"order_no": order["order_no"], "has_proof": True, "size": len(data)}


@router.post("/billing/orders/{order_no}/cancel")
def cancel_order(order_no: str, tenant_id: str = Depends(require_owner)):
    order = _own_order(order_no, tenant_id)
    updated = repo.order_update(order["order_no"], expect_status=("pending", "rejected"),
                                status="cancelled", decided_at=_now().isoformat())
    if updated is None:
        raise HTTPException(status_code=409,
                            detail="This order can't be cancelled — it is already being reviewed or finished.")
    return _public(updated)


# ── Operator side ─────────────────────────────────────────────────
class RejectRequest(BaseModel):
    note: str = Field("", max_length=255)


@router.get("/admin/pay-qr", dependencies=[Depends(_require_admin)])
def admin_qr_info(method: Wallet = "tng"):
    """Whether a QR code is uploaded (and the image itself for the console preview)."""
    qr = _qr(method)
    rate = fx.current_rate() if method == "alipay" else None
    pricing = {"fx": rate, "prices": _prices(method, rate)}
    if not qr:
        return {"uploaded": False, **(pricing if method == "alipay" else {})}
    return {"uploaded": True, "mime": qr.get("mime"), "size": qr.get("size"),
            "recipient": qr.get("recipient", ""), **pricing,
            "updated_at": qr.get("updated_at"),
            "data_url": f"data:{qr.get('mime') or 'image/png'};base64,{qr['data']}"}


@router.post("/admin/pay-qr", dependencies=[Depends(_require_admin)])
async def admin_qr_upload(request: Request, method: Wallet = "tng", file: Optional[UploadFile] = File(None),
                          recipient: str = Form("")):
    recipient = recipient.strip()
    if method == "alipay" and not recipient:
        raise HTTPException(422, "请填写支付宝收款人。")
    if method == "tng":
        recipient = ""  # TNG uses the existing encrypted payee setting.
    if len(recipient) > 100 or (recipient and not recipient.isprintable()) or any(c in recipient for c in "<>"):
        raise HTTPException(422, "请检查收款人名称。")
    if file is not None:
        data = await file.read(_QR_MAX_BYTES + 1)
    else:
        if method == "tng":
            raise HTTPException(422, "请选择 TNG 收款码图片。")
        previous = _qr(method)
        if not previous:
            raise HTTPException(422, "请先上传收款码。")
        data = base64.b64decode(previous["data"])
    info = store_qr(data, method, recipient)
    _audit(request, "pay.qr_upload", method, f"{info['mime']} {info['size']} bytes")
    return {"status": "ok", **info}


@router.delete("/admin/pay-qr", dependencies=[Depends(_require_admin)])
def admin_qr_delete(request: Request, method: Wallet = "tng"):
    repo.system_set("pay_qr." + method, None)
    _audit(request, "pay.qr_delete", method)
    return {"status": "ok"}


@router.get("/admin/orders", dependencies=[Depends(_require_admin)])
def admin_orders(status: str = Query("submitted")):
    """Orders for the console. status=submitted (default) is the to-do list;
    status=all shows recent history."""
    _expire_stale()
    statuses = None if status == "all" else tuple(s for s in status.split(",") if s)
    orders = repo.orders_all(statuses)
    for o in orders:
        o["has_proof"] = _proof(o["tenant_id"], o["order_no"]) is not None
    return {"orders": orders}


@router.get("/admin/orders/{order_no}/proof", dependencies=[Depends(_require_admin)])
def admin_proof(order_no: str):
    order = repo.order_get(order_no.strip().upper())
    proof = _proof(order["tenant_id"], order["order_no"]) if order else None
    if not proof:
        raise HTTPException(status_code=404, detail="No screenshot for this order")
    return Response(base64.b64decode(proof["data"]), media_type=proof.get("mime") or "image/png",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/admin/orders/{order_no}/confirm", dependencies=[Depends(_require_admin)])
def admin_confirm(order_no: str, request: Request, background: BackgroundTasks):
    """Payment received: credit the pack or activate the paid term."""
    order = repo.order_get(order_no.strip().upper())
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    user = repo.user_find_by_tenant(order["tenant_id"])
    if not user:
        repo.order_update(order["order_no"], expect_status=("submitted",),
                          status="rejected", note="account no longer exists")
        raise HTTPException(status_code=404, detail="The account for this order no longer exists")
    # Claim the order first, so a double click (or two operators) can't
    # activate — and extend — the same payment twice.
    claimed = repo.order_update(order["order_no"], expect_status=("submitted",),
                                status="paid", decided_at=_now().isoformat())
    if claimed is None:
        raise HTTPException(status_code=409, detail=f"Order is {order['status']}, not awaiting confirmation.")
    if claimed["plan"] == "video_pack":
        # Paid orders are the credit ledger. No second increment, referral reward
        # or subscription change, even if the member expired during review.
        _audit(request, "video_pack.confirm", user["email"],
               f"{claimed['order_no']} {claimed['currency']} {claimed['amount']:.2f} +{claimed['video_points']} credits")
        return {"status": "ok", "order": claimed, "video_points": claimed["video_points"]}

    expires_at = term_end(order["tenant_id"], order["plan"], order["months"])
    repo.plan_set(order["tenant_id"], order["plan"], _now().isoformat(), expires_at=expires_at)
    repo.audit_add("order.confirm", user["email"],
                   f"{order['order_no']} {order['currency']} {order['amount']:.2f} "
                   f"{order['plan']}x{order['months']}mo ref={order.get('reference') or '-'}",
                   ratelimit.client_ip(request))
    log.info("order paid %s plan=%s until=%s", order["order_no"], order["plan"], expires_at)
    reward = growth.reward_first_payment(order["tenant_id"])
    if reward:
        expires_at = reward["referred_until"] or expires_at
        repo.audit_add("referral.reward", user["email"],
                       f"+{growth.REWARD_DAYS}d both sides, referrer={reward['referrer']}",
                       ratelimit.client_ip(request))
    background.add_task(mailer.send_plan_changed, user["email"], PLANS[order["plan"]]["name"],
                        mailer.base_url(), user.get("lang", "en"),
                        expires_at[:10] if expires_at else "")
    return {"status": "ok", "order": claimed, "plan": order["plan"], "expires_at": expires_at,
            "referral_reward": bool(reward)}


@router.post("/admin/orders/{order_no}/reject", dependencies=[Depends(_require_admin)])
def admin_reject(order_no: str, req: RejectRequest, request: Request, background: BackgroundTasks):
    """Payment not found: hand the order back with a note. The merchant can
    correct the reference and resubmit."""
    order = repo.order_get(order_no.strip().upper())
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    note = req.note.strip() or None
    updated = repo.order_update(order["order_no"], expect_status=("submitted",),
                                status="rejected", note=note, decided_at=_now().isoformat())
    if updated is None:
        raise HTTPException(status_code=409, detail=f"Order is {order['status']}, not awaiting confirmation.")
    repo.audit_add("order.reject", order["email"],
                   f"{order['order_no']} {order['currency']} {order['amount']:.2f} note={note or '-'}",
                   ratelimit.client_ip(request))
    user = repo.user_find_by_tenant(order["tenant_id"])
    if user:
        background.add_task(mailer.send_order_rejected, user["email"], updated,
                            mailer.base_url(), user.get("lang", "en"))
    return {"status": "ok", "order": updated}
