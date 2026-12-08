import base64
import os
import random
import re
import time
from pathlib import Path
from playwright.sync_api import sync_playwright
import m3_gh

try:
    from playwright_stealth import stealth_sync
except ImportError:
    stealth_sync = None

TIMEFRAME_ORDER = {
    "15m.png": 1,
    "30m.png": 2,
    "1h.png": 3,
    "4h.png": 4,
    "1d.png": 5,
}
TARGET_URL = "https://gemini.google.com/app/18c1ee76d6206eea"
SKILL_TAG = "@btcusdt-multi-timeframe-analyst"
AUTH_FILE = Path("gemini_auth.json")
SCREENSHOT_DIR = Path("screenshot")

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]

STEALTH_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', {
    get: () => undefined,
});
Object.defineProperty(navigator, 'languages', {
    get: () => ['en-US', 'en'],
});
Object.defineProperty(navigator, 'plugins', {
    get: () => [1, 2, 3, 4, 5],
});
window.chrome = window.chrome || {
    runtime: {},
    loadTimes: function() {},
    csi: function() {},
    app: {},
};
const originalQuery = window.navigator.permissions.query;
window.navigator.permissions.query = (parameters) => (
    parameters.name === 'notifications'
        ? Promise.resolve({ state: Notification.permission })
        : originalQuery(parameters)
);
"""


def human_sleep(min_sec: float = 0.25, max_sec: float = 0.85) -> None:
    time.sleep(random.uniform(min_sec, max_sec))


def human_click(page, locator) -> None:
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    if box and box["width"] > 0 and box["height"] > 0:
        target_x = box["x"] + box["width"] * random.uniform(0.25, 0.75)
        target_y = box["y"] + box["height"] * random.uniform(0.25, 0.75)
        page.mouse.move(target_x, target_y, steps=random.randint(6, 14))
        human_sleep(0.08, 0.22)
    locator.click()


def restore_gemini_auth() -> None:
    secret_b64 = os.getenv("GEMINI_AUTH_BASE64", "").strip()
    if secret_b64:
        AUTH_FILE.write_bytes(base64.b64decode(secret_b64))
        print("Restored gemini_auth.json from GEMINI_AUTH_BASE64.")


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
                if item.is_visible():
                    txt = (item.inner_text() or "").strip()
                    aria = (item.get_attribute("aria-label") or "").strip()
                    if re.search(r"upload files", f"{txt} {aria}", re.IGNORECASE):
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
                if btn.is_visible():
                    box = btn.bounding_box()
                    if box and box["width"] > 0 and box["height"] > 0 and box["y"] > best_y:
                        best_y = box["y"]
                        best_btn = btn
            except Exception:
                continue

    return best_btn


def upload_screenshots(page, editor, files_to_upload: list[str]) -> None:
    page.keyboard.press("Escape")
    page.wait_for_timeout(random.randint(250, 420))

    upload_menu_item = find_visible_upload_menu_item(page)

    if upload_menu_item is None:
        plus_btn = find_visible_plus_button(page)
        if plus_btn is not None:
            plus_btn.scroll_into_view_if_needed()
            if plus_btn.get_attribute("aria-expanded") != "true":
                human_click(page, plus_btn)
                page.wait_for_timeout(random.randint(650, 1050))
        else:
            box = editor.bounding_box()
            if box:
                page.mouse.move(box["x"] - 35, box["y"] + box["height"] / 2, steps=8)
                page.mouse.click(box["x"] - 35, box["y"] + box["height"] / 2)
                page.wait_for_timeout(random.randint(650, 1050))

        for _ in range(20):
            upload_menu_item = find_visible_upload_menu_item(page)
            if upload_menu_item is not None:
                break
            page.wait_for_timeout(random.randint(420, 620))

    if upload_menu_item is None:
        raise RuntimeError("Could not find a visible 'Upload files' menu item.")

    with page.expect_file_chooser(timeout=15000) as fc_info:
        human_click(page, upload_menu_item)
    fc_info.value.set_files(files_to_upload)


def run_gemini_analysis() -> None:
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
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
                "--disable-features=IsolateOrigins,site-per-process",
                "--lang=en-US,en",
            ],
        )
        context = browser.new_context(
            viewport={
                "width": random.randint(1560, 1680),
                "height": random.randint(960, 1050),
            },
            user_agent=random.choice(USER_AGENTS),
            locale="en-US",
            timezone_id="Asia/Kolkata",
            storage_state=str(AUTH_FILE) if AUTH_FILE.exists() else None,
        )
        context.add_init_script(STEALTH_INIT_SCRIPT)
        page = context.new_page()
        if stealth_sync is not None:
            stealth_sync(page)

        try:
            page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(random.randint(2600, 3800))

            editor = get_prompt_editor(page)
            editor.wait_for(state="visible", timeout=30000)

            # Attach skill
            human_click(page, editor)
            for ch in SKILL_TAG:
                page.keyboard.type(ch, delay=random.randint(25, 65))
                if random.random() < 0.08:
                    human_sleep(0.05, 0.14)
            page.wait_for_timeout(random.randint(1050, 1550))
            skill_option = page.locator(
                '[role="option"], [role="listbox"] button, mat-option, gem-menu-item'
            ).filter(has_text=re.compile(r"btcusdt-multi-timeframe-analyst", re.IGNORECASE)).first
            if skill_option.count() > 0 and skill_option.is_visible():
                human_click(page, skill_option)
                page.wait_for_timeout(random.randint(500, 800))
            else:
                page.keyboard.press("Enter")
                page.wait_for_timeout(random.randint(500, 800))

            # Upload screenshots
            upload_screenshots(page, editor, files_to_upload)
            page.wait_for_timeout(random.randint(4600, 5800))

            old_response_text = ""
            msgs = get_assistant_messages(page)
            if msgs.count() > 0:
                old_response_text = msgs.last.inner_text().strip()

            send_btn = page.locator('button[aria-label="Send message"]').last
            for _ in range(15):
                if send_btn.count() > 0 and send_btn.is_enabled():
                    break
                page.wait_for_timeout(random.randint(420, 620))

            if send_btn.count() > 0 and send_btn.is_enabled():
                human_click(page, send_btn)
            else:
                human_click(page, editor)
                page.keyboard.press("Enter")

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
            print(formatted_response)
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
