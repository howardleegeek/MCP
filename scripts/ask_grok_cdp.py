#!/usr/bin/env python3
import asyncio
import datetime as _dt
from pathlib import Path
from playwright.async_api import async_playwright

DEBUG_DIR = Path.home() / '.twitter-poster'
DEBUG_DIR.mkdir(parents=True, exist_ok=True)

def ts():
    return _dt.datetime.now().strftime('%Y%m%d-%H%M%S')

PROMPT = "You are @puffy_ai's CMO. How do you do engagement farming?"

async def main():
    endpoint = 'http://127.0.0.1:9224'
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(endpoint)
        ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        page.set_default_timeout(25000)

        # Try a couple of known Grok entry URLs.
        urls = [
            'https://x.com/i/grok',
            'https://x.com/grok',
            'https://x.com/home',
        ]

        last_err = None
        for url in urls:
            try:
                await page.goto(url, wait_until='domcontentloaded')
                await page.wait_for_timeout(2000)
                # If not on grok yet, click sidebar Grok.
                if 'grok' not in page.url:
                    grok_link = page.locator('a:has-text("Grok")')
                    if await grok_link.count() > 0:
                        await grok_link.first.click(timeout=5000)
                        await page.wait_for_timeout(2500)
                if 'grok' in page.url:
                    break
            except Exception as e:
                last_err = e
                continue

        # Find input textbox/textarea.
        # Grok UI changes frequently, so we try multiple locators.
        input_locs = [
            page.locator('textarea'),
            page.get_by_role('textbox'),
            page.locator('[contenteditable="true"]'),
        ]

        input_box = None
        for loc in input_locs:
            try:
                if await loc.count() > 0:
                    # pick the most likely: last visible textbox
                    cand = loc.filter(has_not_text="").last
                    # ensure it's visible by trying click
                    await cand.click(timeout=3000)
                    input_box = cand
                    break
            except Exception:
                try:
                    await loc.first.click(timeout=1000)
                    input_box = loc.first
                    break
                except Exception:
                    continue

        if input_box is None:
            shot = DEBUG_DIR / f'debug_grok_no_input_{ts()}.png'
            await page.screenshot(path=str(shot), full_page=True)
            print('ERROR no_input')
            print('URL', page.url)
            print('SCREEN', str(shot))
            return

        # Type prompt and submit.
        await input_box.fill('')
        await input_box.type(PROMPT, delay=10)

        # Try send button first.
        sent = False
        send_selectors = [
            '[aria-label="Send"]',
            'button:has-text("Send")',
            'button:has-text("Ask")',
        ]
        for sel in send_selectors:
            try:
                btn = page.locator(sel)
                if await btn.count() > 0:
                    await btn.first.click(timeout=3000)
                    sent = True
                    break
            except Exception:
                pass

        if not sent:
            # Enter to submit
            await page.keyboard.press('Enter')
            sent = True

        # Wait for some response to appear.
        await page.wait_for_timeout(12000)

        shot = DEBUG_DIR / f'debug_grok_answer_{ts()}.png'
        await page.screenshot(path=str(shot), full_page=True)
        print('URL', page.url)
        print('SCREEN', str(shot))

if __name__ == '__main__':
    asyncio.run(main())
