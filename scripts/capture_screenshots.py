"""Capture showcase screenshots from the local seeded demo.

Usage (from the repo root, demo running via `pnpm demo`):

    uv run --project apps/api python scripts/capture_screenshots.py [outdir]

Defaults to docs/screenshots/. Logs in with the demo account, screenshots
the landing page, the key workspace surfaces, the knowledge-graph tab,
and one mobile-viewport dashboard. Every shot is best-effort: failures
print and the run continues, so a missing route never blocks the rest.
"""

import os
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("VAELOOM_DEMO_WEB_URL", "http://localhost:3000").rstrip("/")
API_BASE = os.environ.get("VAELOOM_DEMO_API_URL", "http://127.0.0.1:8000").rstrip("/")
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/screenshots")
OUT.mkdir(parents=True, exist_ok=True)
EMAIL = "demo@vaeloom.app"
PASSWORD = "demo1234"

# workspace-relative suffix -> screenshot slug
ROUTES = {
    "/chat": "chat",
    "/agents": "agents",
    "/memory": "memory",
    "/resume": "resume",
    "/jobs": "jobs",
    "/applications": "applications",
    "/search": "search",
}


def discover_workspace() -> str:
    """First workspace id via the API (login can land on /onboarding,
    where the URL carries no workspace id to scrape)."""
    import httpx

    r = httpx.post(
        f"{API_BASE}/api/v1/auth/login",
        json={"email": EMAIL, "password": PASSWORD},
        timeout=30,
    )
    r.raise_for_status()
    token = r.json()["access_token"]
    w = httpx.get(
        f"{API_BASE}/api/v1/workspaces",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    w.raise_for_status()
    items = w.json()
    if isinstance(items, dict):
        items = items.get("items") or items.get("workspaces") or []
    return f"/workspace/{items[0]['id']}"


def login(page) -> str:
    page.goto(BASE + "/login", wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_selector("form[data-hydrated='true']", state="attached", timeout=30_000)
    page.wait_for_selector("input[type='email']", timeout=30_000)
    page.wait_for_timeout(300)
    page.fill("input[type='email']", EMAIL)
    page.fill("input[type='password']", PASSWORD)
    page.get_by_role("button", name=re.compile("sign in", re.I)).first.click()
    page.wait_for_url(lambda u: "/login" not in str(u), timeout=60_000)
    page.wait_for_timeout(4000)
    m = re.search(r"/workspace/([^/?#]+)", page.url)
    if m:
        return f"/workspace/{m.group(1)}"
    try:
        return discover_workspace()
    except Exception as exc:
        print("workspace discovery failed:", exc)
        return ""


def shot(page, url: str, slug: str) -> None:
    try:
        page.goto(BASE + url, timeout=60_000)
        page.wait_for_timeout(3500)
        page.screenshot(path=str(OUT / f"{slug}.png"))
        print("shot", slug, page.url)
    except Exception as exc:
        print("FAILED", slug, url, exc)


with sync_playwright() as p:
    browser = p.chromium.launch()

    # Desktop pass.
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(BASE + "/", timeout=60_000)
    page.wait_for_timeout(2500)
    page.screenshot(path=str(OUT / "landing.png"))
    print("shot landing")

    ws = login(page)
    page.screenshot(path=str(OUT / "dashboard.png"))
    print("shot dashboard ->", ws)

    for suffix, slug in ROUTES.items():
        shot(page, ws + suffix, slug)

    # Knowledge graph lives behind a tab on the memory page. Click via JS:
    # role-based locators missed this tab in practice (plain <button>).
    try:
        page.goto(BASE + ws + "/memory", timeout=60_000)
        page.wait_for_timeout(3500)
        hit = page.evaluate("""() => {
          const els = [...document.querySelectorAll('button, a, [role="tab"]')];
          const el = els.find(e => (e.textContent || '').trim() === 'Knowledge Graph');
          if (el) { el.click(); return true; }
          return false;
        }""")
        if not hit:
            raise RuntimeError("Knowledge Graph tab not found")
        page.wait_for_timeout(4000)
        page.screenshot(path=str(OUT / "knowledge-graph.png"))
        print("shot knowledge-graph")
    except Exception as exc:
        print("FAILED knowledge-graph", exc)

    # Onboarding is a top-level route; capture whatever it renders for a
    # logged-in demo user (it may redirect to the workspace).
    shot(page, "/onboarding", "onboarding")
    page.close()

    # Mobile pass: login may land on onboarding (demo state), so navigate
    # to the known workspace explicitly for the dashboard shot.
    mpage = browser.new_page(viewport={"width": 390, "height": 844})
    login(mpage)
    mpage.screenshot(path=str(OUT / "mobile-onboarding.png"))
    print("shot mobile-onboarding")
    if ws:
        mpage.goto(BASE + ws, timeout=60_000)
        mpage.wait_for_timeout(3500)
        mpage.screenshot(path=str(OUT / "mobile-dashboard.png"))
        print("shot mobile-dashboard ->", mpage.url)
    mpage.close()

    browser.close()
print("done ->", OUT)
