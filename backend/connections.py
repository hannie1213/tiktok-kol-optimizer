"""Authenticated report import and source-specific write-only JSON ingestion."""
import csv
import hashlib
import io
import json
import secrets
import zipfile
from datetime import datetime, timezone
from typing import Literal

import openpyxl
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from backend import activity, auth, creator_sync, ratelimit, repo, settings, shop_sync
from backend.db import DataSource, SessionLocal, Tenant

router = APIRouter(prefix='/api/connections')
Source = Literal['tiktok_creator', 'tiktok_shop', 'third_party']
NAMES = dict(tiktok_creator='Creator Marketplace', tiktok_shop='Shop results', third_party='Analytics')


class Connection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    integration_type: Source


def _owner(user):
    return bool(user and user['role'] == 'owner' and not user['disabled']
                and not user['email'].endswith(auth.DEMO_SUFFIX))


def _store(tenant, source, **values):
    with repo._write_lock, SessionLocal.begin() as s:
        if not s.get(Tenant, tenant, with_for_update=True):
            raise HTTPException(404, 'Workspace not found')
        row = s.get(DataSource, (tenant, source))
        if not row:
            row = DataSource(tenant_id=tenant, source=source)
            s.add(row)
        for key, val in values.items():
            setattr(row, key, val)


@router.get('')
def list_connections(tenant: str = Depends(auth.require_tenant)):
    owner = repo.user_find_by_tenant(tenant)
    can_manage = _owner(auth.current_user())
    with SessionLocal() as s:
        result = [dict(id='manual', name='Manual Import', status='active')]
        for source, name in NAMES.items():
            row = s.get(DataSource, (tenant, source))
            active = row and row.digest and _owner(owner) and row.password_version == auth._pw_fingerprint(owner['password_hash'])
            result.append(dict(id=source, name=name, status='connected' if active else 'available',
                               last_sync_at=row.last_sync_at if row else None, can_manage=can_manage))
    return {'connections': result}


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


@router.post('/connect')
def connect(body: Connection, tenant: str = Depends(auth.require_owner)):
    user = auth.current_user()
    if not _owner(user):
        raise HTTPException(403, 'Only a registered workspace owner can issue an integration key.')
    token = 'lum_' + secrets.token_urlsafe(32)
    _store(tenant, body.integration_type, digest=_digest(token),
           password_version=auth._pw_fingerprint(user['password_hash']))
    activity.record(tenant, 'integration.connect', body.integration_type)
    return {'token': token, 'status': 'connected'}


@router.delete('/{source}')
def disconnect(source: Source, tenant: str = Depends(auth.require_owner)):
    if not _owner(auth.current_user()):
        raise HTTPException(403, 'Workspace owner required')
    _store(tenant, source, digest=None, password_version=None)
    activity.record(tenant, 'integration.disconnect', source)
    return {'status': 'available'}


@router.get('/{source}/template')
def template(source: Source, campaign_id: int | None = None, tenant: str = Depends(auth.require_tenant)):
    stream = io.StringIO()
    if source == 'tiktok_shop':
        writer = csv.writer(stream)
        writer.writerow(shop_sync.HEADERS)
        if campaign_id is not None:
            campaign = repo.campaigns_get(tenant, campaign_id)
            if not campaign:
                raise HTTPException(404, 'Campaign not found')
            for k in campaign['selected_kols']:
                name = " ".join(k.get("name", "").split())
                if name.startswith(("=", "+", "-", "@")):
                    name = "'" + name
                writer.writerow([campaign_id, int(k['id']), '', '', '', 'USD', name])
    else:
        data = creator_sync.CREATOR_TEMPLATE if source == 'tiktok_creator' else creator_sync.ANALYTICS_TEMPLATE
        writer = csv.DictWriter(stream, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    return Response(stream.getvalue().encode('utf-8-sig'), media_type='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{source}.csv"'})


def _table(lines):
    headers, result = None, []
    for n, values in enumerate(lines):
        if n > 510 or len(values) > 64:
            raise HTTPException(422, '最多 500 行、64 列 / Maximum 500 rows, 64 columns')
        if not any(v is not None and str(v).strip() for v in values):
            continue
        if not headers:
            headers = [str(v or '').strip() for v in values]
            if not all(headers) or len(set(headers)) != len(headers):
                raise HTTPException(422, '列名为空或重复 / Missing or duplicate headers')
        elif len(values) != len(headers):
            raise HTTPException(422, f'第 {n+1} 行列数不符 / Unexpected column count on line {n+1}')
        else:
            result.append(dict(zip(headers, values)))
    return result


def _parse(file):
    data = file.file.read(settings.MAX_UPLOAD_BYTES + 1)
    if len(data) > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(413, 'File too large')
    ext = (file.filename or '').lower().split('.')[-1]
    try:
        if ext == 'json':
            obj = json.loads(data)
            return obj.get('rows') if isinstance(obj, dict) else obj
        if ext == 'csv':
            try:
                text = data.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = data.decode('gb18030')
            return _table(csv.reader(io.StringIO(text), strict=True))
        if ext == 'xlsx':
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if sum(i.file_size for i in z.infolist()) > 25_000_000:
                    raise HTTPException(413, 'Workbook too large')
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
            try:
                sheet = wb.worksheets[0]
                if (sheet.max_column or 0) > 64 or (sheet.max_row or 0) > 511:
                    raise HTTPException(422, '最多 500 行、64 列 / Maximum 500 rows, 64 columns')
                return _table(sheet.iter_rows(values_only=True))
            finally:
                wb.close()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, '无法解析报表，请检查表头与格式 / Invalid report format') from None
    raise HTTPException(422, 'Select CSV, XLSX or JSON')


def _sync(tenant, source, rows, preview, campaign_id=None):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500 or any(
            not isinstance(r, dict) or not 1 <= len(r) <= 64 for r in rows):
        raise HTTPException(422, '请提供 1–500 条数据，最多 64 列 / Expected 1–500 records with up to 64 columns')
    ratelimit.enforce('source-sync', tenant, limit=40, window=60)
    if source == 'tiktok_shop':
        result = shop_sync.sync(tenant, rows, preview, campaign_id)
    else:
        result = creator_sync.sync(tenant, source, rows, preview=preview)
    if not preview:
        _store(tenant, source, last_sync_at=datetime.now(timezone.utc).isoformat())
        if result['created'] or result['updated']:
            activity.record(tenant, 'integration.sync', source,
                            f"created={result['created']} updated={result['updated']}")
    return result


@router.post('/{source}/import')
def import_report(source: Source, file: UploadFile = File(...), preview: bool = Form(True),
                  campaign_id: int | None = Form(None), tenant: str = Depends(auth.require_tenant)):
    return _sync(tenant, source, _parse(file), preview, campaign_id)


@router.post('/{source}/push')
def push(source: Source, request: Request, payload: dict, x_lumio_key: str = Header('')):
    with SessionLocal() as s:
        row = s.scalar(select(DataSource).where(DataSource.source == source,
                                               DataSource.digest == _digest(x_lumio_key)))
    owner = repo.user_find_by_tenant(row.tenant_id) if row else None
    if not _owner(owner) or row.password_version != auth._pw_fingerprint(owner['password_hash']):
        ratelimit.enforce('push-auth', ratelimit.client_ip(request), limit=20, window=300)
        raise HTTPException(401, 'Invalid integration key')
    # No names, per-creator figures or campaign details are returned to writers.
    try:
        result = _sync(row.tenant_id, source, payload.get('rows'), False)
    except HTTPException as exc:
        if exc.status_code in (402, 404, 409):
            raise HTTPException(exc.status_code, 'Cannot apply records. Check the workspace.') from None
        raise
    return {k: result[k] for k in ('created', 'updated', 'unchanged')}
