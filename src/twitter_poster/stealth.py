"""
Twitter 隐身发帖模块

增强反检测能力，绕过 Twitter 的反爬虫机制。

注意：此模块需要图形界面支持（headless=False）
"""

import asyncio
import os
import json
import random
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright, Page, Browser, BrowserContext

from .exceptions import BrowserError, ConfigurationError
from .logger import Logger


class TwitterStealthPoster:
    """Twitter 隐身发帖工具
    
    使用多种技术绕过 Twitter 的反爬虫检测：
    - 反检测脚本注入
    - 真实浏览器指纹模拟
    - 人类行为模拟
    
    Example:
        >>> async with TwitterStealthPoster() as bot:
        ...     result = await bot.post_tweet("Hello! 🦞")
        ...     print(result)
    """
    
    def __init__(
        self,
        cookies_name: str = "twitter_cookies_stealth.json",
        logger: Logger | None = None
    ) -> None:
        """初始化隐身发帖器
        
        Args:
            cookies_name: Cookies 文件名
            logger: 日志记录器
        """
        self.cookies_name = cookies_name
        self.logger = logger or Logger()
        
        self.playwright: Any = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        
        self.config_dir = Path.home() / '.twitter-poster'
        self.cookies_path = self.config_dir / cookies_name
    
    async def __aenter__(self) -> "TwitterStealthPoster":
        """异步上下文管理器入口"""
        await self._start()
        return self
    
    async def __aexit__(self, *args: Any) -> None:
        """异步上下文管理器出口"""
        await self._stop()
    
    async def _start(self) -> None:
        """启动浏览器"""
        if os.environ.get("CODEX_NO_POPUP", "1") == "1":
            raise ConfigurationError("Stealth browser mode disabled (CODEX_NO_POPUP=1). Use CDP/API modes to avoid pop-up windows.")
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
            '--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
        ]
        
        self.browser = await self.playwright.chromium.launch(
            headless=False,  # 必须 False，否则容易被检测
            args=launch_args,
        )
        
        # 创建上下文 - 模拟真实用户
        self.context = await self.browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
            locale='en-US',
            timezone_id='America/New_York',
            geolocation={'latitude': 40.7128, 'longitude': -74.0060},
            permissions=['notifications'],
            color_scheme='light',
            device_scale_factor=2,  # Retina 屏幕
            is_mobile=False,
            has_touch=False,
        )
        
        # 添加 Cookies
        await self._load_cookies()
        
        self.page = await self.context.new_page()
        
        # 应用 stealth 模式
        try:
            from playwright_stealth import stealth_async
            await stealth_async(self.page)
        except ImportError:
            self.logger.warning("playwright-stealth not installed, using fallback")
            await self._inject_stealth_scripts()
        
        # 设置超时
        self.page.set_default_timeout(60000)
    
    async def _stop(self) -> None:
        """停止浏览器"""
        if self.context:
            await self._save_cookies()
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
    
    async def _inject_stealth_scripts(self) -> None:
        """注入反检测脚本
        
        手动注入各种反检测脚本来隐藏自动化特征。
        """
        scripts = [
            # 删除 webdriver 标记
            '''
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            ''',
            # 伪装 Chrome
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
            # 伪装 plugins
            '''
            Object.defineProperty(navigator, 'plugins', {
                get: () => [
                    {name: "Chrome PDF Plugin", filename: "internal-pdf-viewer"},
                    {name: "Chrome PDF Viewer", filename: "mhjfbmdgcfjbbpaeojofohoefgiehjai"},
                    {name: "Native Client", filename: "internal-nacl-plugin"},
                ]
            });
            ''',
            # 伪装 permissions
            '''
            const originalQuery = window.navigator.permissions.query;
            window.navigator.permissions.query = (parameters) => (
                parameters.name === 'notifications' 
                    ? Promise.resolve({state: Notification.permission})
                    : originalQuery(parameters)
            );
            ''',
            # 删除 Playwright 痕迹
            '''
            delete navigator.__proto__.webdriver;
            ''',
            # 伪装 languages
            '''
            Object.defineProperty(navigator, 'languages', {
                get: () => ['en-US', 'en']
            });
            ''',
        ]
        
        for script in scripts:
            await self.page.add_init_script(script)
    
    async def _load_cookies(self) -> None:
        """加载 Cookies"""
        if self.cookies_path.exists():
            try:
                with open(self.cookies_path, encoding='utf-8') as f:
                    cookies = json.load(f)
                await self.context.add_cookies(cookies)
                self.logger.info(f"Loaded {len(cookies)} cookies")
            except (json.JSONDecodeError, IOError) as e:
                self.logger.warning(f"Failed to load cookies: {e}")
    
    async def _save_cookies(self) -> None:
        """保存 Cookies"""
        try:
            cookies = await self.context.cookies()
            self.cookies_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.cookies_path, 'w', encoding='utf-8') as f:
                json.dump(cookies, f, indent=2)
        except IOError as e:
            self.logger.warning(f"Failed to save cookies: {e}")
    
    async def _human_like_delay(self, min_ms: int = 500, max_ms: int = 2000) -> None:
        """人类-like 延迟
        
        Args:
            min_ms: 最小延迟（毫秒）
            max_ms: 最大延迟（毫秒）
        """
        delay = random.randint(min_ms, max_ms)
        await asyncio.sleep(delay / 1000)
    
    async def _human_like_typing(self, selector: str, text: str) -> None:
        """人类-like 输入
        
        模拟真实的打字行为，包含随机延迟。
        
        Args:
            selector: 元素选择器
            text: 要输入的文本
        """
        for char in text:
            await self.page.type(selector, char, delay=random.randint(50, 150))
            if random.random() < 0.1:  # 10% 概率额外停顿
                await asyncio.sleep(random.uniform(0.1, 0.3))
    
    async def post_tweet(self, text: str) -> dict[str, Any]:
        """发推 - 增强版
        
        Args:
            text: 推文内容
            
        Returns:
            操作结果
        """
        result: dict[str, Any] = {'success': False}
        
        if not self.page:
            raise BrowserError("Browser not started")
        
        try:
            # 1. 访问 Twitter
            self.logger.info("Navigating to Twitter...")
            await self.page.goto('https://twitter.com', wait_until='domcontentloaded')
            await self._human_like_delay(2000, 4000)
            
            # 2. 检查是否需要登录
            if '/login' in self.page.url or '/i/flow/login' in self.page.url:
                result['error'] = 'Not logged in. Please login manually first.'
                self.logger.error("Not logged in")
                return result
            
            # 3. 等待页面完全加载
            self.logger.info("Waiting for page load...")
            await self.page.wait_for_load_state('networkidle')
            await self._human_like_delay(1000, 3000)
            
            # 4. 随机滚动
            self.logger.info("Scrolling...")
            await self.page.mouse.wheel(0, random.randint(300, 800))
            await self._human_like_delay(500, 1500)
            
            # 5. 点击发推按钮
            self.logger.info("Clicking compose button...")
            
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
                except Exception:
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
                await self._human_like_delay(200, 500)
                await self.page.mouse.down()
                await self._human_like_delay(50, 150)
                await self.page.mouse.up()
            else:
                await compose_btn.click()
            
            await self._human_like_delay(1000, 2000)
            
            # 6. 输入内容
            self.logger.info("Typing...")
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
                except Exception:
                    continue
            
            if not editor:
                result['error'] = 'Editor not found'
                return result
            
            await self._human_like_typing(editor_selectors[0], text)
            await self._human_like_delay(500, 1500)
            
            # 7. 点击发布
            self.logger.info("Posting...")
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
                except Exception:
                    continue
            
            if not post_btn:
                result['error'] = 'Post button not found'
                return result
            
            await post_btn.click()
            await self._human_like_delay(2000, 4000)
            
            # 8. 验证发布成功
            self.logger.info("Verifying...")
            
            # 检查 toast
            try:
                toast = await self.page.wait_for_selector(
                    '[data-testid="toast"]',
                    timeout=5000
                )
                if toast:
                    toast_text = await toast.inner_text()
                    if 'sent' in toast_text.lower() or 'posted' in toast_text.lower():
                        result['success'] = True
                        self.logger.success(f"Success: {toast_text}")
            except Exception:
                pass
            
            # 检查编辑器是否关闭
            if not result['success']:
                try:
                    await self.page.wait_for_selector(
                        '[data-testid="tweetTextarea_0"]',
                        timeout=3000,
                        state='detached'
                    )
                    result['success'] = True
                    self.logger.success("Editor closed - likely success")
                except Exception:
                    pass
            
            if not result['success']:
                result['error'] = 'Could not verify tweet was posted'
                screenshot_path = 'twitter_error.png'
                await self.page.screenshot(path=screenshot_path)
                result['screenshot'] = screenshot_path
            
        except Exception as e:
            result['error'] = str(e)
            self.logger.error(f"Error: {e}")
            try:
                screenshot_path = 'twitter_exception.png'
                await self.page.screenshot(path=screenshot_path)
                result['screenshot'] = screenshot_path
            except Exception:
                pass
        
        return result
