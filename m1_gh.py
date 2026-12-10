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

# Tune wheel steps per timeframe to match the zoom level in image_19103d.jpg.
# Positive deltaY zooms out (shows more history), negative zooms in (closer candles).
TF_ZOOM_CONFIG = {
    "5m":  {"wheel_steps": 0,  "delta_y": -80, "pan_dx": 0},
    "15m": {"wheel_steps": 2,  "delta_y": -80, "pan_dx": 0},
    "30m": {"wheel_steps": 4,  "delta_y": -80, "pan_dx": 0},
    "1H":  {"wheel_steps": 6,  "delta_y": -80, "pan_dx": 0},
    "4H":  {"wheel_steps": 8,  "delta_y": -80, "pan_dx": 0},
    "1D":  {"wheel_steps": 10, "delta_y": -80, "pan_dx": 0},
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


async def wait_for_timeframe_applied(page, tf: str, timeout_ms: int = 8000) -> bool:
    """Wait until the chart header/watermark reflects the requested timeframe."""
    target_tokens = {tf.lower()}
    if tf.endswith("H") and tf[:-1].isdigit():
        target_tokens.add(f"{tf[:-1].lower()}h")
    elif tf.endswith("m") and tf[:-1].isdigit():
        target_tokens.add(tf.lower())

    elapsed = 0
    step = 250
    while elapsed < timeout_ms:
        matched = await page.evaluate(
            """(tokens) => {
                const bodyText = (document.body.innerText || "").toLowerCase();
                return tokens.some(t => bodyText.includes(`btcusdt · ${t}`) || bodyText.includes(`btcusdt ${t}`));
            }""",
            list(target_tokens),
        )
        if matched:
            await page.wait_for_timeout(1200)
            return True
        await page.wait_for_timeout(step)
        elapsed += step

    await page.wait_for_timeout(1500)
    return False


async def select_timeframe(page, tf: str) -> bool:
    # CoinGlass top bar typically displays lowercase "1h", "4h", "1d", "5m", "15m", "30m"
    variants = [tf]
    if tf.endswith("H") and len(tf) > 1 and tf[:-1].isdigit():
        variants.insert(0, f"{tf[:-1]}h")
    elif tf.endswith("D") and len(tf) > 1 and tf[:-1].isdigit():
        variants.insert(0, f"{tf[:-1]}d")

    for cand in variants:
        clicked = await page.evaluate(
            """(target) => {
                const want = target.trim().toLowerCase();
                const nodes = Array.from(document.querySelectorAll("button, div, span, a"));
                for (const el of nodes) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0 || rect.top > 150) continue;
                    // Avoid matching the entire top toolbar container
                    if (rect.width > 120 || rect.height > 60) continue;
                    const ownText = Array.from(el.childNodes)
                        .filter(n => n.nodeType === Node.TEXT_NODE)
                        .map(n => n.textContent.trim().toLowerCase())
                        .join(" ");
                    const txt = (ownText || (el.innerText || "").trim().toLowerCase());
                    if (txt === want) {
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

    print(f"[!] Could not select timeframe {tf}")
    return False


async def reset_and_frame_chart(page, tf: str) -> None:
    cfg = TF_ZOOM_CONFIG.get(tf, {"wheel_steps": 0, "delta_y": -80, "pan_dx": 0})
    chart_x, chart_y = 1100, 360

    await page.mouse.move(chart_x, chart_y, steps=3)

    # Reset chart scale/position via double-click + TradingView/Legend reset shortcut (Alt+R)
    await page.mouse.dblclick(chart_x, chart_y)
    await page.wait_for_timeout(200)
    await page.keyboard.press("Alt+r")
    await page.wait_for_timeout(500)

    steps = cfg["wheel_steps"]
    delta_y = cfg["delta_y"]
    for _ in range(steps):
        await page.mouse.wheel(0, delta_y)
        await page.wait_for_timeout(35)

    pan_dx = cfg["pan_dx"]
    if pan_dx != 0:
        await page.mouse.move(chart_x, chart_y, steps=3)
        await page.mouse.down()
        await page.mouse.move(chart_x + pan_dx, chart_y, steps=6)
        await page.mouse.up()
        await page.wait_for_timeout(250)

    # Move cursor away so crosshair/hover tooltips don't clutter the screenshot
    await page.mouse.move(10, 10, steps=2)
    await page.wait_for_timeout(600)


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
            await reset_and_frame_chart(page, tf)
            await collapse_side_panel(page)

            out_path = SCREENSHOT_DIR / f"{tf}.png"
            await page.screenshot(path=str(out_path), full_page=False)
            print(f"Saved {out_path}")

        await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(run_capture())
