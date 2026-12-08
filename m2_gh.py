
import argparse
import base64
import json
import os
import re
import time
from pathlib import Path
from playwright.sync_api import sync_playwright
import m3_gh

TIMEFRAME_ORDER = {
    "15m.png": 1,
    "30m.png": 2,
    "1h.png": 3,
    "4h.png": 4,
    "1d.png": 5,
}
TARGET_URL = "https://gemini.google.com/app/18c1ee76d6206eea"
SKILL_TAG = "@zecusdt-multi-timeframe-analyst"
AUTH_FILE = Path("gemini_auth.json")
SCREENSHOT_DIR = Path("screenshot")
ERROR_DIR = Path("error")

def restore_gemini_auth() -> None:
    secret_b64 = os.getenv("GEMINI_AUTH_BASE64", "").strip()
    if not secret_b64:
        if not AUTH_FILE.exists():
            raise RuntimeError("GEMINI_AUTH_BASE64 is missing and gemini_auth.json does not exist.")
        print("Using existing local Gemini authentication.")
        return
    try:
        decoded = base64.b64decode(secret_b64, validate=True)
        state = json.loads(decoded)
        if not isinstance(state, dict) or not isinstance(state.get("cookies"), list) or not isinstance(state.get("origins"), list):
            raise ValueError("Invalid Playwright storage-state structure.")
    except Exception as error:
        raise RuntimeError("GEMINI_AUTH_BASE64 is invalid. Export a fresh Playwright storage-state JSON.") from error
    AUTH_FILE.write_bytes(decoded)
    AUTH_FILE.chmod(0o600)
    print("Restored Gemini authentication.")
    print(f"Cookies available: {len(state['cookies'])}")
    print(f"Origins available: {len(state['origins'])}")

def export_gemini_auth() -> None:
    profile_dir = Path(os.getenv("GEMINI_PROFILE_DIR", "gemini_profile"))
    if not profile_dir.is_dir():
        raise FileNotFoundError(f"Gemini profile not found: {profile_dir}. Configure GEMINI_PROFILE_DIR.")
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,
            args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
            viewport={"width": 1600, "height": 1000},
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("https://gemini.google.com/", wait_until="domcontentloaded", timeout=90000)
            input("Verify that Gemini is logged in, then press Enter to export authentication...")
            if "accounts.google.com" in page.url.lower():
                raise RuntimeError("Google authentication is not complete.")
            state = context.storage_state(indexed_db=True)
        finally:
            context.close()
    AUTH_FILE.write_text(json.dumps(state, separators=(",", ":")))
    AUTH_FILE.chmod(0o600)
    encoded = base64.b64encode(AUTH_FILE.read_bytes()).decode("ascii")
    print("\nGemini authentication exported successfully.")
    print(f"File: {AUTH_FILE}")
    print(f"Cookies: {len(state['cookies'])}")
    print(f"Origins: {len(state['origins'])}")
    print(f"Base64 size: {len(encoded)} bytes")
    print("\nUpdate your GitHub Secret GEMINI_AUTH_BASE64 with the exported Base64 content.")

def browser_args():
    return [
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-dev-shm-usage",
        "--disable-blink-features=AutomationControlled",
    ]

def create_gemini_context(playwright):
    browser = playwright.chromium.launch(headless=True, args=browser_args())
    try:
        context = browser.new_context(
            viewport={"width": 1600, "height": 1000},
            storage_state=str(AUTH_FILE),
        )
    except Exception:
        browser.close()
        raise
    return browser, context

def format_trade_output(text: str) -> str:
    ordered_keys = [
        "Direction",
        "Entry Range",
        "Stop Loss",
        "TP1",
        "TP2",
        "TP3",
        "Probability",
        "Confidence",
        "Confirmation",
        "Invalidation",
        "Market Structure and Liquidity Levels",
    ]
    ordered_reversal_keys = [
        "Direction",
        "Entry Range",
        "Stop Loss",
        "TP1",
        "TP2",
        "TP3",
        "Probability",
        "Confidence",
    ]
    primary_data = {}
    alternative_data = {}
    current_section = "primary"
    current_key = None
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if re.search(r"Alternative Trade|Reversal Trade", stripped, re.IGNORECASE):
            current_section = "alternative"
            current_key = None
            continue
        if re.search(r"Primary Trade Setup", stripped, re.IGNORECASE):
            current_section = "primary"
            current_key = None
            continue
        target_keys = ordered_reversal_keys if current_section == "alternative" else ordered_keys
        target_dict = alternative_data if current_section == "alternative" else primary_data
        matched_key = None
        matched_val = ""
        for key in target_keys:
            pattern = rf"(?i)(?:\d+[\.\)]\s*|\-\s*)?{re.escape(key)}\s*[:\-]?\s*(.*)"
            match = re.match(pattern, stripped)
            if match:
                matched_key = key
                matched_val = match.group(1).strip()
                break
        if matched_key:
            current_key = matched_key
            target_dict[current_key] = matched_val
        elif current_key and current_key in target_dict:
            target_dict[current_key] += "\n  " + stripped
    output_lines = []
    for i, key in enumerate(ordered_keys, 1):
        val = primary_data.get(key, "N/A")
        if "\n" not in val and val != "N/A":
            val = " ".join(val.split())
        output_lines.append(f"{i}. {key}: {val}")
    if alternative_data:
        output_lines.append("")
        output_lines.append("2. Alternative Trades")
        for key in ordered_reversal_keys:
            val = alternative_data.get(key, "N/A")
            if "\n" not in val and val != "N/A":
                val = " ".join(val.split())
            output_lines.append(f"- {key}: {val}")
    return "\n".join(output_lines)

def get_prompt_editor(page):
    selectors = [
        'div.ql-editor[contenteditable="true"]',
        'div[contenteditable="true"][role="textbox"]',
        'rich-textarea div[contenteditable="true"]',
        'textarea[aria-label*="prompt" i], textarea[placeholder*="Gemini" i]',
    ]
    for sel in selectors:
        loc = page.locator(sel).first
        if loc.count() > 0:
            return loc
    return page.locator('div[contenteditable="true"]').last

def get_assistant_messages(page):
    selectors = [
        "model-response .markdown",
        "message-content .markdown",
        'div[data-message-author-role="model"]',
        ".model-response-text",
    ]
    for sel in selectors:
        loc = page.locator(sel)
        if loc.count() > 0:
            return loc
    return page.locator("model-response")

def find_visible_upload_menu_item(page):
    menu_selectors = [
        'gem-menu-item[role="menuitem"][aria-label*="Upload files" i]',
        '[role="menuitem"][aria-label*="Upload files" i]',
        '[role="menuitem"]',
        "button",
    ]
    for sel in menu_selectors:
        loc = page.locator(sel)
        for i in range(loc.count()):
            item = loc.nth(i)
            try:
                if not item.is_visible():
                    continue
                txt = (item.inner_text() or "").strip()
                aria = (item.get_attribute("aria-label") or "").strip()
                if not re.search(r"upload files", f"{txt} {aria}", re.IGNORECASE):
                    continue
                if not item.is_enabled():
                    continue
                if item.get_attribute("aria-disabled") == "true":
                    continue
                return item
            except Exception:
                continue
    return None

def find_visible_plus_button(page):
    candidates = [
        page.locator('button[aria-label="Upload and tools"]'),
        page.locator('button[aria-label*="upload" i]'),
        page.locator('button[aria-label*="add" i]'),
        page.locator('button[aria-label*="plus" i]'),
        page.locator('button:has(mat-icon[fonticon="plus"])'),
        page.locator("button").filter(has_text=re.compile(r"^\s*\+\s*$")),
    ]
    best_btn = None
    best_y = -1
    for loc in candidates:
        for i in range(loc.count()):
            btn = loc.nth(i)
            try:
                if not btn.is_visible() or not btn.is_enabled():
                    continue
                box = btn.bounding_box()
                if box and box["width"] > 0 and box["height"] > 0 and box["y"] > best_y:
                    best_y = box["y"]
                    best_btn = btn
            except Exception:
                continue
    return best_btn

def upload_screenshots(page, editor, files_to_upload: list[str]) -> None:
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    upload_menu_item = find_visible_upload_menu_item(page)
    if upload_menu_item is None:
        plus_btn = find_visible_plus_button(page)
        if plus_btn is not None:
            plus_btn.scroll_into_view_if_needed()
            if plus_btn.get_attribute("aria-expanded") != "true":
                plus_btn.click(timeout=10000)
                page.wait_for_timeout(1000)
        else:
            box = editor.bounding_box()
            if box:
                page.mouse.click(box["x"] - 35, box["y"] + box["height"] / 2)
                page.wait_for_timeout(1000)
    upload_menu_item = None
    for attempt in range(60):
        upload_menu_item = find_visible_upload_menu_item(page)
        if upload_menu_item is not None:
            break
        page.wait_for_timeout(1000)
    if upload_menu_item is None:
        disabled_items = page.locator('[data-test-id="local-images-files-uploader-button"]')
        disabled_status = "not found"
        if disabled_items.count() > 0:
            try:
                disabled_status = str(disabled_items.first.get_attribute("aria-disabled"))
            except Exception:
                pass
        raise RuntimeError(
            "Gemini upload option did not become enabled. "
            f"URL: {page.url}. Upload aria-disabled: {disabled_status}. "
            "Check authentication, account availability, page initialization and upload restrictions."
        )
    upload_menu_item.scroll_into_view_if_needed()
    with page.expect_file_chooser(timeout=20000) as fc_info:
        upload_menu_item.click(timeout=10000)
    fc_info.value.set_files(files_to_upload)
    print(f"Successfully attached {len(files_to_upload)} screenshots.")

def run_gemini_analysis():
    restore_gemini_auth()
    if not SCREENSHOT_DIR.exists():
        raise FileNotFoundError(f"Screenshot folder missing: {SCREENSHOT_DIR}")
    raw_files = [
        f for f in SCREENSHOT_DIR.iterdir()
        if f.is_file() and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    ]
    raw_files.sort(key=lambda p: (TIMEFRAME_ORDER.get(p.name.lower(), 99), p.name.lower()))
    files_to_upload = [str(f.resolve()) for f in raw_files]
    if not files_to_upload:
        raise RuntimeError("No screenshot files found to upload.")
    with sync_playwright() as p:
        browser, context = create_gemini_context(p)
        page = context.new_page()
        try:
            page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(5000)
            if "accounts.google.com" in page.url.lower():
                raise RuntimeError("Gemini authentication expired or Google requires login. Export fresh authentication.")
            print("Gemini page loaded successfully.")
            editor = get_prompt_editor(page)
            editor.wait_for(state="visible", timeout=30000)
            editor.click()
            page.keyboard.type(SKILL_TAG, delay=40)
            page.wait_for_timeout(1200)
            skill_option = page.locator(
                '[role="option"], [role="listbox"] button, mat-option, gem-menu-item'
            ).filter(
                has_text=re.compile(r"zecusdt-multi-timeframe-analyst", re.IGNORECASE)
            ).first
            if skill_option.count() > 0 and skill_option.is_visible() and skill_option.is_enabled():
                skill_option.click()
                page.wait_for_timeout(600)
            else:
                page.keyboard.press("Enter")
                page.wait_for_timeout(600)
            print("Gemini skill attachment completed.")
            upload_screenshots(page, editor, files_to_upload)
            page.wait_for_timeout(5000)
            old_response_text = ""
            msgs = get_assistant_messages(page)
            if msgs.count() > 0:
                old_response_text = msgs.last.inner_text().strip()
            send_btn = page.locator('button[aria-label="Send message"]').last
            for _ in range(30):
                if send_btn.count() > 0 and send_btn.is_enabled():
                    break
                page.wait_for_timeout(500)
            if send_btn.count() > 0 and send_btn.is_enabled():
                send_btn.click()
            else:
                editor.click()
                page.keyboard.press("Enter")
            print("Message sent. Waiting for Gemini response...")
            start_time = time.time()
            new_response_text = ""
            last_text = ""
            stable_count = 0
            while time.time() - start_time < 120:
                msgs = get_assistant_messages(page)
                if msgs.count() > 0:
                    current_text = msgs.last.inner_text().strip()
                    if current_text and current_text != old_response_text:
                        if current_text == last_text:
                            stable_count += 1
                            if stable_count >= 3:
                                new_response_text = current_text
                                break
                        else:
                            stable_count = 0
                            last_text = current_text
                time.sleep(1)
            if not new_response_text:
                raise RuntimeError("Timed out waiting for Gemini response.")
            formatted_response = format_trade_output(new_response_text)
            print("\n" + "=" * 50)
            print("GEMINI TRADE ANALYSIS")
            print("=" * 50)
            print(formatted_response)
            print("=" * 50)
            m3_gh.send_telegram_signal(formatted_response)
            print("Telegram signal sent successfully.")
        except Exception:
            ERROR_DIR.mkdir(parents=True, exist_ok=True)
            try:
                screenshot_path = ERROR_DIR / "error_gemini_upload.png"
                page.screenshot(path=str(screenshot_path), full_page=True)
                print(f"Saved debug screenshot: {screenshot_path}")
                print("Failed page URL:", page.url)
            except Exception:
                pass
            raise
        finally:
            try:
                context.close()
            finally:
                browser.close()

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-auth", action="store_true")
    args = parser.parse_args()
    if args.export_auth:
        export_gemini_auth()
    else:
        run_gemini_analysis()
