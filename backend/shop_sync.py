"""Import one final affiliate statement, in USD, once per campaign."""
import copy
import re
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from backend import calibration, repo
from backend.db import Calibration, Campaign, SessionLocal, Tenant

HEADERS = ['campaign_id', 'kol_id', 'actual_gmv', 'commission', 'orders', 'currency', 'creator_name']
ALIASES = {
    'campaign_id': ('campaign', '投放id', '投放编号', '活动编号', '投放记录id'),
    'kol_id': ('creator_id', '达人编号', '达人id'),
    'actual_gmv': ('gmv', '实际gmv', '成交金额', '实际成交金额'),
    'commission': ('commission_amount', '佣金', '佣金金额'),
    'orders': ('order_count', '订单数', '成交订单数'),
    'currency': ('币种', '货币'),
}
COLUMNS = {alias: key for key, aliases in ALIASES.items() for alias in (key, *aliases)}


def _number(value, integer=False):
    text = str(value).strip()
    if not re.fullmatch(r'[0-9]{1,10}' + ('' if integer else r'(?:\.[0-9]{1,2})?'), text):
        raise ValueError
    return int(text) if integer else Decimal(text)


def _normalize(raw, chosen):
    row = {}
    for label, value in raw.items():
        field = COLUMNS.get(re.sub(r'[\s-]+', '_', label.lower().strip()))
        if field and value is not None and str(value).strip():
            if field in row:
                raise ValueError
            row[field] = value
    cid = _number(row.get('campaign_id', chosen), True)
    if not 0 < cid <= 2147483647 or chosen is not None and cid != chosen:
        raise ValueError
    if str(row.get('currency', 'USD')).strip().upper() != 'USD':
        raise HTTPException(422, '请先将金额换算为美元并标明 USD / Convert amounts to USD first.')
    return dict(campaign_id=cid, id=_number(row['kol_id'], True) if 'kol_id' in row else None,
                actual_gmv=_number(row['actual_gmv']),
                commission=_number(row['commission']) if 'commission' in row else None,
                orders=_number(row['orders'], True) if 'orders' in row else None)


def sync(tenant, raw, preview, campaign_id=None):
    rows = []
    for i, item in enumerate(raw, 1):
        try:
            rows.append(_normalize(item, campaign_id))
        except (ValueError, KeyError):
            raise HTTPException(422, f'第 {i} 行请检查投放编号、实际 GMV、佣金和订单数 / Check statement row {i}') from None
    cid = rows[0]['campaign_id']
    ids = {r['id'] for r in rows}
    if len(ids) != len(rows) or any(r['campaign_id'] != cid for r in rows) or (None in ids and len(rows) > 1):
        raise HTTPException(422, '每批仅限一个投放，每位达人一行 / One campaign, one row per creator')

    def total(field):
        values = [r[field] for r in rows if r[field] is not None]
        if not values:
            return None
        if len(values) != len(rows):
            raise HTTPException(422, '请完整填写佣金或订单数列，或整列留空 / Incomplete optional column')
        return sum(values) if field == 'orders' else float(sum(values))

    gmv = total('actual_gmv')
    extra = dict(orders=total('orders'), commission=total('commission'), currency='USD')
    actuals = [dict(id=r['id'], actual_gmv=float(r['actual_gmv']), orders=r['orders'],
                    commission=float(r['commission']) if r['commission'] is not None else None)
               for r in sorted(rows, key=lambda r: r['id'] or 0)] if None not in ids else None
    with repo._write_lock, SessionLocal.begin() as s:
        if not preview:
            s.get(Tenant, tenant, with_for_update=True)
        query = select(Campaign).where(Campaign.tenant_id == tenant, Campaign.campaign_id == cid)
        campaign = s.scalar(query if preview else query.with_for_update())
        if not campaign:
            raise HTTPException(404, '未找到该投放 / Campaign not found')
        doc = campaign.doc
        predicted = {k['id']: k['predicted_gmv'] for k in doc['selected_kols']}
        if actuals and ids != set(predicted):
            raise HTTPException(422, '请按模板填报所有入选达人，无成交填 0 / Include all selected creators, using zero for no sales.')
        update = dict(actual_total_gmv=gmv, kol_actuals=actuals, shop_results=extra)
        done = campaign.status == 'completed'
        if done and any(doc.get(k) != v for k, v in update.items()):
            raise HTTPException(409, '已复盘的投放不能被覆盖 / Existing results cannot be overwritten.')
        if not done and not preview:
            estimate = doc['predicted_gmv']
            campaign.doc = dict(doc, **update, completed_at=datetime.now(timezone.utc).isoformat(),
                                accuracy_pct=round(gmv / estimate * 100, 1) if estimate > 0 else None,
                                status='completed')
            campaign.status = 'completed'
            ratios = {r['id']: r['actual_gmv'] / predicted[r['id']] for r in actuals or [] if predicted[r['id']] > 0}
            cal = s.get(Calibration, tenant, with_for_update=True)
            data = copy.deepcopy(cal.doc) if cal else calibration._default()
            calibration.apply_outcome(data, doc['category'], doc['countries'], estimate, gmv, ratios)
            if cal:
                cal.doc = data
            else:
                s.add(Calibration(tenant_id=tenant, doc=data))
        return dict(created=0, updated=int(not done), unchanged=int(done),
                    sample=[dict(name=doc['name'], action='unchanged' if done else 'update')],
                    summary=dict(campaign_id=cid, actual_total_gmv=gmv, **extra))
