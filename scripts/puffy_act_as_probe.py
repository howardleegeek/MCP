#!/usr/bin/env python3
import asyncio
import datetime as _dt
from pathlib import Path
from playwright.async_api import async_playwright, TimeoutError as PWTimeout

DEBUG_DIR = Path.home() / '.twitter-poster'
DEBUG_DIR.mkdir(parents=True, exist_ok=True)


def _ts() -> str:
    return _dt.datetime.now().strftime('%Y%m%d-%H%M%S')


async def _screenshot(page, label: str):
    if page.is_closed():
        return None
    path = DEBUG_DIR / f'debug_puffy_probe_{label}_{_ts()}.png'
    try:
        await page.screenshot(path=str(path), full_page=True)
        return str(path)
    except Exception:
        # If the target closed mid-screenshot, don't crash the probe.
        return None


async def _active_profile_href(page):
    loc = page.locator('[data-testid="AppTabBar_Profile_Link"]')
    if await loc.count() == 0:
        return None
    try:
        return await loc.first.get_attribute('href')
    except Exception:
        return None


async def _composer_avatar_testid(page):
    # When compose modal open, there is an avatar container with testid like UserAvatar-Container-<handle>
    loc = page.locator('[data-testid^="UserAvatar-Container-"]')
    if await loc.count() == 0:
        return None
    try:
        return await loc.first.get_attribute('data-testid')
    except Exception:
        return None


async def _open_compose(page):
    # Try sidebar compose, then fallback to keyboard shortcut.
    for sel in ['[data-testid="SideNav_NewTweet_Button"]', '[data-testid="FloatingActionButton_Tweet"]']:
        try:
            if await page.locator(sel).count() > 0:
                await page.locator(sel).first.click(timeout=5000)
                await page.wait_for_selector('[data-testid="tweetTextarea_0"]', timeout=15000)
                return True
        except Exception:
            pass
    try:
        await page.keyboard.press('n')
        await page.wait_for_selector('[data-testid="tweetTextarea_0"]', timeout=15000)
        return True
    except Exception:
        return False


async def _close_any_modal(page):
    # Close compose modal or dialogs.
    for sel in ['[data-testid="app-bar-close"]', '[data-testid="mask"]', '[aria-label="Close"]']:
        try:
            if await page.locator(sel).count() > 0:
                await page.locator(sel).first.click(timeout=2000)
                await asyncio.sleep(1)
        except Exception:
            pass


async def _open_account_switcher(page):
    # Open left-side account switcher
    btn = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]')
    if await btn.count() == 0:
        # fallback: click avatar in nav (last account button)
        btn = page.locator('nav [aria-label][role="button"]').last
    await btn.click(timeout=10000)


async def _click_puffy_in_switcher(page):
    # The menu shows handle text. Prefer clicking the @puffy_ai row.
    # There can be multiple matches; click the one inside the account switcher dialog/layer.
    candidates = [
        'text=@puffy_ai',
        'text="Puffy"',
    ]
    for c in candidates:
        try:
            loc = page.locator(c)
            if await loc.count() > 0:
                await loc.first.click(timeout=5000)
                await asyncio.sleep(2)
                return True
        except Exception:
            pass

    # fallback: act-as buttons in layers
    try:
        act_as_btn = page.locator('button[aria-label="Act as"]:has-text("@puffy_ai")')
        if await act_as_btn.count() > 0:
            await act_as_btn.first.click(timeout=5000)
            await asyncio.sleep(2)
            return True
    except Exception:
        pass

    return False


async def _open_delegate_dialog(page):
    # Try click "Delegate accounts" header then maybe open dialog.
    # If already open, return.
    if await page.locator('text=Delegate accounts').count() > 0:
        try:
            # some UIs open a dialog from a button; click the text as button.
            await page.locator('text=Delegate accounts').first.click(timeout=3000)
            await asyncio.sleep(1)
        except Exception:
            pass


async def _click_go_to_delegate_settings(page):
    loc = page.locator('text=Go to Delegate Settings')
    if await loc.count() == 0:
        return False
    await loc.first.click(timeout=8000)
    await asyncio.sleep(3)
    return True


async def main():
    endpoint = 'http://127.0.0.1:9223'
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(endpoint)
        # Choose an existing context/page if possible.
        ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
        pages = ctx.pages
        page = pages[0] if pages else await ctx.new_page()
        page.set_default_timeout(20000)

        await page.goto('https://x.com/home', wait_until='domcontentloaded')
        await page.wait_for_timeout(2000)

        before_href = await _active_profile_href(page)
        s_home_before = await _screenshot(page, 'home_before')

        # open account switcher and try click puffy
        try:
            await _open_account_switcher(page)
            await page.wait_for_timeout(1000)
        except Exception:
            await _screenshot(page, 'switcher_open_fail')
            print('OPEN_SWITCHER_FAILED')
            return

        s_switcher_open = await _screenshot(page, 'switcher_open')
        clicked = await _click_puffy_in_switcher(page)
        s_after_click_puffy = await _screenshot(page, 'after_click_puffy')

        # verify by profile href and composer avatar
        after_href = await _active_profile_href(page)

        await _close_any_modal(page)
        compose_ok = await _open_compose(page)
        await page.wait_for_timeout(1500)
        avatar_testid = await _composer_avatar_testid(page)
        s_compose_open = await _screenshot(page, 'compose_open')

        # try delegate dialog route
        delegate_settings_clicked = False
        if (after_href == before_href) and (avatar_testid is None or 'puffy' not in (avatar_testid or '').lower()):
            try:
                await _close_any_modal(page)
                await _open_account_switcher(page)
                await page.wait_for_timeout(800)
                await _open_delegate_dialog(page)
                await page.wait_for_timeout(800)
                # if a dialog appears, try go to settings
                delegate_settings_clicked = await _click_go_to_delegate_settings(page)
                if delegate_settings_clicked:
                    s_delegate_settings_page = await _screenshot(page, 'delegate_settings_page')
            except Exception:
                await _screenshot(page, 'delegate_settings_flow_fail')

        print('SCREEN_HOME_BEFORE', s_home_before)
        print('SCREEN_SWITCHER_OPEN', s_switcher_open)
        print('SCREEN_AFTER_CLICK_PUFFY', s_after_click_puffy)
        print('SCREEN_COMPOSE_OPEN', s_compose_open)
        try:
            print('SCREEN_DELEGATE_SETTINGS_PAGE', s_delegate_settings_page)
        except NameError:
            print('SCREEN_DELEGATE_SETTINGS_PAGE', None)

        print('BEFORE_PROFILE_HREF', before_href)
        print('AFTER_PROFILE_HREF', after_href)
        print('CLICKED_PUFFY', clicked)
        print('COMPOSE_OPEN', compose_ok)
        print('COMPOSER_AVATAR_TESTID', avatar_testid)
        print('DELEGATE_SETTINGS_CLICKED', delegate_settings_clicked)

        # Never call browser.close() for CDP; it can tear down the remote Chrome.
        # Just exit; Playwright will dispose the local connection.


if __name__ == '__main__':
    asyncio.run(main())
