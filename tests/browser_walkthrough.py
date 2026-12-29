"""End-to-end check in a real browser, on a running demo server. Optional.

    pip install playwright && playwright install chromium
    python tests/browser_walkthrough.py http://localhost:8000 <demo password> [screenshot folder]

Start from freshly loaded demo data. It imports the live demo files, investigates and
escalates the new alert, closes a High alert with two people, changes a rule, and fails
on any script error.
"""
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL, PASSWORD = sys.argv[1].rstrip("/"), sys.argv[2]
SHOTS = Path(sys.argv[3]) if len(sys.argv) > 3 else None
DATA = Path(__file__).resolve().parent.parent / "data" / "scenarios"
EXPECTED = ("401", "409")   # not signed in yet; rationale too short, on purpose
errors: list[str] = []


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch()

        def sign_in(user):
            page = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True).new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error"
                    and not any(code in m.text for code in EXPECTED) else None)
            page.goto(URL)
            page.select_option("#user", user)
            page.fill("#password", PASSWORD)
            page.click("text=Sign in >> nth=-1")
            expect(page.locator("h1")).to_have_text("Transaction alert dashboard")
            return page

        def shot(page, name):
            if SHOTS:
                SHOTS.mkdir(parents=True, exist_ok=True)
                page.mouse.move(0, 0)
                page.screenshot(path=SHOTS / f"{name}.png")

        def decide(page, value, why):
            page.select_option("#decision", value)
            page.fill("#rationale", why)
            page.click("dialog button:has-text('Record decision')")
            expect(page.locator("#dialog")).not_to_be_visible()

        analyst = sign_in("analyst")
        shot(analyst, "1_dashboard")

        analyst.goto(URL + "/#/import")
        files = analyst.locator("input[type=file]")
        files.nth(0).set_input_files(DATA / "live_demo_customers.csv")
        analyst.click("text=Import profiles")
        expect(analyst.locator("#toast")).to_contain_text("2 profiles imported")
        files.nth(1).set_input_files(DATA / "invalid_rows.csv")
        analyst.click("text=Check the file")
        expect(analyst.locator(".stats")).to_contain_text("10Rejected")
        shot(analyst, "2_import_checks")
        files.nth(1).set_input_files(DATA / "live_demo_transactions.csv")
        analyst.click("text=Check the file")
        analyst.click("text=Import 7 valid rows")
        expect(analyst.locator("#dialog")).to_contain_text("1 new alert")
        analyst.click("text=Open the queue")

        analyst.fill("input[type=search]", "Tidewater")
        analyst.click("tr.go")
        expect(analyst.locator("h1")).to_contain_text("AML-0009")
        expect(analyst.locator("body")).to_contain_text("Human escalation recommended")
        expect(analyst.locator("tr.hit")).to_contain_text("you are now in audit mode")
        shot(analyst, "3_investigation")
        analyst.click("text=Authorise escalation…")
        analyst.fill("#rationale", "short")
        analyst.click("dialog button:has-text('Record decision')")
        expect(analyst.locator("dialog .error")).to_contain_text("15 characters")
        decide(analyst, "escalate", "The reference tries to steer the review and no document explains the flows.")
        expect(analyst.locator("main")).to_contain_text("Escalated")
        with analyst.expect_download() as download:
            analyst.click("text=Report (PDF)")
        assert download.value.suggested_filename == "AML-0009_report.pdf"

        analyst.goto(URL + "/#/queue")
        analyst.fill("input[type=search]", "Northstar")
        analyst.click("tr.go")
        analyst.locator("input[type=file]").set_input_files(DATA / "sample_invoice.pdf")
        analyst.click("text=Attach PDF")
        expect(analyst.locator("body")).to_contain_text("sample_invoice.pdf, 1 page")
        analyst.click("button:has-text('Record decision')")
        decide(analyst, "close", "Test of the two-person rule on a High alert.")
        expect(analyst.locator("body")).to_contain_text("Waiting for a second person")
        case = analyst.url

        officer = sign_in("officer")
        officer.goto(case)
        officer.click("button:has-text('Record decision')")
        decide(officer, "return_to_analyst", "The origin of the incoming transfers is still unknown.")
        expect(officer.locator("main .tag.blue").first).to_have_text("Open")
        officer.goto(URL + "/#/audit")
        expect(officer.locator("body")).to_contain_text("The chain is intact")
        shot(officer, "4_audit")

        admin = sign_in("admin")
        admin.goto(URL + "/#/rules")
        admin.locator("input[type=number]").first.fill("38")
        admin.fill("#why", "Walkthrough test")
        admin.click("text=Save new version")
        expect(admin.locator("h1 + p")).to_contain_text("Settings version 2")
        admin.goto(URL + "/#/dashboard")
        admin.click("text=Reset demo")
        admin.click("dialog button:has-text('Reset demo')")
        expect(admin.locator(".kpi-value").first).to_have_text("3,104", timeout=60_000)
        for name in ("method", "import", "queue"):
            admin.goto(f"{URL}/#/{name}")
            expect(admin.locator("h1")).to_be_visible()
        admin.set_viewport_size({"width": 390, "height": 844})
        assert admin.evaluate("document.documentElement.scrollWidth <= innerWidth"), "horizontal scroll on a phone"
        browser.close()
    if errors:
        sys.exit("Browser errors:\n" + "\n".join(errors))
    print("Browser walkthrough passed.")


if __name__ == "__main__":
    main()
