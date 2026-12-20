"""Public-site plumbing: sitemap, robots, the branded 404 page, and the
brand palette (no green or warm accents, per the Lumio visual direction)."""
import colorsys
import os
import re
import sys
from pathlib import Path

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
from backend.main import app

client = TestClient(app)
ROOT = Path(__file__).resolve().parent.parent
HTML = {"Accept": "text/html,application/xhtml+xml"}


def test_sitemap_lists_public_pages_with_absolute_urls():
    r = client.get("/sitemap.xml")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/xml")
    assert "<loc>http://testserver/</loc>" in r.text
    assert "<loc>http://testserver/legal.html</loc>" in r.text
    assert "admin" not in r.text


def test_robots_points_at_sitemap_and_keeps_private_paths_out():
    r = client.get("/robots.txt")
    assert r.status_code == 200
    assert "Sitemap: http://testserver/sitemap.xml" in r.text
    assert "Disallow: /admin.html" in r.text


def test_unknown_page_gets_branded_404():
    r = client.get("/no-such-page")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("text/html")
    assert "Lumio" in r.text and "返回 Lumio" in r.text


def test_api_errors_stay_json():
    r = client.get("/kol/does-not-exist", headers={**HTML, "Authorization": "Bearer x"})
    assert r.status_code in (401, 404)
    assert r.headers["content-type"].startswith("application/json")


def _off_brand(hexcode: str) -> bool:
    h = hexcode.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    if sat < 0.3 or not 0.06 < light < 0.95:
        return False                                     # greys, near-black, near-white
    green = 0.17 < hue < 0.5
    warm = 0.04 < hue < 0.17                             # orange / amber / brown / yellow
    return green or warm


def test_no_green_or_warm_brand_colours():
    files = ["frontend/index.html", "frontend/admin.html", "frontend/legal.html",
             "frontend/404.html", "frontend/admin.css", "frontend/src/input.css", "frontend/landing.css",
             "frontend/auth.css", "frontend/console.css"]
    bad = []
    for f in files:
        for n, line in enumerate((ROOT / f).read_text(encoding="utf-8").splitlines(), 1):
            for m in re.finditer(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", line):
                if _off_brand(m.group(0)):
                    bad.append(f"{f}:{n} {m.group(0)}")
    assert not bad, "off-brand colours: " + ", ".join(bad)


def test_public_site_is_self_contained():
    html = client.get("/", headers=HTML).text
    assert "http://testserver/og.jpg" in html and "__SITE__" not in html
    assert '<link rel="canonical" href="http://testserver/"' in html
    for page in (html, client.get("/legal.html").text, client.get("/admin.html").text,
                 client.get("/missing").text):
        assert "fonts.googleapis.com" not in page
        assert "/fonts/fonts.css" in page
        assert "/lumio.svg" in page

    for asset in ("landing.js", "landing.css", "console.css", "auth.css", "lumio.svg",
                  "assets/creators.webp", "fonts/fonts.css"):
        assert "/" + asset in html
        response = client.get("/" + asset)
        assert response.status_code == 200 and response.content

    assert '/admin.css' in client.get('/admin.html').text
    assert '#sidebar' in client.get('/admin.css').text
    css = client.get("/fonts/fonts.css").text
    for filename in re.findall(r"url\('\./([^']+)'\)", css):
        assert client.get("/fonts/" + filename).content.startswith(b"wOF2")
