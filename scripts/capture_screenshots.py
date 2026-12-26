"""Capture showcase screenshots from the local seeded demo.

Usage (from the repo root, demo running via `pnpm demo`):

    uv run --project apps/api python scripts/capture_screenshots.py [outdir]

Defaults to docs/screenshots/. Captures the unauthenticated landing page,
signs in with the demo account for the workspace surfaces, and optionally
uses a separate ONBOARDING_EMAIL / ONBOARDING_PASSWORD account for the
onboarding screen so the demo account's onboarding state is not altered.
Every shot is best-effort: failures print and the run continues, so a
missing route never blocks the rest.
"""

import os
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def _env_required_nonblank(name: str, default: str) -> str:
    raw = os.environ.get(name)
    if raw is None:
        return default
    if not raw.strip():
        raise SystemExit(f"{name} is set but blank; unset it or provide a value.")
    return raw


def _env_optional_nonblank(name: str) -> str | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    if not raw.strip():
        raise SystemExit(f"{name} is set but blank; unset it or provide a value.")
    return raw


BASE = _env_required_nonblank("VAELOOM_DEMO_WEB_URL", "http://localhost:3000").rstrip("/")
API_BASE = _env_required_nonblank("VAELOOM_DEMO_API_URL", "http://127.0.0.1:8000").rstrip("/")
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/screenshots")
OUT.mkdir(parents=True, exist_ok=True)
EMAIL = _env_required_nonblank("DEMO_EMAIL", "demo@vaeloom.app").strip().lower()
PASSWORD = _env_required_nonblank("DEMO_PASSWORD", "demo1234")
ONBOARDING_EMAIL_RAW = _env_optional_nonblank("ONBOARDING_EMAIL")
ONBOARDING_PASSWORD = _env_optional_nonblank("ONBOARDING_PASSWORD")
if (ONBOARDING_EMAIL_RAW is None) != (ONBOARDING_PASSWORD is None):
    raise SystemExit("Set both ONBOARDING_EMAIL and ONBOARDING_PASSWORD, or neither.")
ONBOARDING_EMAIL = (
    ONBOARDING_EMAIL_RAW.strip().lower() if ONBOARDING_EMAIL_RAW is not None else None
)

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


def discover_workspace(email: str, password: str) -> str:
    """First workspace id via the API (login can land on /onboarding,
    where the URL carries no workspace id to scrape)."""
    import httpx

    r = httpx.post(
        f"{API_BASE}/api/v1/auth/login",
        json={"email": email, "password": password},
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
    if not items:
        raise RuntimeError("no workspaces returned for the demo account")
    workspace_id = items[0].get("id") if isinstance(items[0], dict) else None
    if not workspace_id:
        raise RuntimeError("workspace list item has no id")
    return f"/workspace/{workspace_id}"


def submit_login(page, email: str, password: str) -> None:
    page.goto(BASE + "/login", wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_selector("form[data-hydrated='true']", state="attached", timeout=30_000)
    page.wait_for_selector("input[type='email']", timeout=30_000)
    page.wait_for_timeout(300)
    page.fill("input[type='email']", email)
    page.fill("input[type='password']", password)
    page.get_by_role("button", name=re.compile("sign in", re.I)).first.click()
    page.wait_for_url(lambda u: "/login" not in str(u), timeout=60_000)
    page.wait_for_timeout(4000)


def login(page) -> str:
    submit_login(page, EMAIL, PASSWORD)
    m = re.search(r"/workspace/([^/?#]+)", page.url)
    ws = f"/workspace/{m.group(1)}" if m else ""
    if not ws:
        try:
            ws = discover_workspace(EMAIL, PASSWORD)
        except Exception as exc:
            print("workspace discovery failed:", exc)
            return ""
    if not ws or ws == "/workspace/":
        return ""
    if ws not in page.url:
        page.goto(BASE + ws, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(3500)
    return ws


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

    # Capture the landing page in a fresh unauthenticated context: after login
    # AuthRedirectProbe redirects / to the demo workspace.
    landing_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        landing_page = landing_ctx.new_page()
        landing_page.goto(BASE + "/", timeout=60_000)
        landing_page.wait_for_timeout(2500)
        landing_page.screenshot(path=str(OUT / "landing.png"))
        print("shot landing")
    except Exception as exc:
        print("FAILED landing", exc)
    finally:
        landing_ctx.close()

    # Authenticated desktop pass.
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    ws = login(page)
    if ws:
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
    else:
        print("skipping workspace captures: no workspace id discovered")
    page.close()

    # Onboarding creates an incomplete state for the signed-in account, so use
    # a separate throwaway account when supplied; never alter demo state.
    if ONBOARDING_EMAIL and ONBOARDING_PASSWORD:
        onboarding_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        try:
            opage = onboarding_ctx.new_page()
            submit_login(opage, ONBOARDING_EMAIL, ONBOARDING_PASSWORD)
            opage.goto(BASE + "/onboarding", wait_until="domcontentloaded", timeout=60_000)
            opage.wait_for_timeout(3500)
            opage.screenshot(path=str(OUT / "onboarding.png"))
            print("shot onboarding ->", opage.url)
        except Exception as exc:
            print("FAILED onboarding", exc)
        finally:
            onboarding_ctx.close()

        mobile_onboarding_ctx = browser.new_context(viewport={"width": 390, "height": 844})
        try:
            mopage = mobile_onboarding_ctx.new_page()
            submit_login(mopage, ONBOARDING_EMAIL, ONBOARDING_PASSWORD)
            mopage.goto(BASE + "/onboarding", wait_until="domcontentloaded", timeout=60_000)
            mopage.wait_for_timeout(3500)
            mopage.screenshot(path=str(OUT / "mobile-onboarding.png"))
            print("shot mobile-onboarding ->", mopage.url)
        except Exception as exc:
            print("FAILED mobile-onboarding", exc)
        finally:
            mobile_onboarding_ctx.close()
    else:
        print(
            "skipping onboarding captures: set ONBOARDING_EMAIL and "
            "ONBOARDING_PASSWORD to a separate throwaway account to enable them"
        )

    # Mobile dashboard uses the demo workspace discovered above.
    if ws:
        mpage = browser.new_page(viewport={"width": 390, "height": 844})
        mws = login(mpage)
        if mws:
            mpage.screenshot(path=str(OUT / "mobile-dashboard.png"))
            print("shot mobile-dashboard ->", mpage.url)
        else:
            print("skipping mobile-dashboard: no workspace id discovered")
        mpage.close()

    browser.close()
print("done ->", OUT)
