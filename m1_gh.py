import asyncio
import base64
import os
from pathlib import Path
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

URL = "https://legend.coinglass.com/chart/2kvE647a"
TIMEFRAMES = ["5m", "15m", "30m", "1H", "4H", "1D"]
SCREENSHOT_DIR = Path("screenshot")
AUTH_FILE = Path("coinglass_auth.json")
VIEWPORT = {"width": 2400, "height": 1148}

# Gentle per-timeframe zoom config:
# - delta_y > 0 zooms OUT slightly; delta_y < 0 zooms IN slightly
# - Adjust wheel_steps by +/- 1 per timeframe once you inspect the output
TF_ZOOM_CONFIG = {
    "5m":  {"wheel_steps": 0, "delta_y": 60, "pan_dx": 0},
    "15m": {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
    "30m": {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
    "1H":  {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
    "4H":  {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
    "1D":  {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
}


def restore_coinglass_auth() -> None:
    secret_b64 = os.getenv("COINGLASS_AUTH_BASE64", "").strip()
    if secret_b64:
        AUTH_FILE.write_bytes(base64.b64decode(secret_b64))
        print("Restored coinglass_auth.json from COINGLASS_AUTH_BASE64.")


async def collapse_side_panel(page) -> None:
    for _ in range(2):
        collapsed = await page.evaluate(
            """() => {
                const sep = document.querySelector("[data-dock='side'] [role='separator']");
                if (sep && Number(sep.getAttribute("aria-valuenow")) <= 10) {
                    return true;
                }
                const btn = document.querySelector("button.DockArea_collapse__zY9uj, button[aria-label='Collapse'], button[title='Collapse']");
                if (btn) {
                    btn.click();
                    return false;
                }
                const dock = document.querySelector("[data-dock='side']");
                if (dock && dock.offsetWidth > 10) {
                    dock.style.display = "none";
                }
                return true;
            }"""
        )
        await page.wait_for_timeout(250)
        if collapsed:
            break


async def wait_for_timeframe_applied(page, tf: str, timeout_ms: int = 12000) -> bool:
    tokens = [tf.lower()]
    if tf.endswith("H") and tf[:-1].isdigit():
        tokens.append(f"{tf[:-1].lower()}h")
    elif tf.endswith("D") and tf[:-1].isdigit():
        tokens.append(f"{tf[:-1].lower()}d")

    elapsed = 0
    step = 250
    while elapsed < timeout_ms:
        matched = await page.evaluate(
            """(toks) => {
                const txt = (document.body.innerText || "").toLowerCase();
                return toks.some(t =>
                    txt.includes(`btcusdt · ${t}`) ||
                    txt.includes(`btcusdt ${t}`) ||
                    txt.includes(`${t} · binance`)
                );
            }""",
            tokens,
        )
        if matched:
            await page.wait_for_timeout(1800)
            return True
        await page.wait_for_timeout(step)
        elapsed += step

    await page.wait_for_timeout(2000)
    return False


async def select_timeframe(page, tf: str) -> bool:
    candidates = [tf.lower()]
    if tf.endswith("H") and len(tf) > 1 and tf[:-1].isdigit():
        candidates.insert(0, f"{tf[:-1].lower()}h")
    elif tf.endswith("D") and len(tf) > 1 and tf[:-1].isdigit():
        candidates.insert(0, f"{tf[:-1].lower()}d")

    for cand in candidates:
        clicked = await page.evaluate(
            """(want) => {
                const nodes = Array.from(document.querySelectorAll("button, div, span, a"));
                for (const el of nodes) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0 || rect.top > 150) continue;
                    if (rect.width > 110 || rect.height > 55) continue;
                    const directText = Array.from(el.childNodes)
                        .filter(n => n.nodeType === Node.TEXT_NODE)
                        .map(n => (n.textContent || "").trim().toLowerCase())
                        .join(" ")
                        .trim();
                    const fullText = ((el.innerText || el.textContent || "").trim()).toLowerCase();
                    const label = directText || fullText;
                    if (label === want) {
                        el.click();
                        return true;
                    }
                }
                return false;
            }""",
            cand,
        )
        if clicked:
            await wait_for_timeframe_applied(page, tf)
            return True

    # Fallback locator in the top toolbar
    loc = page.locator("button, div, span").filter(has_text=f"^{tf}$").first
    if await loc.count() > 0:
        await loc.click(force=True)
        await wait_for_timeframe_applied(page, tf)
        return True

    print(f"[!] Could not select timeframe {tf}")
    return False


async def zoom_timeframe(page, tf: str) -> None:
    cfg = TF_ZOOM_CONFIG.get(tf, {"wheel_steps": 0, "delta_y": 60, "pan_dx": 0})
    chart_x, chart_y = 1100, 260
    await page.mouse.move(chart_x, chart_y, steps=3)

    steps = cfg["wheel_steps"]
    delta_y = cfg["delta_y"]
    for _ in range(steps):
        await page.mouse.wheel(0, delta_y)
        await page.wait_for_timeout(45)

    pan_dx = cfg["pan_dx"]
    if pan_dx != 0:
        await page.mouse.move(chart_x, chart_y, steps=3)
        await page.mouse.down()
        await page.mouse.move(chart_x + pan_dx, chart_y, steps=6)
        await page.mouse.up()
        await page.wait_for_timeout(250)

    await page.mouse.move(10, 10, steps=2)
    await page.wait_for_timeout(900)


async def run_capture() -> None:
    restore_coinglass_auth()
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
                "--font-render-hinting=none",
            ],
        )
        context = await browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=1,
            storage_state=str(AUTH_FILE) if AUTH_FILE.exists() else None,
        )
        page = await context.new_page()
        await page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(6000)

        await collapse_side_panel(page)

        for tf in TIMEFRAMES:
            print(f"Capturing timeframe: {tf}")
            await select_timeframe(page, tf)
            await collapse_side_panel(page)
            await zoom_timeframe(page, tf)
            await collapse_side_panel(page)

            out_path = SCREENSHOT_DIR / f"{tf}.png"
            await page.screenshot(path=str(out_path), full_page=False)
            print(f"Saved {out_path}")

        await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(run_capture())import asyncio
import base64
import os
from pathlib import Path
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

URL = "https://legend.coinglass.com/chart/2kvE647a"
TIMEFRAMES = ["5m", "15m", "30m", "1H", "4H", "1D"]
SCREENSHOT_DIR = Path("screenshot")
AUTH_FILE = Path("coinglass_auth.json")
VIEWPORT = {"width": 2400, "height": 1148}

# Gentle per-timeframe zoom config:
# - delta_y > 0 zooms OUT slightly; delta_y < 0 zooms IN slightly
# - Adjust wheel_steps by +/- 1 per timeframe once you inspect the output
TF_ZOOM_CONFIG = {
    "5m":  {"wheel_steps": 0, "delta_y": 60, "pan_dx": 0},
    "15m": {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
    "30m": {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
    "1H":  {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
    "4H":  {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
    "1D":  {"wheel_steps": 1, "delta_y": 60, "pan_dx": 0},
}


def restore_coinglass_auth() -> None:
    secret_b64 = os.getenv("COINGLASS_AUTH_BASE64", "").strip()
    if secret_b64:
        AUTH_FILE.write_bytes(base64.b64decode(secret_b64))
        print("Restored coinglass_auth.json from COINGLASS_AUTH_BASE64.")


async def collapse_side_panel(page) -> None:
    for _ in range(2):
        collapsed = await page.evaluate(
            """() => {
                const sep = document.querySelector("[data-dock='side'] [role='separator']");
                if (sep && Number(sep.getAttribute("aria-valuenow")) <= 10) {
                    return true;
                }
                const btn = document.querySelector("button.DockArea_collapse__zY9uj, button[aria-label='Collapse'], button[title='Collapse']");
                if (btn) {
                    btn.click();
                    return false;
                }
                const dock = document.querySelector("[data-dock='side']");
                if (dock && dock.offsetWidth > 10) {
                    dock.style.display = "none";
                }
                return true;
            }"""
        )
        await page.wait_for_timeout(250)
        if collapsed:
            break


async def wait_for_timeframe_applied(page, tf: str, timeout_ms: int = 12000) -> bool:
    tokens = [tf.lower()]
    if tf.endswith("H") and tf[:-1].isdigit():
        tokens.append(f"{tf[:-1].lower()}h")
    elif tf.endswith("D") and tf[:-1].isdigit():
        tokens.append(f"{tf[:-1].lower()}d")

    elapsed = 0
    step = 250
    while elapsed < timeout_ms:
        matched = await page.evaluate(
            """(toks) => {
                const txt = (document.body.innerText || "").toLowerCase();
                return toks.some(t =>
                    txt.includes(`btcusdt · ${t}`) ||
                    txt.includes(`btcusdt ${t}`) ||
                    txt.includes(`${t} · binance`)
                );
            }""",
            tokens,
        )
        if matched:
            await page.wait_for_timeout(1800)
            return True
        await page.wait_for_timeout(step)
        elapsed += step

    await page.wait_for_timeout(2000)
    return False


async def select_timeframe(page, tf: str) -> bool:
    candidates = [tf.lower()]
    if tf.endswith("H") and len(tf) > 1 and tf[:-1].isdigit():
        candidates.insert(0, f"{tf[:-1].lower()}h")
    elif tf.endswith("D") and len(tf) > 1 and tf[:-1].isdigit():
        candidates.insert(0, f"{tf[:-1].lower()}d")

    for cand in candidates:
        clicked = await page.evaluate(
            """(want) => {
                const nodes = Array.from(document.querySelectorAll("button, div, span, a"));
                for (const el of nodes) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0 || rect.top > 150) continue;
                    if (rect.width > 110 || rect.height > 55) continue;
                    const directText = Array.from(el.childNodes)
                        .filter(n => n.nodeType === Node.TEXT_NODE)
                        .map(n => (n.textContent || "").trim().toLowerCase())
                        .join(" ")
                        .trim();
                    const fullText = ((el.innerText || el.textContent || "").trim()).toLowerCase();
                    const label = directText || fullText;
                    if (label === want) {
                        el.click();
                        return true;
                    }
                }
                return false;
            }""",
            cand,
        )
        if clicked:
            await wait_for_timeframe_applied(page, tf)
            return True

    # Fallback locator in the top toolbar
    loc = page.locator("button, div, span").filter(has_text=f"^{tf}$").first
    if await loc.count() > 0:
        await loc.click(force=True)
        await wait_for_timeframe_applied(page, tf)
        return True

    print(f"[!] Could not select timeframe {tf}")
    return False


async def zoom_timeframe(page, tf: str) -> None:
    cfg = TF_ZOOM_CONFIG.get(tf, {"wheel_steps": 0, "delta_y": 60, "pan_dx": 0})
    chart_x, chart_y = 1100, 260
    await page.mouse.move(chart_x, chart_y, steps=3)

    steps = cfg["wheel_steps"]
    delta_y = cfg["delta_y"]
    for _ in range(steps):
        await page.mouse.wheel(0, delta_y)
        await page.wait_for_timeout(45)

    pan_dx = cfg["pan_dx"]
    if pan_dx != 0:
        await page.mouse.move(chart_x, chart_y, steps=3)
        await page.mouse.down()
        await page.mouse.move(chart_x + pan_dx, chart_y, steps=6)
        await page.mouse.up()
        await page.wait_for_timeout(250)

    await page.mouse.move(10, 10, steps=2)
    await page.wait_for_timeout(900)


async def run_capture() -> None:
    restore_coinglass_auth()
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
                "--font-render-hinting=none",
            ],
        )
        context = await browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=1,
            storage_state=str(AUTH_FILE) if AUTH_FILE.exists() else None,
        )
        page = await context.new_page()
        await page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(6000)

        await collapse_side_panel(page)

        for tf in TIMEFRAMES:
            print(f"Capturing timeframe: {tf}")
            await select_timeframe(page, tf)
            await collapse_side_panel(page)
            await zoom_timeframe(page, tf)
            await collapse_side_panel(page)

            out_path = SCREENSHOT_DIR / f"{tf}.png"
            await page.screenshot(path=str(out_path), full_page=False)
            print(f"Saved {out_path}")

        await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(run_capture())
