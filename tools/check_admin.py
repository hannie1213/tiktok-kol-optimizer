"""Run with CHROMIUM_PATH=/usr/bin/chromium python tools/check_admin.py."""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EMAIL = "layout-check@example.test"


@contextmanager
def isolated_admin(*, with_video=False):
    # Never inherit DATABASE_URL, credentials, SMTP settings or a real creator library.
    python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    interpreter = str(python) if python.exists() else sys.executable
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "HOME", "TMP", "TEMP") if k in os.environ}
    with TemporaryDirectory(prefix="lumio-admin-") as tmp:
        env.update(APP_ENV="production", KOL_DATA_DIR=tmp, SQLITE_DIR=tmp, JOBS_ENABLED="0",
                   JWT_SECRET=secrets.token_urlsafe(40), ADMIN_KEY=secrets.token_urlsafe(40))
        if with_video:
            env["VIDEO_API_TOKEN"] = "test-only-no-generation"
        # The admin console previews Alipay prices even before a QR is uploaded.
        # Seed only this disposable SQLite database so browser checks never need a live feed.
        subprocess.run([interpreter, "-c", """
from datetime import datetime, timezone
from backend import repo
now = datetime.now(timezone.utc)
repo.system_set("fx.myr_cny", {"date": now.date().isoformat(), "rate": "1.65000000",
                "source": "ECB", "fetched_at": now.isoformat()}, now.isoformat())
"""], cwd=ROOT, env=env, check=True)
        proc = subprocess.Popen([
            interpreter, "-m", "uvicorn", "backend.main:app",
            "--host", "127.0.0.1", "--port", "0", "--no-access-log", "--no-use-colors",
        ], cwd=ROOT, env=env, stderr=subprocess.PIPE, text=True)
        try:
            for line in proc.stderr:
                if "Uvicorn running on" in line:
                    yield line.split("Uvicorn running on ")[1].split()[0], env["ADMIN_KEY"]
                    return
                print(line, end="")
            raise RuntimeError("Could not start the isolated admin server")
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def check_admin(page, key):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    loc = page.locator

    def check_width(name):
        # Tables may have their own scroller, but never scroll the entire page.
        assert loc("html").evaluate("e => e.scrollWidth <= e.clientWidth"), name

    def click_control(selector):
        target = loc(selector).first
        if loc("#nav-toggle").is_visible() and target.evaluate(
                "e => !e.getClientRects().length || e.getBoundingClientRect().right <= 0"):
            loc("#nav-toggle").click()
        target.click()

    page.goto("/admin.html")
    expect(loc("#gate")).to_be_visible()
    check_width("login")
    loc("#key-input").fill(key)
    loc("#key-input").press("Enter")
    expect(loc("#app")).to_be_visible()
    expect(loc("#overview")).to_be_visible()
    expect(loc("#users-body")).to_contain_text(EMAIL)
    check_width("overview")
    loc('[data-period="7"]').click()
    expect(loc("#signup-chart .point")).to_have_count(7)
    loc('[data-period="14"]').click()
    expect(loc("#signup-chart .point")).to_have_count(14)

    click_control("#btn-theme")
    expect(loc("html")).to_have_attribute("data-theme", "dark")
    click_control("#btn-theme")
    expect(loc("html")).to_have_attribute("data-theme", "light")
    with page.expect_response("**/admin/overview") as response:
        click_control("#btn-refresh")
    assert response.value.ok
    expect(loc("#btn-refresh")).to_be_enabled()

    sections = loc('#app nav a[href^="#"]').evaluate_all("a => a.map(el => el.hash)")
    assert {"#overview", "#users", "#orders", "#system"} <= set(sections), sections
    for section in dict.fromkeys(sections):
        if section == "#overview":
            continue
        if loc("#nav-toggle").is_visible():
            loc("#nav-toggle").click()
        loc(f'#app nav a[href="{section}"]').first.click()
        expect(loc(section)).to_be_visible()
        expect(loc("#overview")).to_be_hidden()
        check_width(section)
        if section == "#users":
            loc("#search").fill("missing@example.test")
            expect(loc("#users-body")).not_to_contain_text(EMAIL)
            loc("#search").fill("layout-check")
            loc("#users-body").get_by_text(EMAIL, exact=True).click()
            expect(loc("#drawer")).to_contain_text(EMAIL)
            expect(loc("#drawer")).to_be_in_viewport()
            check_width("workspace")
            page.keyboard.press("Escape")
            expect(loc("#drawer")).not_to_be_in_viewport()
            loc(".manage-btn").first.click()
            expect(loc(".manage-row").first).to_be_visible()
            check_width("plan controls")
        elif section == "#orders":
            loc("#tab-history").click()
            expect(loc("#order-search")).to_be_visible()
            expect(loc("#btn-refresh")).to_be_enabled()
            check_width("order history")
            loc("#tab-pending").click()
            expect(loc("#order-search")).to_be_hidden()
            expect(loc("#btn-refresh")).to_be_enabled()
        elif section == "#system":
            expect(loc("#qr-state")).to_contain_text("未上传")
            expect(loc("#alipay-rate")).to_contain_text("1 MYR = 1.65000000 CNY")
            expect(loc("#video-budget")).to_be_visible()
            for value in ("US$0.00", "US$20.00", "US$0.25", "Pro 3 点", "Team 12 点", "5 点 RM20.00"):
                expect(loc("#video-budget")).to_contain_text(value)
            check_width("budget")

    # Check that page two still maps to the correct account, and exporting
    # includes every matching page. These rows reuse the isolated user only.
    user = page.request.get("/admin/users", headers={"X-Admin-Key": key}).json()["users"][0]
    data = [dict(user, email=f"user-{i:02d}@example.test") for i in range(12)]
    data[0].update(plan="team", role="owner", plan_expires_at=page.evaluate(
        "() => new Date(Date.now() + 86400000).toISOString()"))
    data[1] = dict(data[0], email=data[1]["email"], role="member")
    page.route("**/admin/users", lambda route: route.fulfill(json={"users": data}))
    click_control('nav a[href="#overview"]')
    click_control("#btn-refresh")
    expect(loc("#btn-refresh")).to_be_enabled()
    loc("#kc-expiring").click()
    expect(loc("#users-body .lnk")).to_have_count(1)
    expect(loc("#users-body .lnk")).to_have_text(data[0]["email"])
    loc("#only-expiring").uncheck()
    loc("#next-page").click()
    expect(loc("#users-body .lnk").first).to_have_text(data[10]["email"])
    loc(".manage-btn").first.click()
    expect(loc("#plan-row-10")).to_be_visible()
    with page.expect_download() as download:
        loc('#users button[onclick="exportUsers()"]').click()
    assert len(download.value.path().read_text(encoding="utf-8-sig").splitlines()) == 13

    click_control('#btn-logout, button[onclick="logout()"]')
    expect(loc("#gate")).to_be_visible()
    expect(loc("#app")).to_be_hidden()
    expect(loc("#key-input")).to_have_value("")
    assert not page.evaluate("sessionStorage.getItem('lumio_admin_key')")
    assert not errors, errors


def run():
    with isolated_admin() as (url, key), sync_playwright() as playwright:
        api = playwright.request.new_context(base_url=url)
        response = api.post("/auth/register", data={"email": EMAIL, "password": secrets.token_urlsafe(18)})
        assert response.ok, response.status
        api.dispose()
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        for width in (1440, 375):
            context = browser.new_context(base_url=url, locale="zh-CN", reduced_motion="reduce",
                                          viewport={"width": width, "height": 820})
            context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url + "/") else r.abort())
            check_admin(context.new_page(), key)
            context.close()
            print(f"Passed admin at {width}px")
        browser.close()


if __name__ == "__main__":
    run()
