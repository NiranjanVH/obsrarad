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
DEVICE_SCALE_FACTOR = 2


def restore_coinglass_auth() -> None:
    secret_b64 = os.getenv("COINGLASS_AUTH_BASE64", "").strip()
    if secret_b64:
        AUTH_FILE.write_bytes(base64.b64decode(secret_b64))
        print("Restored coinglass_auth.json from COINGLASS_AUTH_BASE64.")


async def collapse_side_panel(page) -> None:
    for _ in range(3):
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
        await page.wait_for_timeout(500)
        if collapsed:
            break


async def select_timeframe(page, tf: str) -> bool:
    btn = page.get_by_role("button", name=tf, exact=True)
    if await btn.count() > 0 and await btn.first.is_visible():
        await btn.first.click()
        await page.wait_for_timeout(3500)
        return True

    clicked = await page.evaluate(
        """(targetTf) => {
            const xpath = `//button[normalize-space()='${targetTf}'] | //div[normalize-space()='${targetTf}']`;
            const el = document.evaluate(xpath, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
            if (el) { el.click(); return true; }
            return false;
        }""",
        tf,
    )
    if clicked:
        await page.wait_for_timeout(3500)
        return True

    print(f"[!] Could not select timeframe {tf}")
    return False


async def pan_chart_left(page) -> None:
    await page.mouse.move(850, 420, steps=5)
    await page.mouse.down()
    await page.mouse.move(1450, 420, steps=20)
    await page.mouse.up()
    await page.wait_for_timeout(800)


async def refresh_chart(page) -> None:
    await page.mouse.move(1000, 574, steps=5)

    for _ in range(15):
        await page.mouse.wheel(0, 60)
        await page.wait_for_timeout(50)

    await page.wait_for_timeout(1500)

    for _ in range(15):
        await page.mouse.wheel(0, -60)
        await page.wait_for_timeout(30)

    await pan_chart_left(page)

    await page.mouse.move(0, 0, steps=3)
    await page.wait_for_timeout(1000)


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
                f"--force-device-scale-factor={DEVICE_SCALE_FACTOR}",
                "--high-dpi-support=1",
                "--font-render-hinting=none",
            ],
        )
        context = await browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=DEVICE_SCALE_FACTOR,
            storage_state=str(AUTH_FILE) if AUTH_FILE.exists() else None,
        )
        page = await context.new_page()
        await page.goto(URL, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(10000)

        await collapse_side_panel(page)

        for tf in TIMEFRAMES:
            print(f"Capturing timeframe: {tf}")
            await select_timeframe(page, tf)
            await collapse_side_panel(page)
            await refresh_chart(page)
            await collapse_side_panel(page)
            out_path = SCREENSHOT_DIR / f"{tf}.png"
            await page.screenshot(path=str(out_path), full_page=False, scale="device")
            print(f"Saved {out_path}")

        await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(run_capture())
