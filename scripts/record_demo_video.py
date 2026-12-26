"""Record the 60-90s captioned Vaeloom hero walkthrough video and refreshed GIF.

Usage (against a running seeded demo stack, default http://localhost:3000):

    VAELOOM_DEMO_WEB_URL=http://127.0.0.1:3234 \\
    VAELOOM_DEMO_API_URL=http://127.0.0.1:8234 \\
    uv run --project apps/api python scripts/record_demo_video.py

Outputs:
  docs/screenshots/demo.mp4   -- 1440x900 H.264 MP4 with burned-in captions
  docs/screenshots/demo.gif   -- Refresh inline README walkthrough GIF
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def _env_required_nonblank(name: str, default: str) -> str:
    """Use the default only when unset; fail fast on an explicitly blank value.

    Same rule as `scripts/capture_screenshots.py` and `scripts/seed.py`.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    if not raw.strip():
        raise SystemExit(f"{name} is set but blank; unset it or provide a value.")
    return raw


WEB_URL = _env_required_nonblank("VAELOOM_DEMO_WEB_URL", "http://localhost:3000").rstrip("/")
API_URL = _env_required_nonblank("VAELOOM_DEMO_API_URL", "http://127.0.0.1:8000").rstrip("/")
OUT_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else (ROOT / "docs" / "screenshots")
OUT_DIR.mkdir(parents=True, exist_ok=True)

EMAIL = _env_required_nonblank("DEMO_EMAIL", "demo@vaeloom.app").strip().lower()
PASSWORD = _env_required_nonblank("DEMO_PASSWORD", "demo1234")


@dataclass
class CaptionSegment:
    start_s: float
    end_s: float
    title: str
    subtitle: str


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _write_ass_captions(path: Path, segments: list[CaptionSegment]) -> None:
    header = """[Script Info]
Title: Vaeloom Showcase Walkthrough
ScriptType: v4.00+
PlayResX: 1440
PlayResY: 900
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: PillTitle,Segoe UI,28,&H00FFFFFF,&H00FFFFFF,&H0012141E,&HC80B0F1A,1,0,0,0,100,100,0,0,3,10,0,2,48,48,54,1
Style: PillSub,Segoe UI,21,&H00CBD5E1,&H00CBD5E1,&H0012141E,&HC80B0F1A,0,0,0,0,100,100,0,0,3,8,0,2,48,48,22,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for seg in segments:
        st = _fmt_ass_time(seg.start_s)
        et = _fmt_ass_time(seg.end_s)
        title = seg.title.replace("\n", "\\N")
        sub = seg.subtitle.replace("\n", "\\N")
        lines.append(f"Dialogue: 1,{st},{et},PillTitle,,0,0,0,,{title}")
        lines.append(f"Dialogue: 0,{st},{et},PillSub,,0,0,0,,{sub}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _discover_workspace() -> str:
    r = httpx.post(
        f"{API_URL}/api/v1/auth/login",
        json={"email": EMAIL, "password": PASSWORD},
        timeout=30,
        trust_env=False,
    )
    r.raise_for_status()
    token = r.json()["access_token"]
    w = httpx.get(
        f"{API_URL}/api/v1/workspaces",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
        trust_env=False,
    )
    w.raise_for_status()
    items = w.json()
    if isinstance(items, dict):
        items = items.get("items") or items.get("workspaces") or []
    return items[0]["id"]


def _smooth_scroll(page, pixels: int = 380, steps: int = 8) -> None:
    delta = pixels // steps
    for _ in range(steps):
        page.mouse.wheel(0, delta)
        page.wait_for_timeout(120)


def main() -> int:
    ws_id = _discover_workspace()
    ws_base = f"{WEB_URL}/workspace/{ws_id}"
    tmpdir = Path(tempfile.mkdtemp(prefix="vaeloom-video-"))
    raw_video: Path | None = None
    segments: list[CaptionSegment] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                color_scheme="dark",
                record_video_dir=str(tmpdir),
                record_video_size={"width": 1440, "height": 900},
            )
            context.add_init_script("try { localStorage.setItem('theme', 'dark'); } catch (_) {}")
            page = context.new_page()
            # Match default dark showcase aesthetic cleanly
            t0 = time.monotonic()

            def mark_scene(title: str, subtitle: str, fn) -> None:
                start = time.monotonic() - t0
                fn()
                end = time.monotonic() - t0
                segments.append(CaptionSegment(start, end, title, subtitle))

            # Scene 1: Landing & Sign-in (0 - ~11s)
            def scene_landing_login() -> None:
                page.goto(f"{WEB_URL}/", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(2800)
                _smooth_scroll(page, 320, steps=6)
                page.wait_for_timeout(1200)

                page.goto(f"{WEB_URL}/login", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_selector("form[data-hydrated='true']", state="attached", timeout=30_000)
                page.wait_for_selector("#email", timeout=30_000)
                page.wait_for_timeout(600)
                page.fill("#email", EMAIL)
                page.fill("#password", PASSWORD)
                page.wait_for_timeout(700)
                page.get_by_role("button", name=re.compile("sign in", re.I)).first.click()
                page.wait_for_url(lambda u: "/login" not in str(u), timeout=60_000)
                page.wait_for_timeout(1800)

            mark_scene(
                "01 · Zero-Config Boot & Authenticated Session",
                "Next.js 15 App Router + FastAPI Modular Monolith (PostgreSQL FORCE RLS / SQLite Demo)",
                scene_landing_login,
            )

            # Scene 2: Dashboard overview (~10s)
            def scene_dashboard() -> None:
                page.goto(ws_base, wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(3500)
                _smooth_scroll(page, 360, steps=8)
                page.wait_for_timeout(2600)
                page.evaluate("() => window.scrollTo({top: 0, behavior: 'instant'})")
                page.wait_for_timeout(1200)

            mark_scene(
                "02 · Workspace Dashboard & Consolidated Portal Switcher",
                "Above-the-fold KPIs, interactive Briefing checklist, and zero-404 enterprise gating",
                scene_dashboard,
            )

            # Scene 3: Documents & Ingestion Quarantine (~9s)
            def scene_documents() -> None:
                page.goto(f"{ws_base}/documents", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(3500)
                _smooth_scroll(page, 260, steps=5)
                page.wait_for_timeout(2600)

            mark_scene(
                "03 · Document Vault & Quarantine Ingestion Pipeline",
                "Prompt-injection quarantine isolation (embedding_id=None) with zero synthetic vectors",
                scene_documents,
            )

            # Scene 4: Memory & Knowledge Graph (~11s)
            def scene_memory_kg() -> None:
                page.goto(f"{ws_base}/memory", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(3200)
                page.evaluate("""() => {
                    const els = [...document.querySelectorAll('button, a, [role="tab"]')];
                    const tab = els.find(e => (e.textContent || '').trim() === 'Knowledge Graph');
                    if (tab) tab.click();
                }""")
                page.wait_for_timeout(4500)

            mark_scene(
                "04 · Grounded Memory Vault & Knowledge Graph",
                "Seeded DocumentChunk + Embedding rows, entity provenance, and workspace isolation",
                scene_memory_kg,
            )

            # Scene 5: Hybrid RRF Search (~9s)
            def scene_search() -> None:
                page.goto(f"{ws_base}/search", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(1600)
                search_box = page.locator("main input[type='search'], main input[type='text']").first
                if search_box.count() > 0:
                    search_box.fill("TechCorp")
                    search_box.press("Enter")
                page.wait_for_timeout(4400)

            mark_scene(
                "05 · Unified Hybrid RRF Search",
                "Vector cosine similarity + lexical matching across documents, memories, and graph nodes",
                scene_search,
            )

            # Scene 6: Resume Tailor & Applications Kanban (~11s)
            def scene_resume_apps() -> None:
                page.goto(f"{ws_base}/resume", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(4000)
                page.goto(f"{ws_base}/applications", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(4000)

            mark_scene(
                "06 · Tailored Resume Builder & Career Application Pipeline",
                "Typst & Playwright PDF export alongside multi-stage application tracking",
                scene_resume_apps,
            )

            # Scene 7: AI Chat & Fail-Closed Approvals (~11s)
            def scene_chat_approvals() -> None:
                page.goto(f"{ws_base}/chat", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(3400)
                page.goto(f"{ws_base}/approvals", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(3800)

            mark_scene(
                "07 · Bounded Multi-Agent Orchestrator & Approval Gate",
                "LoopSafetyTracker budgets + fail-closed SHA-256 HMAC verification (HTTP 403 on mismatch)",
                scene_chat_approvals,
            )

            # Scene 8: Dev Mode Capabilities & Cognitive Architecture (~9s)
            def scene_developer() -> None:
                page.goto(f"{ws_base}/capabilities", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(3400)
                page.goto(f"{ws_base}/cognition", wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(3400)

            mark_scene(
                "08 · Developer Mode, MCP Capabilities & Cognition Matrix",
                "30 specialist agent modules · MCP connectors · OpenAPI 352 paths / 439 ops",
                scene_developer,
            )

            raw_video_obj = page.video
            context.close()
            browser.close()
            if raw_video_obj is not None:
                raw_video = Path(raw_video_obj.path())

        if raw_video is None or not raw_video.exists():
            raise RuntimeError("Playwright did not produce a recorded video file")

        ass_path = tmpdir / "captions.ass"
        _write_ass_captions(ass_path, segments)

        mp4_out = OUT_DIR / "demo.mp4"
        gif_out = OUT_DIR / "demo.gif"
        palette_path = tmpdir / "palette.png"

        # 1. Burn crisp lower-third captions into web-optimized H.264 MP4
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(raw_video),
                "-vf",
                "subtitles=captions.ass,fps=25,scale=1440:900:flags=lanczos",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "22",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-an",
                str(mp4_out),
            ],
            cwd=str(tmpdir),
            check=True,
        )

        # 2. Generate crisp compact 2-pass GIF from the captioned MP4 for README
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(mp4_out),
                "-vf",
                "fps=6,scale=800:-1:flags=lanczos,palettegen=stats_mode=diff",
                str(palette_path),
            ],
            cwd=str(tmpdir),
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(mp4_out),
                "-i",
                str(palette_path),
                "-lavfi",
                "fps=6,scale=800:-1:flags=lanczos [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=5",
                str(gif_out),
            ],
            cwd=str(tmpdir),
            check=True,
        )

        duration_s = segments[-1].end_s if segments else 0.0
        print(
            f"Recorded showcase demo cleanly: {mp4_out} ({mp4_out.stat().st_size // 1024} KB), "
            f"{gif_out} ({gif_out.stat().st_size // 1024} KB), duration ~{duration_s:.1f}s"
        )
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
