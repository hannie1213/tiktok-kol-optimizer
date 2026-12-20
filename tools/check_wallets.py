"""Local dual-wallet browser checks with non-scannable test images and disposable accounts."""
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
            loc('[name=pro]').fill('49.95')
            loc('[name=team]').fill('155')
            expect(loc('#wallet-totals')).to_contain_text('499.50')
            capture(operator,'prices')
        loc('#wallet-file').set_input_files(dict(name='test.png',mimeType='image/png',buffer=PNG))
        expect(loc('#wallet-preview')).to_have_js_property('naturalWidth',1)
        loc('#wallet-save').click()
        expect(loc('#wallet-'+method+' .chip')).to_have_text('已启用')
    page = new_page('/')
    m = page.locator
    m('[data-choose="team"]').click()
    m('#auth-email').fill(f'wallet-{width}@example.test')
    m('#auth-password').fill(secrets.token_urlsafe(20))
    m('#auth-submit').click()
    m('[data-tier="team"] button').click()
    expect(m('[data-pay-method=tng]')).to_contain_text('MYR 99.00')
    expect(m('[data-pay-method=alipay]')).to_contain_text('CNY 155.00')
    capture(page,'choices')
    m('[data-pay-method=tng]').click()
    expect(m('#pay-qr-img')).to_be_visible()
    expect(m('#pay-plan-name')).to_contain_text('TNG')
    m('#wallet-change').click()
    m('.wallet-terms button').last.click()
    expect(m('[data-pay-method=alipay]')).to_contain_text('CNY 1550.00')
    m('[data-pay-method=alipay]').click()
    expect(m('#pay-qr-img')).to_be_visible()
    expect(m('#pay-plan-name')).to_contain_text('支付宝')
    expect(m('.wallet-summary')).to_contain_text('CNY 1550.00')
    expect(m('.wallet-summary')).to_contain_text('Test Merchant')
    assert m('#pay-modal > div').evaluate('el=>el.scrollWidth<=el.clientWidth')
    m('#pay-ref').fill('TEST'+secrets.token_hex(6))
    m('#pay-submit-btn').click()
    expect(m('#pay-qr-img')).to_have_count(0)
    operator.goto('/admin.html#orders')
    expect(loc('#orders-body')).to_contain_text('支付宝')
    expect(loc('#orders-body')).to_contain_text('CNY 1550.00')
    assert not errors, errors
    ctx.close()


if __name__=='__main__':
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH'))
        for width in [1440,390]:
            with isolated_admin() as (origin,key):
                run(browser,origin,key,width)
                print('Wallets passed at',width)
        browser.close()
