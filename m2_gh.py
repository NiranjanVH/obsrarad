import base64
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


def restore_gemini_auth() -> None:
    secret_b64 = os.getenv("GEMINI_AUTH_BASE64", "").strip()
    if secret_b64:
        AUTH_FILE.write_bytes(base64.b64decode(secret_b64))
        print("Restored gemini_auth.json from GEMINI_AUTH_BASE64.")


def format_trade_output(text: str) -> str:
    """Parses and formats direct and alternative trades from the model output."""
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
    """Finds the Gemini rich-text / textarea input box."""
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


def close_image_viewer_if_open(page):
    """Closes the fullscreen image preview modal if it opened."""
    back_btns = page.locator('button[aria-label*="back" i], button[aria-label*="close" i]')
    for i in range(back_btns.count()):
        btn = back_btns.nth(i)
        try:
            box = btn.bounding_box()
            if btn.is_visible() and box and box["y"] < 100 and box["x"] < 150:
                btn.click()
                page.wait_for_timeout(600)
                return
        except Exception:
            continue


def get_assistant_messages(page):
    """Finds rendered assistant response containers in Gemini."""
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


def find_bottom_plus_button(page):
    """Finds the visible '+' / 'Upload and tools' button in the composer."""
    candidates = [
        page.locator('button[aria-label="Upload and tools"]'),
        page.locator('button[aria-label*="upload" i]'),
        page.locator('button[aria-label*="add" i]'),
        page.locator('button:has(mat-icon[fonticon="plus"])'),
        page.locator("button").filter(has_text=re.compile(r"^\s*\+\s*$")),
    ]

    best_btn = None
    best_y = -1

    for loc in candidates:
        for i in range(loc.count()):
            btn = loc.nth(i)
            try:
                if btn.is_visible():
                    box = btn.bounding_box()
                    if box and box["width"] > 0 and box["height"] > 0 and box["y"] > best_y:
                        best_y = box["y"]
                        best_btn = btn
            except Exception:
                continue

    return best_btn


def upload_screenshots(page, editor, files_to_upload: list[str]) -> None:
    """Opens '+' menu if needed, clicks 'Upload files', and attaches all files."""
    close_image_viewer_if_open(page)

    menu_selectors = [
        'gem-menu-item[role="menuitem"][aria-label*="Upload files" i]',
        '[role="menuitem"][aria-label*="Upload files" i]',
    ]

    def get_visible_upload_item():
        for sel in menu_selectors:
            loc = page.locator(sel)
            for i in range(loc.count()):
                item = loc.nth(i)
                try:
                    if item.is_visible():
                        return item
                except Exception:
                    continue
        return None

    target_item = get_visible_upload_item()

    if target_item is None:
        plus_btn = find_bottom_plus_button(page)
        if plus_btn is not None:
            plus_btn.scroll_into_view_if_needed()
            if plus_btn.get_attribute("aria-expanded") != "true":
                plus_btn.click()
                page.wait_for_timeout(800)
        else:
            box = editor.bounding_box()
            if box:
                page.mouse.click(box["x"] - 35, box["y"] + box["height"] / 2)
                page.wait_for_timeout(800)

        for _ in range(20):
            target_item = get_visible_upload_item()
            if target_item is not None:
                break
            page.wait_for_timeout(500)

    if target_item is not None:
        with page.expect_file_chooser(timeout=15000) as fc_info:
            target_item.click()
        fc_info.value.set_files(files_to_upload)
        return

    # Fallback if menu item didn't expose role="menuitem": click file input directly
    file_inputs = page.locator('input[type="file"]')
    if file_inputs.count() > 0:
        file_inputs.first.set_input_files(files_to_upload)
        return

    raise RuntimeError("Could not find a visible 'Upload files' menu item or file input.")


def run_gemini_analysis() -> None:
    restore_gemini_auth()

    if not SCREENSHOT_DIR.exists():
        raise FileNotFoundError(f"Screenshot folder missing: {SCREENSHOT_DIR}")

    raw_files = [
        f
        for f in SCREENSHOT_DIR.iterdir()
        if f.is_file() and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    ]
    raw_files.sort(key=lambda p: (TIMEFRAME_ORDER.get(p.name.lower(), 99), p.name.lower()))
    files_to_upload = [str(f.resolve()) for f in raw_files]

    if not files_to_upload:
        raise RuntimeError("No screenshot files found to upload.")

    print("Files selected for upload:")
    for fp in files_to_upload:
        print(f"  - {fp}")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
            ],
            ignore_default_args=["--enable-automation"],
        )
        context = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            storage_state=str(AUTH_FILE) if AUTH_FILE.exists() else None,
        )
        page = context.new_page()

        try:
            page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(3000)
            close_image_viewer_if_open(page)

            editor = get_prompt_editor(page)
            editor.wait_for(state="visible", timeout=30000)

            # Attach skill first
            editor.click()
            page.keyboard.type(SKILL_TAG, delay=40)
            page.wait_for_timeout(1200)

            skill_option = page.locator(
                '[role="option"], [role="listbox"] button, mat-option, gem-menu-item'
            ).filter(has_text=re.compile(r"zecusdt-multi-timeframe-analyst", re.IGNORECASE)).first

            if skill_option.count() > 0 and skill_option.is_visible():
                skill_option.click()
                page.wait_for_timeout(600)
            else:
                page.keyboard.press("Enter")
                page.wait_for_timeout(600)

            close_image_viewer_if_open(page)

            # Upload all screenshots
            upload_screenshots(page, editor, files_to_upload)
            print(f"Uploaded {len(files_to_upload)} files.")
            page.wait_for_timeout(5000)

            old_response_text = ""
            try:
                msgs = get_assistant_messages(page)
                if msgs.count() > 0:
                    old_response_text = msgs.last.inner_text().strip()
            except Exception:
                pass

            send_btn = page.locator('button[aria-label="Send message"]').last
            for _ in range(15):
                if send_btn.count() > 0 and send_btn.is_enabled():
                    break
                page.wait_for_timeout(500)

            if send_btn.count() > 0 and send_btn.is_enabled():
                send_btn.click()
            else:
                editor = get_prompt_editor(page)
                editor.click()
                page.keyboard.press("Enter")

            print("Waiting for new Gemini response to generate...")
            start_time = time.time()
            new_response_text = ""
            last_text = ""
            stable_count = 0

            while time.time() - start_time < 120:
                try:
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
                except Exception:
                    pass
                time.sleep(1)

            if not new_response_text:
                raise RuntimeError("Timed out waiting for Gemini response.")

            formatted_response = format_trade_output(new_response_text)
            print("\n" + "=" * 40)
            print("NEW GEMINI RESPONSE OUTPUT:")
            print("=" * 40)
            print(formatted_response)
            print("=" * 40 + "\n")

            m3_gh.send_telegram_signal(formatted_response)
        except Exception:
            try:
                page.screenshot(path="error_gemini_upload.png", full_page=True)
                print("Saved debug screenshot: error_gemini_upload.png")
            except Exception:
                pass
            raise
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    run_gemini_analysis()
