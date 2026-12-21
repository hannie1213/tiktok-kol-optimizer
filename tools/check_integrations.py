"""Local Chromium acceptance test for merchant imports and operator service setup."""
import os
from pathlib import Path
import secrets

from playwright.sync_api import expect, sync_playwright
from check_admin import isolated_admin


def check(browser, origin, key, width):
    ctx = browser.new_context(base_url=origin, locale='zh-CN', reduced_motion='reduce',
                              viewport={'width': width, 'height': 875})
    ctx.route('**/*', lambda route: route.continue_() if route.request.url.startswith(origin+'/') else route.abort())
    page = ctx.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('dialog', lambda popup: popup.accept())
    loc = page.locator

    def capture(name):
        if out := os.getenv('LUMIO_CAPTURE'):
            page.screenshot(path=Path(out)/f'lumio-{width}-{name}.png')

    page.goto('/')
    loc('.home-pitch [data-start]').click()
    loc('#auth-email').fill(f'seller-{width}@example.test')
    loc('#auth-password').fill(secrets.token_urlsafe(20))
    loc('#auth-submit').click()
    loc('#run-btn').wait_for()
    token = page.evaluate("localStorage.getItem('kol_token')")
    auth = {'Authorization':'Bearer '+token}
    example = dict(name='Launch', countries=['MY'], category='beauty', budget=500,
                   best_algorithm='Greedy', selected_kols=[dict(id=1, name='Sample', country='MY',
                   category='beauty', followers=100, cost=50, predicted_gmv=230)], total_cost=50, predicted_gmv=230)
    campaign = page.request.post('/campaigns',headers=auth,data=example).json()['id']
    if width < 860:
        loc('#nav-toggle').click()
    loc('.nav-item[data-page="creators"]').click()
    loc('[data-source=tiktok_creator]').wait_for()
    capture('sources')
    for name in ('tiktok_creator','third_party','tiktok_shop'):
        loc(f'[data-source={name}]').click()
        path = '/api/connections/'+name+'/template'
        if name == 'tiktok_shop':
            path += f'?campaign_id={campaign}'
            expect(loc('#source-campaign')).to_have_value(str(campaign))
        data = page.request.get(path,headers=auth).body()
        if name == 'tiktok_shop':
            data = data.replace(b',,,,USD',b',400,23,6,USD')
        loc('#source-file').set_input_files(dict(name='sample.csv',mimeType='text/csv',buffer=data))
        loc('#source-preview').click()
        loc('#source-commit').wait_for()
        assert loc('#api-connect-modal').evaluate('e=>e.scrollWidth <= e.clientWidth')
        capture(name)
        loc('#source-commit').click()
        expect(loc('#source-result')).to_contain_text('同步完成')
        loc('#source-close').click()
    result = page.request.get(f'/campaigns/{campaign}',headers=auth).json()
    assert result['shop_results']['commission']==23
    loc('[data-source=tiktok_creator]').click()
    loc('#source-api-tab').click()
    loc('#source-connect').click()
    loc('#source-key').wait_for()
    loc('#source-close').click()
    expect(loc('#source-key')).to_have_count(0)
    loc('[data-source=tiktok_creator]').click()
    loc('#source-api-tab').click()
    loc('#source-disconnect').click()
    loc('#source-connect').wait_for()
    expect(loc('#source-disconnect')).to_have_count(0)
    page.goto('/admin.html#system')
    loc('#key-input').fill(key)
    loc('#gate button').click()
    loc('[data-edit=copilot]').wait_for()
    capture('settings')
    loc('[data-edit=copilot]').click()
    capture('config')
    loc('#service-fields input').fill(secrets.token_hex(20))
    loc('#service-save').click()
    loc('[data-test=copilot]').wait_for()
    loc('[data-edit=copilot]').click()
    expect(loc('#service-fields input')).to_have_value('')
    loc('#service-remove').click()
    expect(loc('[data-test=copilot]')).to_have_count(0)
    assert loc('html').evaluate('e=>e.scrollWidth <= e.clientWidth')
    assert not errors, errors
    ctx.close()


if __name__ == '__main__':
    with isolated_admin() as (origin,key), sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH'))
        for width in (1440,390):
            check(browser, origin, key, width)
            print('Integrations passed at',width)
        browser.close()
