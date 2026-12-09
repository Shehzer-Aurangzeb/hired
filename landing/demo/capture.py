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
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)

        def shot(name: str, full: bool = False) -> None:
            # The screens are fictional already; the demo banner is not part of the product.
            page.add_style_tag(content="[role=status]:has(app-icon), .demo-banner { display: none !important }")
            page.evaluate("document.querySelectorAll('div').forEach(d => { if (d.textContent.trim().startsWith('Demo mode.') && d.children.length < 4) d.style.display = 'none' })")
            page.wait_for_load_state("load")
            page.wait_for_timeout(1200)
            page.screenshot(path=OUT / f"{name}.png", full_page=full)
            print("wrote", name)

        page.goto(f"{URL}/login")
        page.fill("#password", PASSWORD)
        page.click("button[type=submit]")
        page.wait_for_url(lambda url: "/login" not in url)

        page.goto(f"{URL}/generate")
        page.fill("textarea", JD)
        shot("paste")
        page.click("button:has-text('Check fit')")
        page.wait_for_selector("text=Generate a CV")
        shot("fit")

        with page.expect_response("**/api/generate") as generated:
            page.click("button:has-text('Generate a CV')")
        cv = generated.value.json()["cv"]
        page.wait_for_selector("button:has-text('Export')", timeout=60_000)
        page.wait_for_timeout(1500)  # the preview iframe renders after the result
        shot("generate")
        # Same template the PDF prints from, at Letter width (8.5in at 96dpi).
        html = page.request.post(f"{URL}/api/preview", data={"cv": cv}).text()
        sheet = browser.new_page(viewport={"width": 816, "height": 1056}, device_scale_factor=2)
        sheet.set_content(html)
        sheet.add_style_tag(content="html { padding: 0.25in; background: #fff }")  # the PDF margins
        sheet.wait_for_timeout(500)
        sheet.screenshot(path=OUT / "cv.png")
        sheet.close()
        print("wrote cv")

        page.goto(f"{URL}/applications")
        shot("applications")

        # A saved application with its PDF, the screen a sent CV lives on.
        rows = page.request.get(f"{URL}/api/applications").json()
        sent = next(r for r in rows if r["has_pdf"] and r["status"] != "saved")
        page.goto(f"{URL}/applications/{sent['id']}")
        page.wait_for_timeout(1500)  # the PDF preview renders after the page
        shot("detail")

        # Logging a new person: the form that takes the note you sent and the day.
        page.click("button:has-text('Add person')")
        page.fill("input[placeholder='Victor Lecerf']", "Priya Raman")
        page.fill("input[placeholder^='Hiring manager']", "Engineering manager")
        page.fill("input[placeholder^='https://www.linkedin']", "https://www.linkedin.com/in/priya-raman-demo")
        page.fill("textarea[placeholder^='Paste the note']", "Hi Priya, I applied for the Senior Front-End role and rebuilt a 50,000-row ledger table at my last job. Would be glad to connect.")
        page.wait_for_timeout(500)
        shot("outreach")

        page.goto(f"{URL}/profile")
        shot("profile")

        # Ask: a folder or repository in, with a note on what it is. Not sent:
        # the demo engine reads no files, so the proposal itself cannot be shown.
        page.goto(f"{URL}/profile?tab=ask")
        page.fill("#folder-input", "https://github.com/maya-okafor/ledgerline")
        page.fill("#note-input", "The Ledgerline app already in my profile. I added the Redux migration since.")
        page.wait_for_timeout(400)
        shot("ask")

        # History: versions on the left, what restoring would change on the right.
        page.goto(f"{URL}/profile?tab=history")
        page.wait_for_selector("text=Versions")
        page.click("button:has-text('v1')")
        page.wait_for_selector("text=Restoring v1 would change", timeout=30_000)
        page.wait_for_timeout(600)
        shot("history")

        browser.close()


if __name__ == "__main__":
    main()
