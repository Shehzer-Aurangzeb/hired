# Captures the landing screenshots. Run: cd backend && .venv/bin/python ../landing/demo/capture.py
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "src" / "assets" / "shots"
BACKEND = HERE.parents[1] / "backend"
PORT = 8765
MENU = 232  # the app's side menu width, px
URL = f"http://127.0.0.1:{PORT}"
PASSWORD = "demo-password-for-screenshots"  # the demo's own sign-in, never a real one

# Must be set before importing the app, which reads settings at import time.
tmp = Path(tempfile.mkdtemp(prefix="hired-demo-"))
# bin/hired exports this; a script run on its own has to agree with it, or
# Playwright looks in ~/Library/Caches where macOS and cleanup tools delete it.
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".playwright"))
os.environ.update(
    HIRED_DEMO="1",
    HIRED_DATABASE_URL="sqlite://",  # in memory: demo mode refuses anything else
    HIRED_SECRET_KEY="demo-only-not-a-secret",
    HIRED_OLLAMA_MODEL="",
)
sys.path.insert(0, str(BACKEND))

from app.auth import hash_password  # noqa: E402

os.environ["HIRED_PASSWORD_HASH"] = hash_password(PASSWORD)

import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from app import demo  # noqa: E402
from app.main import app  # noqa: E402

JD = demo.JD


def serve() -> None:
    # The app seeds itself on startup in demo mode, with canned answers.
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(300):
        if server.started:
            return
        time.sleep(0.1)
    raise SystemExit("demo server did not start")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    serve()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2, color_scheme="light")

        # Tour screens: the landing page draws its own side menu, so these are
        # cut at the app's 232px menu, and get a dark copy too. The app's System
        # theme follows the emulated colour scheme; no class or setting is touched.
        def hide_banner() -> None:
            # The screens are fictional already; the demo banner is not part of the product.
            page.add_style_tag(content="[role=status]:has(app-icon), .demo-banner { display: none !important }")
            page.evaluate("document.querySelectorAll('div').forEach(d => { if (d.textContent.trim().startsWith('Demo mode.') && d.children.length < 4) d.style.display = 'none' })")

        def shot(name: str) -> None:
            clip = {"x": MENU, "y": 0, "width": 1440 - MENU, "height": 900}
            hide_banner()
            page.wait_for_load_state("load")
            page.wait_for_timeout(1200)
            page.screenshot(path=OUT / f"{name}.png", clip=clip)
            print("wrote", name)
            page.emulate_media(color_scheme="dark")
            page.wait_for_timeout(400)
            page.screenshot(path=OUT / f"{name}-dark.png", clip=clip)
            page.emulate_media(color_scheme="light")
            print("wrote", f"{name}-dark")

        page.goto(f"{URL}/login")
        page.fill("#password", PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(lambda url: "/login" not in url)

        # Every page in the side menu, in menu order, before the CV flow adds anything.
        # Each waits for one invented name, so the shot is never of a loading page.
        for name, path, wait in [
            ("today", "/today", "text=Copperline"),
            ("jobs", "/jobs", "text=Globex"),
            ("startups", "/jobs/startups", "text=Pied Piper"),
            ("events", "/events", "text=Front-End Night Toronto"),
            ("applications", "/applications", "text=Larkspur"),
            ("interviews", "/interviews", "text=Practise a virtualised list"),
            ("outreach", "/outreach", "text=Priya Raman"),
            ("open-source", "/open-source", "text=Focus jumps to the top"),
            ("profile", "/profile", "text=Ledgerline"),
            ("skills", "/skills", "text=An invented skill for the demo"),
            ("settings", "/settings", "h1"),
        ]:
            page.goto(f"{URL}{path}")
            page.wait_for_selector(wait)
            shot(name)

        # The run log, opened from the footer, on the CV job mid-run.
        page.goto(f"{URL}/jobs")
        page.wait_for_selector("text=Globex")
        page.locator("button[aria-haspopup=dialog]:visible", has_text="Northgate").first.click()
        page.locator("button:visible", has_text="Northgate · Product Engineer").first.click()
        page.wait_for_selector("[aria-label='Selected job']")
        shot("runlog")
        page.keyboard.press("Escape")

        # The menu itself, uncut and outside the repo: the landing page redraws it in HTML,
        # and this is what it is checked against. Its badges are the ones the page copies.
        page.goto(f"{URL}/today")
        page.wait_for_selector("#main-nav a[href='/outreach'] .nav-badge")  # the last badge to land
        hide_banner()
        page.wait_for_timeout(1200)
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)
            page.wait_for_timeout(400)
            page.screenshot(path=Path(tempfile.gettempdir()) / f"hired-menu-{scheme}.png", clip={"x": 0, "y": 0, "width": MENU, "height": 900})
        page.emulate_media(color_scheme="light")
        print("menu badges", page.evaluate("fetch('/api/nav/counts').then(r => r.json())"))
        print("menu footer", page.locator("#main-nav .card").inner_text())
        print("menu shots in", tempfile.gettempdir())

        page.goto(f"{URL}/generate")
        page.fill("textarea", JD)
        page.click("button:has-text('Check fit')")
        page.wait_for_selector("text=Generate a CV")
        with page.expect_response("**/api/generate") as generated:
            page.click("button:has-text('Generate a CV')")
        cv = generated.value.json()["cv"]
        page.wait_for_selector("button:has-text('Export')", timeout=60_000)
        page.wait_for_timeout(1500)  # the preview iframe renders after the result
        shot("generate")

        # The one-page output, for the CV tool section: the template the PDF prints from,
        # at Letter width (8.5in at 96dpi), with the PDF's margins.
        html = page.request.post(f"{URL}/api/preview", data={"cv": cv}).text()
        sheet = browser.new_page(viewport={"width": 816, "height": 1056}, device_scale_factor=2)
        sheet.set_content(html)
        sheet.add_style_tag(content="html { padding: 0.25in; background: #fff }")
        sheet.wait_for_timeout(500)
        sheet.screenshot(path=OUT / "cv.png")
        sheet.close()
        print("wrote cv")

        browser.close()


if __name__ == "__main__":
    main()
