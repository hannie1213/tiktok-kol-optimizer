"""Encrypted operator settings. Keep credentials out of page data, logs and audit."""
import base64
import json
import os
import re
from datetime import datetime, timezone

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, Depends, HTTPException, Request
import httpx

from backend import ratelimit, repo, settings

FIELDS = {
    'email': {'api_key', 'operator_email', 'from_email', 'base_url'},
    'copilot': {'api_key'}, 'ai_video': {'api_key'},
    'telegram': {'bot_token', 'chat_id'}, 'payment': {'payee'},
}
PRIVATE = {'api_key', 'bot_token', 'chat_id'}


def _vault():
    secret = os.environ.get('SERVICE_CONFIG_SECRET') or settings.JWT_SECRET
    if len(secret) < 32 or secret == settings._DEV_JWT_SECRET:
        return None
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
               info=b'lumio:operator-settings:v1').derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def _read(name):
    doc = repo.system_get('svc.' + name)
    if not doc:
        return {}, None
    cipher = _vault()
    if cipher:
        try:
            data = json.loads(cipher.decrypt(doc['sealed'].encode()))
            if data['service'] == name:
                return data['values'], doc
        except (KeyError, ValueError, InvalidToken):
            pass
    return {}, doc


def get_config(name):
    return _read(name)[0]


def _admin(request: Request):
    from backend.admin import _require_admin
    _require_admin(request, request.headers.get('x-admin-key'))


router = APIRouter(prefix='/admin/services', dependencies=[Depends(_admin)])


def _check(name):
    if name not in FIELDS:
        raise HTTPException(404, '未知服务')


def _validate(name, raw):
    if not isinstance(raw, dict) or set(raw) != FIELDS[name]:
        raise HTTPException(422, '请填写完整的服务配置')
    if not all(isinstance(v, str) and v.strip() and v.isprintable() and len(v) <= 512
               for v in raw.values()):
        raise HTTPException(422, '字段为空、过长或含控制字符')
    fields = {k: v.strip() for k, v in raw.items()}
    if 'api_key' in fields and not re.fullmatch(r'[!-~]{8,512}', fields['api_key']):
        raise HTTPException(422, '请检查 API 密钥格式')
    if name == 'email':
        from backend.auth import _EMAIL_RE
        for k in ('from_email', 'operator_email'):
            if not _EMAIL_RE.fullmatch(fields[k]) or len(fields[k]) > 254:
                raise HTTPException(422, '请填写有效的邮箱地址')
        # Never create account recovery links from an incoming Host header.
        origin = fields['base_url'].rstrip('/').lower()
        allowed = {os.environ.get(k, '').strip().rstrip('/').lower()
                   for k in ('APP_BASE_URL', 'RENDER_EXTERNAL_URL')}
        if origin not in allowed or not re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]{1,5})?', origin):
            raise HTTPException(422, '请使用 Render 服务的 HTTPS 根网址，或先设置 APP_BASE_URL 为自定义域名')
        fields['base_url'] = origin
    if name == 'telegram' and (not re.fullmatch(r'\d+:[\w-]{15,}', fields['bot_token'], re.ASCII)
                               or not re.fullmatch(r'-?\d+|@[a-zA-Z0-9_]+', fields['chat_id'])):
        raise HTTPException(422, '请检查机器人令牌和聊天 ID')
    if name == 'payment' and (len(fields['payee']) > 100 or re.search(r'[<>]', fields['payee'])):
        raise HTTPException(422, '请填写真实收款人名称，最多 100 个字符')
    return fields


@router.get('')
def services():
    from backend import agent, aivideo, mailer, notify
    enabled = dict(email=mailer.enabled(), copilot=agent.enabled(), ai_video=aivideo.enabled(),
                   telegram=notify.enabled(), payment=bool(settings.PAY_PAYEE_NAME))
    items = {}
    for name in FIELDS:
        values, doc = _read(name)
        source = ('dashboard' if values else 'locked') if doc else ('environment' if enabled[name] else 'none')
        items[name] = dict(source=source, configured=bool(values or enabled[name]),
                           verified_at=doc.get('verified_at') if values else None,
                           fields={k: v for k, v in values.items() if k not in PRIVATE})
    return {'writable': bool(_vault()), 'services': items}


@router.put('/{name}')
async def configure(name: str, request: Request):
    from backend.admin import _audit
    _check(name)
    cipher = _vault()
    if not cipher:
        raise HTTPException(409, '需要稳定的服务端加密密钥')
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        raise HTTPException(422, '配置格式错误') from None
    values = _validate(name, body)
    sealed = cipher.encrypt(json.dumps({'service': name, 'values': values}).encode()).decode()
    repo.system_set('svc.' + name, {'sealed': sealed}, datetime.now(timezone.utc).isoformat())
    _audit(request, 'service.save', name)
    return {'message': '配置已保存，服务连接尚未验证' if name != 'payment' else '收款人名称已保存'}


@router.delete('/{name}')
def remove(name: str, request: Request):
    from backend.admin import _audit
    _check(name)
    repo.system_set('svc.' + name, None)
    _audit(request, 'service.remove', name)
    return {'message': '已移除后台配置，恢复使用环境变量'}


def _test(name, cfg):
    if name == 'email':
        from backend.mailer import resend
        resend(cfg, cfg['operator_email'], 'Lumio 邮件测试', '这是一封来自 Lumio 运营后台的测试邮件。')
        return 'Resend 已接受测试邮件，请检查通知邮箱'
    if name == 'telegram':
        from backend.notify import send_bot
        send_bot(cfg, 'Lumio 通知测试成功')
        return 'Telegram 已接受测试消息'
    url = {'copilot': 'https://api.deepseek.com/models',
           'ai_video': 'https://api.replicate.com/v1/account'}[name]
    httpx.get(url, headers={'Authorization': 'Bearer ' + cfg['api_key']}, timeout=12).raise_for_status()
    return '账号验证成功，未调用付费生成接口'


@router.post('/{name}/test')
def test_service(name: str, request: Request):
    from backend.admin import _audit
    from backend.db import TenantDoc, SessionLocal
    _check(name)
    cfg, doc = _read(name)
    if not cfg or name == 'payment':
        raise HTTPException(409, '请先保存可测试的服务配置')
    ratelimit.enforce('service-test', name, limit=5, window=300)
    try:
        message = _test(name, cfg)
    except Exception:
        message = None
    with repo._write_lock, SessionLocal.begin() as session:
        item = session.get(TenantDoc, doc['id'], with_for_update=True)
        if not item or item.doc.get('sealed') != doc['sealed']:
            raise HTTPException(409, '服务配置已变更，请重新测试')
        item.doc = {**item.doc, 'verified_at': datetime.now(timezone.utc).isoformat() if message else None}
    if not message:
        _audit(request, 'service.test_failed', name)
        raise HTTPException(502, '测试失败，请核对凭据、服务权限、域名和网络后重试')
    _audit(request, 'service.test', name)
    return {'message': message}
