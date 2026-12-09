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


async def select_timeframe(page, tf: str) -> bool:
    candidates = [tf]
    if tf.endswith("H") and len(tf) > 1 and tf[:-1].isdigit():
        num = tf[:-1]
        candidates.extend([f"{num}h", f"{int(num) * 60}"])
    elif tf.endswith("m") and tf[:-1].isdigit():
        candidates.append(tf[:-1])

    for cand in candidates:
        btn = page.get_by_role("button", name=cand, exact=False)
        count = await btn.count()
        for i in range(count):
            el = btn.nth(i)
            if await el.is_visible():
                txt = ((await el.inner_text()) or "").strip().lower()
                if txt == cand.lower():
                    await el.click()
                    await page.wait_for_timeout(1500)
                    return True

    clicked = await page.evaluate(
        """(cands) => {
            const lowerCands = cands.map(c => c.toLowerCase());
            const nodes = Array.from(document.querySelectorAll("button, div, span, a"));
            for (const el of nodes) {
                const rect = el.getBoundingClientRect();
                if (rect.width === 0 || rect.height === 0 || rect.top > 160) continue;
                const txt = (el.textContent || "").trim().toLowerCase();
                if (lowerCands.includes(txt) && el.children.length <= 1) {
                    el.click();
                    return true;
                }
            }
            return false;
        }""",
        candidates,
    )
    if clicked:
        await page.wait_for_timeout(1500)
        return True

    print(f"[!] Could not select timeframe {tf}")
    return False


async def pan_chart_left(page) -> None:
    await page.mouse.move(950, 380, steps=3)
    await page.mouse.down()
    await page.mouse.move(1300, 380, steps=6)
    await page.mouse.up()
    await page.wait_for_timeout(300)


async def refresh_chart(page) -> None:
    await page.mouse.move(1100, 380, steps=3)

    for _ in range(10):
        await page.mouse.wheel(0, 80)
        await page.wait_for_timeout(25)

    await page.wait_for_timeout(600)

    for _ in range(6):
        await page.mouse.wheel(0, -80)
        await page.wait_for_timeout(20)

    await pan_chart_left(page)

    await page.mouse.move(0, 0, steps=2)
    await page.wait_for_timeout(300)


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
            await refresh_chart(page)
            await collapse_side_panel(page)
            out_path = SCREENSHOT_DIR / f"{tf}.png"
            await page.screenshot(path=str(out_path), full_page=False)
            print(f"Saved {out_path}")

        await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(run_capture())
