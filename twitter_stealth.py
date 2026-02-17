#!/usr/bin/env python3
"""
Twitter 增强反检测版
绕过 Twitter 的反爬虫机制
"""

import asyncio
import os
import json
import random
from pathlib import Path
from playwright.async_api import async_playwright
from playwright_stealth import stealth_async  # 需要: pip install playwright-stealth


class TwitterStealthPoster:
    """Twitter 隐身发帖工具"""
    
    def __init__(self):
        self.browser = None
        self.context = None
        self.page = None
    
    async def __aenter__(self):
        if os.environ.get("CODEX_NO_POPUP", "1") == "1":
            raise RuntimeError("Stealth browser mode disabled (CODEX_NO_POPUP=1). Use CDP/API modes to avoid pop-up windows.")
        self.playwright = await async_playwright().start()
        
        # 启动参数 - 关键！
        launch_args = [
            '--disable-blink-features=AutomationControlled',
            '--disable-web-security',
            '--disable-features=IsolateOrigins,site-per-process',
            '--disable-site-isolation-trials',
            '--disable-dev-shm-usage',
            '--disable-gpu',
            '--no-sandbox',
            '--disable-setuid-sandbox',
            '--disable-infobars',
            '--window-size=1920,1080',
            '--start-maximized',
            '--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        ]
        
        self.browser = await self.playwright.chromium.launch(
            headless=False,  # 必须 False，否则容易被检测
            args=launch_args,
        )
        
        # 创建上下文 - 模拟真实用户
        self.context = await self.browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            locale='en-US',
            timezone_id='America/New_York',
            geolocation={'latitude': 40.7128, 'longitude': -74.0060},
            permissions=['notifications'],
            color_scheme='light',
            
            # 关键：真实设备指纹
            device_scale_factor=2,  # Retina 屏幕
            is_mobile=False,
            has_touch=False,
        )
        
        # 添加 Cookies
        await self._load_cookies()
        
        self.page = await self.context.new_page()
        
        # 应用 stealth 模式
        try:
            await stealth_async(self.page)
        except:
            # 手动注入反检测脚本
            await self._inject_stealth_scripts()
        
        # 设置超时
        self.page.set_default_timeout(60000)
        
        return self
    
    async def __aexit__(self, *args):
        if self.context:
            await self._save_cookies()
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
    
    async def _inject_stealth_scripts(self):
        """注入反检测脚本 - 关键！"""
        
        scripts = [
            # 1. 删除 webdriver 标记
            '''
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            ''',
            
            # 2. 伪装 Chrome
            '''
            window.chrome = {
                runtime: {
                    OnInstalledReason: {CHROME_UPDATE: "chrome_update"},
                    OnRestartRequiredReason: {APP_UPDATE: "app_update"},
                    PlatformArch: {ARM: "arm"},
                    PlatformNaclArch: {ARM: "arm"},
                    PlatformOs: {ANDROID: "android"},
                    RequestUpdateCheckStatus: {NO_UPDATE: "no_update"},
                }
            };
            ''',
            
            # 3. 伪装 plugins
            '''
            Object.defineProperty(navigator, 'plugins', {
                get: () => [
                    {name: "Chrome PDF Plugin", filename: "internal-pdf-viewer", description: "Portable Document Format"},
                    {name: "Chrome PDF Viewer", filename: "mhjfbmdgcfjbbpaeojofohoefgiehjai", description: "Portable Document Format"},
                    {name: "Native Client", filename: "internal-nacl-plugin", description: "Native Client module"},
                ]
            });
            ''',
            
            # 4. 伪装 mimeTypes
            '''
            Object.defineProperty(navigator, 'mimeTypes', {
                get: () => [
                    {type: "application/pdf", suffixes: "pdf", description: "Portable Document Format", enabledPlugin: navigator.plugins[0]},
                    {type: "application/x-google-chrome-pdf", suffixes: "pdf", description: "Portable Document Format", enabledPlugin: navigator.plugins[1]},
                    {type: "application/x-nacl", suffixes: "", description: "Native Client executable", enabledPlugin: navigator.plugins[2]},
                ]
            });
            ''',
            
            # 5. 伪装 permissions
            '''
            const originalQuery = window.navigator.permissions.query;
            window.navigator.permissions.query = (parameters) => (
                parameters.name === 'notifications' 
                    ? Promise.resolve({state: Notification.permission})
                    : originalQuery(parameters)
            );
            ''',
            
            # 6. 伪装 WebGL
            '''
            const getParameter = WebGLRenderingContext.prototype.getParameter;
            WebGLRenderingContext.prototype.getParameter = function(parameter) {
                if (parameter === 37445) {
                    return 'Intel Inc.';
                }
                if (parameter === 37446) {
                    return 'Intel Iris OpenGL Engine';
                }
                return getParameter(parameter);
            };
            ''',
            
            # 7. 删除 Playwright 痕迹
            '''
            delete navigator.__proto__.webdriver;
            ''',
            
            # 8. 伪装 languages
            '''
            Object.defineProperty(navigator, 'languages', {
                get: () => ['en-US', 'en']
            });
            ''',
            
            # 9. 伪装 platform
            '''
            Object.defineProperty(navigator, 'platform', {
                get: () => 'MacIntel'
            });
            ''',
        ]
        
        for script in scripts:
            await self.page.add_init_script(script)
    
    async def _load_cookies(self):
        """加载 Cookies"""
        cookies_file = Path.home() / '.twitter-poster' / 'twitter_cookies_stealth.json'
        if cookies_file.exists():
            with open(cookies_file) as f:
                cookies = json.load(f)
            await self.context.add_cookies(cookies)
    
    async def _save_cookies(self):
        """保存 Cookies"""
        cookies = await self.context.cookies()
        cookies_file = Path.home() / '.twitter-poster' / 'twitter_cookies_stealth.json'
        cookies_file.parent.mkdir(parents=True, exist_ok=True)
        with open(cookies_file, 'w') as f:
            json.dump(cookies, f, indent=2)
    
    async def human_like_delay(self, min_ms=500, max_ms=2000):
        """人类-like 延迟"""
        delay = random.randint(min_ms, max_ms)
        await asyncio.sleep(delay / 1000)
    
    async def human_like_typing(self, selector: str, text: str):
        """人类-like 输入"""
        for char in text:
            await self.page.type(selector, char, delay=random.randint(50, 150))
            if random.random() < 0.1:  # 10% 概率额外停顿
                await asyncio.sleep(random.uniform(0.1, 0.3))
    
    async def post_tweet(self, text: str) -> dict:
        """发推 - 增强版"""
        result = {'success': False}
        
        try:
            # 1. 访问 Twitter（不是直接到 home）
            print("🌐 Navigating to Twitter...")
            await self.page.goto('https://twitter.com', wait_until='domcontentloaded')
            await self.human_like_delay(2000, 4000)
            
            # 2. 检查是否需要登录
            if '/login' in self.page.url or '/i/flow/login' in self.page.url:
                result['error'] = 'Not logged in. Please login manually first.'
                print("❌ Not logged in")
                return result
            
            # 3. 等待页面完全加载
            print("⏳ Waiting for page load...")
            await self.page.wait_for_load_state('networkidle')
            await self.human_like_delay(1000, 3000)
            
            # 4. 随机滚动（模拟真实行为）
            print("🖱️  Scrolling...")
            await self.page.mouse.wheel(0, random.randint(300, 800))
            await self.human_like_delay(500, 1500)
            
            # 5. 点击发推按钮
            print("📝 Clicking compose...")
            
            # 尝试多种选择器
            compose_selectors = [
                '[data-testid="SideNav_NewTweet_Button"]',
                'a[href="/compose/tweet"]',
                'button[aria-label="Compose"]',
            ]
            
            compose_btn = None
            for selector in compose_selectors:
                try:
                    compose_btn = await self.page.wait_for_selector(selector, timeout=3000)
                    if compose_btn:
                        break
                except:
                    continue
            
            if not compose_btn:
                result['error'] = 'Compose button not found'
                return result
            
            # 人类-like 点击
            box = await compose_btn.bounding_box()
            if box:
                await self.page.mouse.move(
                    box['x'] + random.randint(5, int(box['width']) - 5),
                    box['y'] + random.randint(5, int(box['height']) - 5)
                )
                await self.human_like_delay(200, 500)
                await self.page.mouse.down()
                await self.human_like_delay(50, 150)
                await self.page.mouse.up()
            else:
                await compose_btn.click()
            
            await self.human_like_delay(1000, 2000)
            
            # 6. 找到编辑器
            print("⌨️  Typing...")
            editor_selectors = [
                '[data-testid="tweetTextarea_0"]',
                'div[contenteditable="true"]',
                'div[data-text="true"]',
            ]
            
            editor = None
            for selector in editor_selectors:
                try:
                    editor = await self.page.wait_for_selector(selector, timeout=3000)
                    if editor:
                        break
                except:
                    continue
            
            if not editor:
                result['error'] = 'Editor not found'
                return result
            
            # 7. 人类-like 输入
            await self.human_like_typing(editor_selectors[0], text)
            await self.human_like_delay(500, 1500)
            
            # 8. 点击发布
            print("🚀 Posting...")
            post_selectors = [
                '[data-testid="tweetButton"]',
                'button[data-testid="tweetButtonInline"]',
                'button[aria-label="Post"]',
            ]
            
            post_btn = None
            for selector in post_selectors:
                try:
                    post_btn = await self.page.wait_for_selector(selector, timeout=3000)
                    if post_btn:
                        break
                except:
                    continue
            
            if not post_btn:
                result['error'] = 'Post button not found'
                return result
            
            # 人类-like 点击
            await post_btn.click()
            await self.human_like_delay(2000, 4000)
            
            # 9. 验证发布成功
            print("✅ Verifying...")
            
            # 方法1: 检查 toast
            toast = await self.page.locator('[data-testid="toast"]').first
            if toast:
                toast_text = await toast.inner_text()
                if 'sent' in toast_text.lower() or 'posted' in toast_text.lower():
                    result['success'] = True
                    print(f"✅ Success: {toast_text}")
            
            # 方法2: 检查编辑器是否关闭
            if not result['success']:
                try:
                    await self.page.wait_for_selector('[data-testid="tweetTextarea_0"]', timeout=3000, state='detached')
                    result['success'] = True
                    print("✅ Editor closed - likely success")
                except:
                    pass
            
            # 方法3: 检查 URL 变化
            if not result['success']:
                current_url = self.page.url
                if '/home' in current_url or '/compose/tweet' not in current_url:
                    result['success'] = True
                    print("✅ Navigated away - likely success")
            
            if not result['success']:
                result['error'] = 'Could not verify tweet was posted'
                # 截图保存调试
                await self.page.screenshot(path='twitter_error.png')
                result['screenshot'] = 'twitter_error.png'
            
        except Exception as e:
            result['error'] = str(e)
            print(f"❌ Error: {e}")
            try:
                await self.page.screenshot(path='twitter_exception.png')
                result['screenshot'] = 'twitter_exception.png'
            except:
                pass
        
        return result


# ========== 使用 ==========

async def main():
    """测试发帖"""
    async with TwitterStealthPoster() as bot:
        result = await bot.post_tweet("Test from Stealth Bot 🦞 #Test")
        print(f"\n📊 Result: {json.dumps(result, indent=2)}")


if __name__ == '__main__':
    # 安装 stealth 插件
    # pip install playwright-stealth
    
    asyncio.run(main())
