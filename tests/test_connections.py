"""Exercise real routes in temporary workspaces, with no network credentials."""
import io
import json
import secrets
import uuid

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend import repo, settings, service_config, creator_sync, agent, aivideo, notify, payments, mailer
from backend.main import app


@pytest.fixture
def seller():
    c = TestClient(app)
    email = f"source-{uuid.uuid4().hex}@example.com"
    r = c.post('/auth/register', json={'email': email, 'password': 'sample-test-pass'})
    assert r.status_code == 200, r.text
    c.headers['Authorization'] = 'Bearer ' + r.json()['token']
    return c, repo.user_find(email)['tenant_id']


API = '/api/connections/'
CREATORS = API + 'tiktok_creator/'
SHOP = API + 'tiktok_shop/'
OTHER = API + 'third_party/'


def upload(c, endpoint, content, preview=False, name='data.json', **kw):
    return c.post(endpoint+'import', data=dict(preview=str(preview).lower(), **kw),
                  files={'file': (name, content if isinstance(content, bytes) else json.dumps(content))})


def test_reports(seller):
    c, tenant = seller
    data = c.get(CREATORS+'template').content
    before = repo.kols_count(tenant)
    assert upload(c, CREATORS, data, True, 'raw.csv').json()['created'] == 1
    assert repo.kols_count(tenant) == before
    assert upload(c, CREATORS, data, False, 'raw.csv').json()['created'] == 1
    assert upload(c, CREATORS, creator_sync.CREATOR_TEMPLATE).json()['unchanged'] == 1
    assert repo.kols_count(tenant) == before+1
    workbook = openpyxl.Workbook()
    workbook.active.append(['达人账号','粉丝数','互动率'])
    workbook.active.append(['lumio_example_my',77000,'7%'])
    out = io.BytesIO()
    workbook.save(out)
    assert upload(c, OTHER, out.getvalue(), name='report.xlsx').json()['updated'] == 1
    batch = [*creator_sync.ANALYTICS_TEMPLATE, {'handle': 'not_in_library', 'followers': 23}]
    assert upload(c, OTHER, batch).status_code == 422
    row = next(k for k in repo.kols_all(tenant) if k['name']=='Example Creator')
    assert row['followers']==77000 and row['engagement_rate']==.07
    assert upload(c, OTHER, b'bad', name='bad.xlsx').status_code == 422
    assert upload(c, OTHER, batch*251).status_code == 422


def test_shop(seller):
    c, tenant = seller
    kol = dict(id=21, name='Sample', country='MY', category='beauty', followers=100,
               cost=300, predicted_gmv=500)
    payload = dict(name='Launch', countries=['MY'], category='beauty', budget=500,
                   best_algorithm='Greedy', selected_kols=[kol], total_cost=300, predicted_gmv=500)
    cid = c.post('/campaigns', json=payload).json()['id']
    template = c.get(SHOP+f'template?campaign_id={cid}').text
    assert f'{cid},21,,,,USD,Sample' in template
    row = dict(kol_id=21, actual_gmv='512.30', commission=32, orders=4, campaign_id=cid)
    assert upload(c, SHOP, [dict(row, currency='MYR')]).status_code == 422
    assert upload(c, SHOP, [row,row]).status_code == 422
    assert upload(c, SHOP, [row], campaign_id=cid+1).status_code == 422
    assert upload(c, SHOP, [row], True).json()['updated']==1
    assert repo.campaigns_get(tenant,cid)['status']=='active'
    assert upload(c, SHOP, [row]).json()['updated']==1
    assert upload(c, SHOP, [row]).json()['unchanged']==1
    assert upload(c, SHOP, [dict(row, actual_gmv=12)]).status_code==409
    doc = repo.campaigns_get(tenant,cid)
    assert doc['shop_results']['orders']==4 and doc['actual_total_gmv']==512.3
    assert c.put(f'/campaigns/{cid}/actual', json={'actual_total_gmv':9}).status_code==409
    assert c.delete(f'/campaigns/{cid}').is_success
    assert c.post('/campaigns', json=payload).json()['id']>cid
    assert upload(c, SHOP, [row]).status_code==404
    assert repo.calibration_get(tenant)['global']['n']==1


def test_scoped_push(seller, monkeypatch):
    c, tenant = seller
    body = {'integration_type':'tiktok_creator'}
    key = c.post(API+'connect',json=body).json()['token']
    assert key not in c.get(API.rstrip('/')).text
    writer = TestClient(app, headers={'X-Lumio-Key':key})
    payload = {'rows':creator_sync.CREATOR_TEMPLATE}
    assert writer.post(OTHER+'push',json=payload).status_code==401
    assert writer.post(CREATORS+'push',json=payload).json()==dict(created=1,updated=0,unchanged=0)
    assert c.post(API+'connect',json=body).json()['token']!=key
    assert writer.post(CREATORS+'push',json=payload).status_code==401
    key = c.post(API+'connect',json=body).json()['token']
    assert c.delete(CREATORS[:-1]).status_code==200
    assert writer.post(CREATORS+'push',json=payload,headers={'X-Lumio-Key':key}).status_code==401
    monkeypatch.setattr('backend.tenancy.DEFAULT_TENANT', None)
    assert writer.get(API.rstrip('/')).status_code==401
    assert writer.post(API+'connect',json=body).status_code==401


@pytest.fixture
def admin(monkeypatch):
    key = secrets.token_hex(32)
    monkeypatch.setattr(settings, 'ADMIN_KEY', key)
    monkeypatch.setenv('SERVICE_CONFIG_SECRET', secrets.token_hex(32))
    monkeypatch.setenv('RENDER_EXTERNAL_URL', 'https://lumio.example')
    yield TestClient(app, headers={'X-Admin-Key':key})
    for name in service_config.FIELDS:
        repo.system_set('svc.'+name,None)


def test_services(admin, monkeypatch):
    base='/admin/services'
    assert TestClient(app).get(base).status_code==403
    key=secrets.token_hex(20)
    email=dict(api_key=key, from_email='mail@example.com', operator_email='op@example.com',base_url='https://lumio.example')
    assert admin.put(base+'/email',json=dict(email,base_url='https://bad.example')).status_code==422
    configs=dict(email=email,copilot=dict(api_key=key),ai_video=dict(api_key=key),
                 payment=dict(payee='Lumio Store'),telegram=dict(bot_token='123:'+key,chat_id='12345'))
    for name, cfg in configs.items():
        result=admin.put(base+'/'+name,json=cfg)
        assert result.is_success and key not in result.text
        assert key not in str(repo.system_get('svc.'+name))
        assert service_config.get_config(name)==cfg
    assert agent.enabled() and aivideo.enabled() and notify.enabled() and payments.payee()=='Lumio Store'
    assert mailer.base_url()=='https://lumio.example' and mailer.enabled()
    for path in [base,'/admin/status','/admin/audit','/app-config']:
        assert key not in admin.get(path).text
    sent=[]
    monkeypatch.setattr(mailer,'resend',lambda *args:sent.append(args[1]))
    assert admin.post(base+'/email/test').is_success and sent==['op@example.com']
    assert admin.get(base).json()['services']['email']['verified_at']
    assert admin.delete(base+'/email').is_success and not service_config.get_config('email')
    monkeypatch.setenv('SERVICE_CONFIG_SECRET',secrets.token_hex(32))
    assert admin.get(base).json()['services']['copilot']['source']=='locked'


def test_dashboard_delivery(admin, monkeypatch):
    """Exercise the live service adapters against isolated in-memory responses."""
    key = secrets.token_hex(20)
    for name in ('copilot', 'ai_video'):
        assert admin.put('/admin/services/'+name, json={'api_key': key}).is_success
    assert admin.put('/admin/services/telegram', json={'bot_token': '123:'+key, 'chat_id': '777'}).is_success
    calls = []

    def fake_request(req, timeout):
        calls.append(req)
        return io.BytesIO(b'{"ok":true}')

    monkeypatch.setattr(agent.urllib.request, 'urlopen', fake_request)
    monkeypatch.setattr(agent, '_BASE_URL', 'https://other.example')
    monkeypatch.setattr(aivideo, 'MODEL', 'bytedance/seedance-1-lite')
    assert agent._llm([], [])['ok']
    assert aivideo.provider_create({'prompt': 'test'})['ok']
    assert notify.telegram('test')
    assistant, video, bot = calls
    assert assistant.full_url == 'https://api.deepseek.com/chat/completions'
    assert video.full_url.endswith('/models/bytedance/seedance-1-lite/predictions')
    assert json.loads(video.data) == {'input': {'prompt': 'test'}}
    assert json.loads(bot.data)['chat_id'] == '777'
    for req in (assistant, video):
        assert req.unredirected_hdrs['Authorization'] == 'Bearer ' + key

    def reject(*args, **kwargs):
        raise ValueError(key)

    monkeypatch.setattr(service_config.httpx, 'get', reject)
    result = admin.post('/admin/services/copilot/test')
    assert result.status_code == 502 and key not in result.text
    assert not admin.get('/admin/services').json()['services']['copilot']['verified_at']
