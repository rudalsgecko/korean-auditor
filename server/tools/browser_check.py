#!/usr/bin/env python3
"""Drive the participant pages in a headless Chrome and save screenshots.

    python tools/browser_check.py http://127.0.0.1:8766 TOKEN OUT_DIR

Needs the `playwright` package and a local Chrome. Checks what a person would: options are
shown without names, the changed sentence is marked, keys 1/2/3 pick, E opens the editor with
the picked text, a vote moves the progress, and the page fits a narrow screen.
"""
import json
import os
import sys

from playwright.sync_api import sync_playwright

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def main(base, token, out):
    os.makedirs(out, exist_ok=True)
    report = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME if os.path.exists(CHROME) else None, headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("%s/p/%s" % (base, token))
        page.wait_for_selector("#options li")
        report["progress_start"] = page.inner_text("#progress")
        report["options"] = page.locator("#options li").count()
        report["marks"] = page.locator("#options mark").count()
        report["context"] = {"doctype": page.inner_text("#doctype"), "heading": page.inner_text("#heading"),
                             "prev": page.inner_text("#prev")}
        report["names_hidden"] = not any(w in page.content() for w in ('"orig"', '"side"', "원문 유지"))
        report["next_disabled_before_pick"] = page.is_disabled("#next")
        page.keyboard.press("2")
        report["picked_by_key"] = page.locator("#options li.picked").count() == 1 and not page.is_disabled("#next")
        page.screenshot(path=os.path.join(out, "vote-desktop.png"), full_page=True)
        picked_text = page.inner_text("#options li.picked .text")
        page.keyboard.press("e")
        report["editor_prefilled_with_pick"] = page.input_value("#custom").strip() == picked_text.strip()
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=os.path.join(out, "vote-mobile-edit.png"), full_page=True)
        report["mobile_no_sideways_scroll"] = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.click("#edit")  # back to the options
        page.click("#options li >> nth=0")
        page.click("#tags button >> nth=0")
        page.keyboard.press("Enter")
        page.wait_for_function("document.getElementById('progress').textContent.startsWith('1 /')")
        report["progress_after_vote"] = page.inner_text("#progress")
        page.screenshot(path=os.path.join(out, "vote-mobile-next.png"), full_page=True)
        page.goto("%s/p/%s/me" % (base, token))
        page.screenshot(path=os.path.join(out, "me-mobile.png"), full_page=True)
        report["me_no_sideways_scroll"] = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto("%s/admin" % base)
        page.screenshot(path=os.path.join(out, "admin-desktop.png"), full_page=True)
        report["admin_sections"] = page.locator("main h2").count()
        report["js_errors"] = errors
        browser.close()
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3])
