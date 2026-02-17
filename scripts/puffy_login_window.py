#!/usr/bin/env python3
import asyncio
import datetime as _dt
from pathlib import Path
from playwright.async_api import async_playwright

DEBUG_DIR = Path.home() / '.twitter-poster'
DEBUG_DIR.mkdir(parents=True, exist_ok=True)

def _ts():
    return _dt.datetime.now().strftime('%Y%m%d-%H%M%S')

async def main():
    endpoint = 'http://127.0.0.1:9224'
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(endpoint)
        ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        page.set_default_timeout(20000)

        await page.goto('https://x.com/home', wait_until='domcontentloaded')
        await page.wait_for_timeout(2000)

        # Capture a viewport screenshot so it's readable.
        path = DEBUG_DIR / f'debug_puffy_login_home_{_ts()}.png'
        await page.screenshot(path=str(path), full_page=False)

        # Heuristics to tell if we're logged in.
        url = page.url
        logged_in = False
        try:
            if await page.locator('[data-testid="SideNav_AccountSwitcher_Button"]').count() > 0:
                logged_in = True
        except Exception:
            pass

        print('URL', url)
        print('LOGGED_IN_GUESS', logged_in)
        try:
            href = await page.locator('[data-testid="AppTabBar_Profile_Link"]').first.get_attribute('href')
        except Exception:
            href = None
        print('PROFILE_HREF', href)
        print('SCREEN', str(path))

if __name__ == '__main__':
    asyncio.run(main())
