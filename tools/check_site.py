"""Optional Chromium smoke tests. Never use a live database or mail service."""
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check_optimizer(page, width):
    """Exercise a registered Free workspace with the results below the fold."""
    if width < 860:
        page.locator("#nav-toggle").click()
    else:
        page.set_viewport_size({"width": 980, "height": 580})
    page.locator('.nav-item[data-page="dashboard"]').click()
    budget = page.locator("#budget-amount")
    run = page.locator("#run-btn")
    feedback = page.locator("#run-feedback")
    action = page.locator("#run-action")
    results = page.locator("#results-section")

    budget.fill("100")
    with page.expect_response("**/optimize") as response:
        run.click()
    minimum = response.value.json()["min_cost"]
    expect(feedback).to_have_attribute("data-state", "info")
    expect(feedback).to_be_in_viewport(ratio=0.99)
    message_box = feedback.bounding_box()
    assistant = page.locator("#agent-fab").bounding_box()
    if assistant:
        assert message_box["y"] + message_box["height"] <= assistant["y"]
    expect(results).to_be_hidden()
    action.click()
    assert minimum <= int(budget.input_value()) < minimum + 1

    # A secondary network failure cannot erase a paid-for primary result.
    budget.fill("5000")
    page.route("**/optimize-plans", lambda route: route.abort())
    run.click()
    expect(run).to_be_disabled()
    expect(feedback).to_have_attribute("data-state", "done", timeout=20000)
    expect(page.locator("#biz-gmv")).to_be_in_viewport()
    expect(page.locator("#plans-section")).to_be_hidden()
    page.unroute("**/optimize-plans")

    # An upstream error may return HTML. Don't display parser errors or the
    # previous recommendation. The user needs an actionable, visible status.
    page.route("**/optimize", lambda route: route.fulfill(
        status=502, content_type="text/html", body="<h1>Bad Gateway</h1>",
        headers={"X-Request-ID": "test-request"}))
    run.click()
    expect(feedback).to_contain_text("test-request")
    expect(feedback).to_be_in_viewport(ratio=0.99)
    expect(results).to_be_hidden()
    expect(run).to_be_enabled()
    page.unroute("**/optimize")


def check_browser(browser, url, locale, width):
    context = browser.new_context(locale=locale, viewport={"width": width, "height": 860},
                                  reduced_motion="reduce")
    errors = []
    context.on("page", lambda p: p.on("pageerror", lambda error: errors.append(str(error))))
    page = context.new_page()
    locator = page.locator
    page.goto(url)
    expect(locator("html")).to_have_attribute("lang", locale)
    expect(locator("#home-sample")).to_be_visible()
    assert locator("#landing-page").evaluate("p => p.scrollWidth === p.clientWidth")

    if width < 860:
        locator(".home-menu").click()
    locator('#home-nav a[href="#how"]').click()
    initial = locator("#sample-gmv").inner_text()
    locator("#home-budget").press("ArrowRight")
    expect(locator("#sample-gmv")).not_to_have_text(initial)
    budget = locator("#sample-budget").inner_text().replace(",", "").strip("$")
    locator("#how [data-demo]").click()
    expect(locator("#budget-amount")).to_have_value(budget)
    expect(locator("#results-section")).to_be_visible(timeout=20000)
    if width < 860:
        locator("#demo-notice button").click()
        expect(locator("#auth-password")).to_have_attribute("autocomplete", "new-password")
        locator("#auth-close").click()
    else:
        # A plan chosen while still signed into the demo must survive sign-out.
        locator("#brand-home").click()

    locator('#pricing [data-term="yearly"]').click()
    price = locator('[data-plan-id="team"] [data-price]').inner_text()
    locator('[data-choose="team"]').click()
    expect(locator("#auth-password")).to_be_visible()
    expect(locator("#auth-password")).to_have_attribute("autocomplete", "new-password")
    locator("#auth-email").fill(f"site-{width}@example.com")
    locator("#auth-password").fill(secrets.token_urlsafe(18))
    locator("#auth-submit").click()
    expect(locator('[data-tier="team"] .bp-price')).to_contain_text(price)
    expect(locator("#demo-notice")).to_be_hidden()
    expect(locator("#results-section")).to_be_hidden()
    locator('[data-tier="team"] button').click()
    expect(locator("#pay-plan-name")).to_contain_text(price)
    expect(locator("#pay-manual")).to_be_visible()
    locator("#pay-modal button").first.click()
    check_optimizer(page, width)

    # An account change in another tab must discard the previous workspace.
    other = context.new_page()
    other.goto(url)
    other.locator(".home-pitch [data-start]").click()
    if width < 860:
        other.locator("#nav-toggle").click()
    other.locator('button[onclick="logout()"]').click()
    expect(locator("[data-login]")).to_be_visible()
    expect(locator("main")).to_be_hidden()
    assert not errors, errors
    context.close()


def run():
    # Use the project interpreter for the API even if Playwright is installed
    # separately. Pass only OS essentials to avoid inheriting a seller's config.
    python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "HOME", "TMP", "TEMP") if k in os.environ}
    with TemporaryDirectory(prefix="lumio-site-") as tmp:
        seed = ROOT / "data" / "seed_kols.json"
        (Path(tmp) / seed.name).write_bytes(seed.read_bytes())
        env.update(KOL_DATA_DIR=tmp, SQLITE_DIR=tmp, JWT_SECRET=secrets.token_urlsafe(40), JOBS_ENABLED="0")
        proc = subprocess.Popen([
            str(python) if python.exists() else sys.executable, "-m", "uvicorn", "backend.main:app",
            "--host", "127.0.0.1", "--port", "0", "--no-access-log", "--no-use-colors"
        ], cwd=ROOT, env=env, stderr=subprocess.PIPE, text=True)
        try:
            for line in proc.stderr:
                if "Uvicorn running on" in line:
                    url = line.split("Uvicorn running on ")[1].split()[0] + "/"
                    break
                print(line, end="")
            else:
                raise RuntimeError("Could not start the isolated site")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
                for locale, width in (("zh-CN", 375), ("en", 1440)):
                    check_browser(browser, url, locale, width)
                    print(f"Passed {locale} at {width}px")
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    run()
