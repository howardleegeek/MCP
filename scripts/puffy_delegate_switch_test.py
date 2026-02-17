#!/usr/bin/env python3
import asyncio
import datetime as _dt
import re
from pathlib import Path
from playwright.async_api import async_playwright

DEBUG_DIR = Path.home() / '.twitter-poster'
DEBUG_DIR.mkdir(parents=True, exist_ok=True)


def _ts():
    return _dt.datetime.now().strftime('%Y%m%d-%H%M%S')


async def screenshot(page, tag: str):
    if page.is_closed():
        return None
    p = DEBUG_DIR / f'debug_puffy_delegate_{tag}_{_ts()}.png'
    try:
        await page.screenshot(path=str(p), full_page=False)
        return str(p)
    except Exception:
        return None


async def main():
    endpoint = 'http://127.0.0.1:9222'
    target = '@puffy_ai'

    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(endpoint)
        ctx = browser.contexts[0] if browser.contexts else await browser.new_context()

        # Reuse an existing http(s) page if possible.
        page = None
        for pg in ctx.pages:
            try:
                if pg.is_closed():
                    continue
                if (pg.url or '').startswith(('http://', 'https://')):
                    page = pg
                    break
            except Exception:
                continue
        if page is None:
            page = await ctx.new_page()
        page.set_default_timeout(20000)

        await page.goto('https://x.com/home', wait_until='domcontentloaded')
        await page.wait_for_timeout(2500)
        s0 = await screenshot(page, 'home_before')

        # Read current state.
        def _safe(s: str) -> str:
            return (s or '').strip().replace('\n', ' ')

        prof_href = None
        try:
            prof_href = await page.locator('[data-testid="AppTabBar_Profile_Link"]').first.get_attribute('href')
        except Exception:
            prof_href = None

        switcher_txt = ''
        try:
            switcher = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]').first
            if await switcher.count() > 0:
                switcher_txt = _safe(await switcher.inner_text())
        except Exception:
            switcher_txt = ''

        # Open switcher
        sw = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]').first
        await sw.click(timeout=8000)
        await page.wait_for_timeout(1200)
        s1 = await screenshot(page, 'switcher_open')

        rx = re.compile(r'@puffy_ai\b', re.IGNORECASE)
        act_btn = page.locator('#layers button[aria-label="Act as"]').filter(has_text=rx).first
        if await act_btn.count() == 0:
            s2 = await screenshot(page, 'no_act_btn')
            print('HOME_BEFORE', s0)
            print('SWITCHER_OPEN', s1)
            print('NO_ACT_BTN_SCREEN', s2)
            print('PROFILE_HREF', prof_href)
            print('SWITCHER_TEXT', switcher_txt)
            return

        await act_btn.click(timeout=8000)
        await page.wait_for_timeout(1200)

        # Confirmation modal (sometimes appears)
        try:
            btn = page.get_by_role('button', name=re.compile(r'^switch\\s+accounts?$', re.IGNORECASE)).first
            if await btn.count() > 0:
                await btn.click(timeout=8000)
                await page.wait_for_timeout(1200)
        except Exception:
            pass

        s2 = await screenshot(page, 'after_click')

        # Re-read state
        prof_href2 = None
        try:
            prof_href2 = await page.locator('[data-testid="AppTabBar_Profile_Link"]').first.get_attribute('href')
        except Exception:
            prof_href2 = None

        switcher_txt2 = ''
        try:
            switcher = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]').first
            if await switcher.count() > 0:
                switcher_txt2 = _safe(await switcher.inner_text())
        except Exception:
            switcher_txt2 = ''

        # Open composer and inspect avatar/banner
        try:
            await page.keyboard.press('Escape')
        except Exception:
            pass
        await page.wait_for_timeout(200)
        try:
            await page.keyboard.press('n')
        except Exception:
            pass
        await page.wait_for_timeout(1500)

        dialog = page.locator('div[role="dialog"]:visible').first
        banner_text = None
        avatar_testid = None
        try:
            if await dialog.count() > 0:
                banner = dialog.get_by_text(re.compile(r"you'?re\\s+(replying|posting)\\s+(for|as)\\s+@", re.IGNORECASE)).first
                if await banner.count() > 0:
                    banner_text = _safe(await banner.text_content())
                av = dialog.locator('[data-testid^="UserAvatar-Container-"]').first
                if await av.count() > 0:
                    avatar_testid = await av.get_attribute('data-testid')
        except Exception:
            pass

        s3 = await screenshot(page, 'compose')

        print('HOME_BEFORE', s0)
        print('SWITCHER_OPEN', s1)
        print('AFTER_CLICK', s2)
        print('COMPOSE', s3)
        print('PROFILE_HREF_BEFORE', prof_href)
        print('PROFILE_HREF_AFTER', prof_href2)
        print('SWITCHER_TEXT_BEFORE', switcher_txt)
        print('SWITCHER_TEXT_AFTER', switcher_txt2)
        print('BANNER_TEXT', banner_text)
        print('AVATAR_TESTID', avatar_testid)


if __name__ == '__main__':
    asyncio.run(main())
