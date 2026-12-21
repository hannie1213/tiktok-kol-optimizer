"""Local wallet, exchange rate and video pack checks. No real payments or video calls."""
import os
import secrets
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from check_admin import isolated_admin

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def run(browser, origin, key, width):
    ctx = browser.new_context(base_url=origin, locale='zh-CN', reduced_motion='reduce',
                              viewport={'width': width, 'height': 905})
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(origin+'/') else r.abort())
    errors = []

    # Never send a generation request, even if an unrelated UI change triggers one.
    def block_generation(route):
        if route.request.method == 'POST':
            errors.append('Unexpected AI video submission')
            route.abort()
        else:
            route.fallback()
    ctx.route('**/studio/videos', block_generation)

    def new_page(url):
        page = ctx.new_page()
        page.set_default_timeout(7000)
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.on('dialog',lambda dlg:dlg.accept())
        page.goto(url)
        return page

    def capture(page, name):
        if path := os.getenv('LUMIO_CAPTURE'):
            page.screenshot(path=Path(path)/f'wallet-{width}-{name}.png')

    operator = new_page('/admin.html#system')
    loc = operator.locator
    loc('#key-input').fill(key)
    loc('#gate button').click()
    expect(loc('#qr-state')).to_contain_text('未上传')
    capture(operator,'settings')
    for method in ['tng','alipay']:
        loc(f'[data-wallet={method}]').click()
        if method=='alipay':
            loc('[name=recipient]').fill('Test Merchant')
            expect(loc('#wallet-rate')).to_contain_text('1 MYR = 1.65000000 CNY')
            expect(loc('#wallet-totals [data-months="1"]')).to_contain_text('¥163.35')
            expect(loc('#wallet-totals [data-months="12"]')).to_contain_text('¥1633.50')
            expect(loc('#wallet-pack')).to_contain_text('5 点/包 · ¥33.00')
            capture(operator,'prices')
        loc('#wallet-file').set_input_files(dict(name='test.png',mimeType='image/png',buffer=PNG))
        expect(loc('#wallet-preview')).to_have_js_property('naturalWidth',1)
        loc('#wallet-save').click()
        expect(loc('#wallet-'+method+' .chip')).to_have_text('已启用')
    page = new_page('/')
    m = page.locator

    def navigate(name):
        if m('#nav-toggle').is_visible():
            m('#nav-toggle').click()
        m(f'.nav-item[data-page="{name}"]').click()

    def visit_video():
        navigate('scripts')
        m('#sc-t-aivid').click()

    def pay_alipay(amount, base):
        expect(m('[data-pay-method=alipay]')).to_contain_text(amount)
        expect(m('#pay-qr')).to_contain_text('1.65')
        m('[data-pay-method=alipay]').click()
        expect(m('#pay-qr-img')).to_be_visible()
        expect(m('#pay-plan-name')).to_contain_text('支付宝')
        expect(m('.wallet-summary')).to_contain_text(amount)
        expect(m('.wallet-summary')).to_contain_text('Test Merchant')
        expect(m('#pay-qr')).to_contain_text('1.65')
        assert m('#pay-modal > div').evaluate('el=>el.scrollWidth<=el.clientWidth')
        m('#pay-ref').fill('TEST'+secrets.token_hex(6))
        m('#pay-submit-btn').click()
        expect(m('#pay-qr-img')).to_have_count(0)
        m('#pay-modal button[onclick="closePayModal()"]').click()
        operator.goto('/admin.html#orders')
        operator.reload()
        expect(loc('#orders-body')).to_contain_text('支付宝')
        expect(loc('#orders-body')).to_contain_text(amount)
        expect(loc('#orders-body .order-fx')).to_contain_text(base)
        expect(loc('#orders-body .order-fx')).to_contain_text('1.65000000')

    def confirm_payment():
        with operator.expect_response('**/admin/orders/*/confirm') as approved:
            loc('#orders-body button.primary').click()
        assert approved.value.ok
        expect(loc('#orders-body .row-actions')).to_have_count(0)
        return approved.value.json()

    def check_receipt(order, amount):
        navigate('billing')
        with page.expect_popup() as opened:
            m(f'#orders-list button[data-no="{order}"]').click()
        receipt = opened.value
        expect(receipt.locator('table')).to_contain_text(amount)
        expect(receipt.locator('table')).to_contain_text('1.65')
        expect(receipt.locator('table')).not_to_contain_text('0 个月')
        receipt.close()

    m('[data-choose="team"]').click()
    m('#auth-email').fill(f'wallet-{width}@example.test')
    m('#auth-password').fill(secrets.token_urlsafe(20))
    m('#auth-submit').click()
    expect(m('[data-tier="team"] button')).to_be_visible()
    visit_video()
    expect(m('#av-upgrade')).to_be_visible()
    expect(m('#av-buy')).to_be_hidden()
    navigate('billing')
    m('[data-tier="team"] button').click()
    expect(m('[data-pay-method=tng]')).to_contain_text('MYR 99.00')
    expect(m('[data-pay-method=alipay]')).to_contain_text('CNY 163.35')
    capture(page,'choices')
    m('[data-pay-method=tng]').click()
    expect(m('#pay-qr-img')).to_be_visible()
    expect(m('#pay-plan-name')).to_contain_text('TNG')
    m('#wallet-change').click()
    m('.wallet-terms button').last.click()
    pay_alipay('CNY 1633.50', 'MYR 990.00')
    team = confirm_payment()
    assert team['plan'] == 'team' and team['expires_at']
    page.reload()
    m('.home-pitch [data-start]').click()
    check_receipt(team['order']['order_no'], 'CNY 1633.50')

    visit_video()
    expect(m('#av-monthly')).to_contain_text('12 / 12')
    expect(m('#av-extra')).to_have_text('0')
    capture(page, 'video')
    m('#av-buy').click()
    expect(m('[data-pay-method=tng]')).to_contain_text('MYR 20.00')
    expect(m('.wallet-terms button')).to_have_count(0)
    capture(page, 'pack')
    pay_alipay('CNY 33.00', 'MYR 20.00')
    expect(loc('#orders-body')).to_contain_text('AI 视频加购 · 5 点')
    expect(loc('#orders-body')).not_to_contain_text('0 个月')
    m('#av-refresh').click()
    expect(m('#av-extra')).to_have_text('0')
    pack = confirm_payment()
    assert pack['video_points'] == 5
    m('#av-refresh').click()
    expect(m('#av-extra')).to_have_text('5')
    expect(m('#av-monthly')).to_contain_text('12 / 12')
    token = page.evaluate("localStorage.getItem('kol_token')")
    plan = page.request.get('/billing/info', headers={'Authorization':'Bearer '+token}).json()
    assert plan['plan'] == 'team' and plan['expires_at'] == team['expires_at']
    check_receipt(pack['order']['order_no'], 'CNY 33.00')
    assert not errors, errors
    ctx.close()


if __name__=='__main__':
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH'))
        for width in [1440,390]:
            with isolated_admin(with_video=True) as (origin,key):
                run(browser,origin,key,width)
                print('Wallets passed at',width)
        browser.close()
