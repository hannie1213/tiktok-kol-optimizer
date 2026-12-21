"""
QR-payment orders: create → pay → submit reference → operator confirms,
plus plan expiry. The receiving QR is uploaded through the admin console.
"""
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
from backend.main import app
from backend import billing, mailer, payments, repo, settings

client = TestClient(app)
ADMIN = {"X-Admin-Key": "operator-key-for-tests"}


@pytest.fixture(autouse=True)
def _config(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_KEY", "operator-key-for-tests")
    monkeypatch.setattr(settings, "BILLING_SELF_SERVE", False)
    monkeypatch.setattr(settings, "PAY_CURRENCY", "MYR")
    if not payments.enabled():
        payments.store_qr(PNG)


# A minimal valid PNG (1×1) standing in for the receiving QR code.
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def _register():
    email = f"payer_{uuid.uuid4().hex[:10]}@example.com"
    r = client.post("/auth/register", json={"email": email, "password": "secret123"})
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    tenant_id = client.get("/auth/me", headers=headers).json()["tenant_id"]
    return email, headers, tenant_id


def _ref():
    return "TNG" + uuid.uuid4().hex[:12].upper()


def _order(headers, plan="pro", months=1):
    r = client.post("/billing/orders", json={"plan": plan, "months": months}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_pay_config_lists_prices_in_local_currency():
    _, headers, _ = _register()
    c = client.get("/billing/pay-config", headers=headers).json()
    assert c["enabled"] is True and c["currency"] == "MYR"
    assert c["qr_image"] == "/billing/pay-qr"
    assert c["prices"]["pro"]["1"] == 29.0                          # RM29 / month
    assert c["prices"]["team"]["1"] == 99.0                         # RM99 / month
    assert c["prices"]["team"]["12"] == 99.0 * 10                    # a year is billed as 10 months
    assert c["prices"]["pro"]["3"] == 29.0 * 3
    img = client.get("/billing/pay-qr", headers=headers)             # signed-in accounts only
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert "no-store" in img.headers["cache-control"]
    assert client.get("/pay/duitnow-qr.png").status_code == 404       # nothing public


def test_full_payment_flow_activates_plan_with_expiry():
    email, headers, _ = _register()
    order = _order(headers, "pro", 1)
    base = payments.list_price("pro", 1)
    assert order["status"] == "pending" and order["currency"] == "MYR"
    assert base - 0.50 < order["amount"] < base           # never more than list price

    # Reopening the dialog returns the same order, same amount.
    assert _order(headers, "pro", 1)["order_no"] == order["order_no"]

    # Nothing is activated by creating or submitting.
    ref = _ref()
    r = client.post(f"/billing/orders/{order['order_no']}/submit", json={"reference": ref}, headers=headers)
    assert r.status_code == 200 and r.json()["status"] == "submitted"
    assert client.get("/billing/info", headers=headers).json()["plan"] == "free"

    # Operator sees it in the to-do list and confirms.
    todo = client.get("/admin/orders", headers=ADMIN).json()["orders"]
    mine = next(o for o in todo if o["order_no"] == order["order_no"])
    assert mine["email"] == email and mine["reference"] == ref
    r = client.post(f"/admin/orders/{order['order_no']}/confirm", headers=ADMIN)
    assert r.status_code == 200, r.text

    info = client.get("/billing/info", headers=headers).json()
    assert info["plan"] == "pro"
    expires = datetime.fromisoformat(info["expires_at"])
    assert timedelta(days=29) < expires - datetime.now(timezone.utc) < timedelta(days=31)

    # Confirming twice must not extend the term again.
    assert client.post(f"/admin/orders/{order['order_no']}/confirm", headers=ADMIN).status_code == 409
    assert client.get("/billing/info", headers=headers).json()["expires_at"] == info["expires_at"]
    assert client.get("/billing/orders", headers=headers).json()["orders"][0]["status"] == "paid"


def test_renewal_extends_from_current_end():
    _, headers, _ = _register()
    for _ in range(2):
        o = _order(headers, "pro", 3)
        client.post(f"/billing/orders/{o['order_no']}/submit", json={"reference": _ref()}, headers=headers)
        assert client.post(f"/admin/orders/{o['order_no']}/confirm", headers=ADMIN).status_code == 200
    expires = datetime.fromisoformat(client.get("/billing/info", headers=headers).json()["expires_at"])
    assert timedelta(days=179) < expires - datetime.now(timezone.utc) < timedelta(days=181)


def test_plan_lapses_to_free_after_expiry():
    _, headers, tenant_id = _register()
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    repo.plan_set(tenant_id, "pro", past, expires_at=past)
    info = client.get("/billing/info", headers=headers).json()
    assert info["plan"] == "free" and info["expires_at"] is None
    assert info["limits"]["monthly_optimizations"] == billing.PLANS["free"]["monthly_optimizations"]


def test_operator_grant_has_no_expiry():
    email, headers, _ = _register()
    assert client.post("/admin/plan", json={"email": email, "plan": "team"}, headers=ADMIN).status_code == 200
    info = client.get("/billing/info", headers=headers).json()
    assert info["plan"] == "team" and info["expires_at"] is None


def test_open_orders_never_share_an_amount():
    amounts = set()
    for _ in range(6):
        _, headers, _ = _register()
        amounts.add(_order(headers, "pro", 1)["amount"])
    assert len(amounts) == 6


def test_reject_then_resubmit():
    _, headers, _ = _register()
    o = _order(headers)
    client.post(f"/billing/orders/{o['order_no']}/submit", json={"reference": _ref()}, headers=headers)
    r = client.post(f"/admin/orders/{o['order_no']}/reject", json={"note": "amount not found"}, headers=ADMIN)
    assert r.status_code == 200
    mine = client.get("/billing/orders", headers=headers).json()["orders"][0]
    assert mine["status"] == "rejected" and mine["note"] == "amount not found"
    assert client.get("/billing/info", headers=headers).json()["plan"] == "free"

    again = client.post(f"/billing/orders/{o['order_no']}/submit", json={"reference": _ref()}, headers=headers)
    assert again.status_code == 200 and again.json()["status"] == "submitted"


def test_reference_cannot_be_reused_across_orders():
    ref = _ref()
    _, a, _ = _register()
    oa = _order(a)
    assert client.post(f"/billing/orders/{oa['order_no']}/submit", json={"reference": ref}, headers=a).status_code == 200
    _, b, _ = _register()
    ob = _order(b)
    dup = client.post(f"/billing/orders/{ob['order_no']}/submit", json={"reference": ref.lower()}, headers=b)
    assert dup.status_code == 409


def test_orders_are_private_to_their_tenant():
    _, a, _ = _register()
    o = _order(a)
    _, b, _ = _register()
    assert client.post(f"/billing/orders/{o['order_no']}/submit", json={"reference": _ref()}, headers=b).status_code == 404
    assert client.post(f"/billing/orders/{o['order_no']}/cancel", headers=b).status_code == 404
    assert client.get("/billing/orders", headers=b).json()["orders"] == []


def test_validation_and_guards():
    _, headers, _ = _register()
    assert client.post("/billing/orders", json={"plan": "free"}, headers=headers).status_code == 422
    assert client.post("/billing/orders", json={"plan": "pro", "months": 7}, headers=headers).status_code == 422
    o = _order(headers)
    bad = client.post(f"/billing/orders/{o['order_no']}/submit", json={"reference": "<x>"}, headers=headers)
    assert bad.status_code == 422
    # Operator endpoints need the key; an unsubmitted order can't be confirmed.
    assert client.get("/admin/orders").status_code == 403
    assert client.post(f"/admin/orders/{o['order_no']}/confirm").status_code == 403
    assert client.post(f"/admin/orders/{o['order_no']}/confirm", headers=ADMIN).status_code == 409
    # Cancel, then it can no longer be submitted.
    assert client.post(f"/billing/orders/{o['order_no']}/cancel", headers=headers).status_code == 200
    late = client.post(f"/billing/orders/{o['order_no']}/submit", json={"reference": _ref()}, headers=headers)
    assert late.status_code == 409


def test_demo_sessions_cannot_buy():
    token = client.post("/auth/demo").json()["token"]
    r = client.post("/billing/orders", json={"plan": "pro"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403


def test_unpaid_orders_expire_after_a_day():
    _, headers, _ = _register()
    o = _order(headers)
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    repo.order_update(o["order_no"], created_at=old)
    assert client.get("/billing/orders", headers=headers).json()["orders"][0]["status"] == "expired"
    assert _order(headers)["order_no"] != o["order_no"]       # a fresh one is issued


def test_emails_operator_on_submit_and_merchant_on_confirm(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "SMTP_HOST", "smtp.test")
    monkeypatch.setattr(mailer, "SMTP_FROM", "tiko <no-reply@tiko.test>")
    monkeypatch.setattr(mailer, "APP_BASE_URL", "https://app.tiko.test")
    monkeypatch.setattr(mailer, "_deliver", sent.append)
    monkeypatch.setattr(settings, "OPERATOR_EMAIL", "ops@tiko.test")

    email, headers, _ = _register()
    sent.clear()
    o = _order(headers)
    client.post(f"/billing/orders/{o['order_no']}/submit", json={"reference": _ref()}, headers=headers)
    assert sent[-1]["To"] == "ops@tiko.test" and o["order_no"] in sent[-1]["Subject"]

    client.post(f"/admin/orders/{o['order_no']}/confirm", headers=ADMIN)
    assert sent[-1]["To"] == email and "Pro" in sent[-1]["Subject"]


def test_disabled_until_a_qr_is_uploaded():
    assert client.delete("/admin/pay-qr", headers=ADMIN).status_code == 200
    _, headers, _ = _register()
    assert client.get("/billing/pay-config", headers=headers).json()["enabled"] is False
    assert client.post("/billing/orders", json={"plan": "pro"}, headers=headers).status_code == 503
    assert client.get("/billing/pay-qr", headers=headers).status_code == 404
    assert client.get("/admin/pay-qr", headers=ADMIN).json() == {"uploaded": False}

    up = client.post("/admin/pay-qr", headers=ADMIN, files={"file": ("qr.png", PNG, "image/png")})
    assert up.status_code == 200 and up.json()["mime"] == "image/png"
    assert client.get("/billing/pay-config", headers=headers).json()["enabled"] is True
    info = client.get("/admin/pay-qr", headers=ADMIN).json()
    assert info["uploaded"] and info["data_url"].startswith("data:image/png;base64,")


def test_qr_upload_rejects_non_images_and_needs_the_admin_key():
    bad = client.post("/admin/pay-qr", headers=ADMIN, files={"file": ("x.png", b"<svg onload=alert(1)>", "image/png")})
    assert bad.status_code == 422
    big = client.post("/admin/pay-qr", headers=ADMIN,
                      files={"file": ("x.png", PNG[:8] + b"0" * (2 * 1024 * 1024 + 10), "image/png")})
    assert big.status_code == 413
    assert client.post("/admin/pay-qr", files={"file": ("qr.png", PNG, "image/png")}).status_code == 403
    assert client.delete("/admin/pay-qr").status_code == 403


@pytest.fixture
def rate(monkeypatch):
    quote = dict(rate="1.65500000", date="2026-04-02", source="ECB", stale=False)
    monkeypatch.setattr(payments.fx, "current_rate", lambda: quote.copy() if quote else None)
    return quote


def test_dual_wallet_checkout_and_retired_codes(rate):
    """The old unlabelled image never becomes a TNG or an Alipay code."""
    _, headers, _ = _register()
    ali = '/admin/pay-qr?method=alipay'
    details = dict(recipient='Test Merchant')
    file = {'file': ('alipay.png', PNG, 'image/png')}
    try:
        repo.system_set('pay_qr', {'data': 'b2xk'})
        assert client.delete('/admin/pay-qr?method=tng', headers=ADMIN).is_success
        assert not payments.enabled()
        assert client.get('/billing/pay-qr', headers=headers).status_code == 404
        assert client.post(ali, files=file, headers=ADMIN).status_code == 422
        assert client.get(ali, headers=ADMIN).json()['fx'] == rate
        assert client.post(ali, data=details, files=file).status_code == 403
        assert client.post(ali, data=details, files=file, headers=ADMIN).is_success
        config = client.get('/billing/pay-config', headers=headers).json()
        assert config['enabled'] and set(config['methods']) == {'alipay'}
        assert config['qr_image'] is None
        cfg = config['methods']['alipay']
        assert cfg['currency'] == 'CNY' and cfg['payee'] == 'Test Merchant'
        assert cfg['prices']['pro'] == {'1':48.00, '3':143.99, '12':479.95}
        assert client.get(cfg['qr_image'], headers=headers).content == PNG
        assert client.post('/billing/orders', json={'plan':'pro'}, headers=headers).status_code == 503
        payments.store_qr(PNG)
        both = client.get('/billing/pay-config', headers=headers).json()['methods']
        assert both['tng']['currency'] == 'MYR' and both['tng']['qr_image'] != cfg['qr_image']
        body = dict(plan='pro', months=3, payment_method='alipay', qr_version=cfg['version'])
        assert client.post('/billing/orders', json=body, headers=headers).status_code == 409
        body['fx_quote'] = cfg['fx_quote']
        rate['rate'] = '1.70000000'
        assert client.post('/billing/orders', json=body, headers=headers).status_code == 409
        rate['rate'] = '1.65500000'
        o = client.post('/billing/orders', json=dict(body, amount=1, currency='MYR'), headers=headers).json()
        assert o['payment_method']=='alipay' and o['currency']=='CNY' and o['amount']==143.99
        assert o['recipient']=='Test Merchant'
        assert o['fx'] == dict(rate, base_myr=87)
        assert o['video_points'] == 0
        rate.clear()
        paused = client.get('/billing/pay-config', headers=headers).json()['methods']
        assert paused['alipay']['prices'] == {} and paused['alipay']['fx'] is None
        assert paused['tng']['prices']['pro']['1'] == 29
        assert client.post('/billing/orders', json=dict(body,months=1), headers=headers).status_code == 503
        assert client.post('/billing/orders', json=body, headers=headers).json()['order_no']==o['order_no']
        assert client.post('/billing/orders', json=dict(body,payment_method='other'), headers=headers).status_code==422
        rate.update(rate='1.70000000', date='2026-04-03', source='ECB', stale=False)
        assert client.post('/billing/orders', json=body, headers=headers).json()['fx'] == o['fx']
        assert client.post(ali, data=dict(details,recipient='Other Merchant'), headers=ADMIN).is_success
        assert client.get(cfg['qr_image'], headers=headers).status_code == 409
        assert client.post('/billing/orders', json=body, headers=headers).status_code == 409
        assert client.get(ali, headers=ADMIN).json()['prices']['pro']['1']==49.3
        assert client.delete(ali,headers=ADMIN).is_success
        assert client.get(cfg['qr_image'], headers=headers).status_code == 404
        assert client.get(both['tng']['qr_image'], headers=headers).is_success
        # A person who already paid can still submit after the wallet is retired.
        no = o['order_no']
        assert client.post(f'/billing/orders/{no}/submit', json=dict(reference=_ref()),headers=headers).is_success
        paid = client.post(f'/admin/orders/{no}/confirm',headers=ADMIN).json()['order']
        assert paid['fx'] == o['fx']
        assert paid['amount']==143.99 and paid['currency']=='CNY' and paid['payment_method']=='alipay'
        assert _order(headers)['payment_method']=='tng'
    finally:
        repo.system_set('pay_qr',None)
        repo.system_set('pay_qr.alipay',None)
        payments.store_qr(PNG)


def test_legacy_manual_alipay_code_auto_converts_without_reupload(rate):
    _, headers, _ = _register()
    try:
        payments.store_qr(PNG, 'alipay', 'Test')
        qr = repo.system_get('pay_qr.alipay')
        qr['monthly_fen'] = dict(pro=1234, team=12345)
        repo.system_set('pay_qr.alipay', qr)
        cfg = client.get('/billing/pay-config', headers=headers).json()['methods']['alipay']
        assert cfg['version'] == qr['updated_at']
        assert cfg['prices']['team']['1'] == 163.85
        assert cfg['prices']['video_pack'] == {'0': 33.10}
        assert client.get(cfg['qr_image'], headers=headers).content == PNG
    finally:
        repo.system_set('pay_qr.alipay', None)


@pytest.mark.parametrize('method,amount,currency', [('tng', 20, 'MYR'), ('alipay', 33.10, 'CNY')])
def test_video_pack_credit_after_confirmation_only(monkeypatch, rate, method, amount, currency):
    from backend import aivideo, video_credits
    monkeypatch.setattr(aivideo, 'enabled', lambda: True)
    _, headers, tid = _register()
    try:
        if method == 'alipay':
            payments.store_qr(PNG, 'alipay', 'Test')
        cfg = client.get('/billing/pay-config', headers=headers).json()['methods'][method]
        body = dict(plan='video_pack', months=0, payment_method=method, qr_version=cfg['version'],
                    fx_quote=cfg['fx_quote'], amount=1, video_points=500)
        def buy(**override):
            return client.post('/billing/orders', json=dict(body, **override), headers=headers)
        assert buy().status_code == 403
        assert buy(months=1).status_code == 422
        assert client.post('/billing/trial', headers=headers).is_success
        assert buy().status_code == 403
        repo.plan_set(tid, 'pro', expires_at=(datetime.now(timezone.utc)+timedelta(days=30)).isoformat())
        plan = repo.plan_info(tid)
        monkeypatch.setenv('VIDEO_MONTHLY_BUDGET_USD', '0')
        assert buy().status_code == 503
        monkeypatch.setenv('VIDEO_MONTHLY_BUDGET_USD', '20')
        monkeypatch.setattr(aivideo, 'enabled', lambda: False)
        assert buy().status_code == 503
        monkeypatch.setattr(aivideo, 'enabled', lambda: True)
        order = buy().json()
        assert order['video_points'] == 5 and order['amount'] == amount and order['currency'] == currency
        assert order['fx'] == (dict(rate, base_myr=20) if method == 'alipay' else None)
        no = order['order_no']
        checkout = '/billing/pay-config?video_pack=true'
        assert client.get(checkout, headers=headers).json()['pack_available']
        assert buy().json()['order_no'] == no
        monkeypatch.setenv('VIDEO_MONTHLY_BUDGET_USD', '0')
        assert not client.get(checkout, headers=headers).json()['pack_available']
        # Already-paid customers can submit the proof and still receive their credits.
        ref = _ref()
        submit = f'/billing/orders/{no}/submit'
        assert client.post(submit, json=dict(reference=ref), headers=headers).is_success
        assert video_credits.summary(tid)['extra'] == 0
        assert client.post(f'/admin/orders/{no}/reject', json={}, headers=ADMIN).is_success
        assert video_credits.summary(tid)['extra'] == 0
        assert client.post(submit, json=dict(reference=ref), headers=headers).is_success
        confirm = f'/admin/orders/{no}/confirm'
        result = client.post(confirm, headers=ADMIN).json()
        assert result['video_points'] == 5 and result['order']['status'] == 'paid'
        assert client.post(confirm, headers=ADMIN).status_code == 409
        assert repo.plan_info(tid) == plan
        assert video_credits.summary(tid)['extra'] == 5
        assert video_credits.summary(tid)['remaining'] == 8
        monkeypatch.setenv('VIDEO_MONTHLY_BUDGET_USD', '20')
        repo.plan_set(tid, 'free')
        assert buy().status_code == 403
        repo.plan_set(tid, 'team')
        assert video_credits.summary(tid)['remaining'] == 17
    finally:
        repo.system_set('pay_qr.alipay', None)


def test_parallel_pack_checkouts_reuse_same_order(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from backend import aivideo
    monkeypatch.setattr(aivideo, "enabled", lambda: True)
    _, _, tenant = _register()
    repo.plan_set(tenant, "team")
    req = payments.OrderRequest(plan="video_pack", months=0)
    with ThreadPoolExecutor(max_workers=4) as pool:
        orders = list(pool.map(lambda _: payments.create_order(req, tenant), range(4)))
    assert len({o["order_no"] for o in orders}) == 1
    assert len(repo.orders_for_tenant(tenant)) == 1
