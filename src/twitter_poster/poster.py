"""
Twitter Poster 主模块

提供统一的发推接口，支持多种后端。
"""

import asyncio
import json
from pathlib import Path
from typing import Any

from .config import ConfigManager
from .logger import Logger
from .utils import validate_tweet_text, truncate_text
from .exceptions import (
    TwitterPosterError,
    ConfigurationError,
    TweetError,
)


class TwitterPoster:
    """Twitter 发帖工具
    
    支持多种发帖方式：
    - RapidAPI: 通过 RapidAPI 调用 Twitter API
    - Browser: 使用 Playwright 模拟浏览器操作
    
    Example:
        >>> poster = TwitterPoster()
        >>> result = await poster.post("Hello World! 🦞")
        >>> print(result)
        {'success': True, 'tweet_id': '1234567890'}
    """
    
    # Twitter 推文长度限制
    MAX_TWEET_LENGTH = 280
    
    def __init__(
        self,
        config_dir: Path | str | None = None,
        logger: Logger | None = None
    ) -> None:
        """初始化 Twitter Poster
        
        Args:
            config_dir: 配置目录，默认为 ~/.twitter-poster
            logger: 自定义日志记录器
        """
        self.config = ConfigManager(config_dir)
        self.logger = logger or Logger(
            self.config.get_log_path(),
            self.config.get("log_level", "INFO")
        )
        
        # 加载配置
        self.rapidapi_key = self.config.get("rapidapi_key", "")
        self.rapidapi_host = self.config.get(
            "rapidapi_host",
            "twitter-api45.p.rapidapi.com"
        )
    
    async def post(
        self,
        text: str,
        method: str = "auto",
        reply_to: str | None = None,
        **kwargs: Any
    ) -> dict[str, Any]:
        """发布推文
        
        Args:
            text: 推文内容
            method: 发帖方式 (rapidapi/browser/auto)
            reply_to: 回复的推文 ID
            **kwargs: 额外的参数
            
        Returns:
            包含操作结果的字典
            
        Raises:
            TweetError: 推文内容无效
            ConfigurationError: 配置错误
        """
        # 验证推文内容
        is_valid, error = validate_tweet_text(text)
        if not is_valid:
            self.logger.error(f"Tweet validation failed: {error}")
            raise TweetError(error or "Invalid tweet text")
        
        # 自动选择方法
        if method == "auto":
            method = self._select_method()
        
        self.logger.info(f"Posting tweet using {method} method")
        self.logger.debug(f"Tweet text: {truncate_text(text, 50)}")
        
        # 执行发帖
        if method == "rapidapi":
            return await self._post_rapidapi(text, reply_to)
        elif method == "browser":
            return await self._post_browser(text, reply_to, **kwargs)
        else:
            raise ConfigurationError(f"Unknown method: {method}")
    
    def _select_method(self) -> str:
        """自动选择发帖方法
        
        Returns:
            推荐的发帖方法
        """
        if self.rapidapi_key:
            return "rapidapi"
        return "browser"
    
    async def _post_rapidapi(
        self,
        text: str,
        reply_to: str | None = None
    ) -> dict[str, Any]:
        """使用 RapidAPI 发推
        
        Args:
            text: 推文内容
            reply_to: 回复的推文 ID
            
        Returns:
            API 响应结果
        """
        if not self.rapidapi_key:
            raise ConfigurationError(
                "RapidAPI key not configured. "
                "Run: twitter-poster config --rapidapi-key YOUR_KEY"
            )
        
        try:
            import httpx
        except ImportError:
            raise ConfigurationError(
                "httpx not installed. Run: pip install httpx"
            )
        
        url = f"https://{self.rapidapi_host}/tweet.php"
        
        payload: dict[str, Any] = {"text": text}
        if reply_to:
            payload["reply_to"] = reply_to
        
        headers = {
            "X-RapidAPI-Key": self.rapidapi_key,
            "X-RapidAPI-Host": self.rapidapi_host,
            "Content-Type": "application/json"
        }
        
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                response = await client.post(url, json=payload, headers=headers)
                
                if response.status_code == 200:
                    result = response.json()
                    self.logger.success(f"Posted via RapidAPI: {truncate_text(text, 50)}...")
                    return result
                elif response.status_code == 429:
                    raise ConfigurationError(
                        "RapidAPI rate limit exceeded. "
                        "Please check your quota or upgrade your plan."
                    )
                else:
                    error_msg = f"HTTP {response.status_code}: {response.text}"
                    self.logger.failure(f"RapidAPI error: {error_msg}")
                    return {"error": error_msg}
                    
            except httpx.TimeoutException:
                error_msg = "Request timed out"
                self.logger.failure(error_msg)
                return {"error": error_msg}
            except Exception as e:
                error_msg = str(e)
                self.logger.failure(f"Exception: {error_msg}")
                return {"error": error_msg}
    
    async def _post_browser(
        self,
        text: str,
        reply_to: str | None = None,
        cookies_file: str | None = None,
        headless: bool = True,
        stealth: bool = False
    ) -> dict[str, Any]:
        """使用浏览器模拟发推
        
        Args:
            text: 推文内容
            reply_to: 回复的推文 ID
            cookies_file: Cookies 文件路径
            headless: 是否使用无头模式
            stealth: 是否使用反检测模式
            
        Returns:
            操作结果
        """
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            raise ConfigurationError(
                "Playwright not installed. Run: pip install playwright"
            )
        
        cookies_path = Path(cookies_file) if cookies_file else None
        if not cookies_path:
            cookies_path = self.config.get_cookies_path()
        
        if not cookies_path.exists():
            raise ConfigurationError(
                f"Cookies file not found: {cookies_path}. "
                "Please login manually and export cookies."
            )
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=headless)
            
            try:
                context = await browser.new_context()
                
                # 加载 cookies
                with open(cookies_path, encoding='utf-8') as f:
                    cookies = json.load(f)
                await context.add_cookies(cookies)
                
                page = await context.new_page()
                
                # 访问 Twitter
                await page.goto('https://twitter.com/home', wait_until='domcontentloaded')
                await asyncio.sleep(2)
                
                # 检查是否登录
                if 'login' in page.url:
                    raise ConfigurationError(
                        "Not logged in. Please login manually and update cookies."
                    )
                
                # 点击发推按钮
                compose_btn = page.locator('[data-testid="SideNav_NewTweet_Button"]').first
                await compose_btn.click()
                await asyncio.sleep(1)
                
                # 输入内容
                editor = page.locator('[data-testid="tweetTextarea_0"]').first
                await editor.fill(text)
                await asyncio.sleep(0.5)
                
                # 发布
                post_btn = page.locator('[data-testid="tweetButton"]').first
                await post_btn.click()
                await asyncio.sleep(3)
                
                # 检查成功
                success = await page.locator('[data-testid="toast"]').count() > 0
                
                if success:
                    self.logger.success(f"Posted via Browser: {truncate_text(text, 50)}...")
                    return {"success": True, "method": "browser"}
                else:
                    return {"error": "Post may have failed"}
                    
            finally:
                await browser.close()
    
    async def post_thread(
        self,
        tweets: list[str],
        delay_seconds: int = 5,
        method: str = "auto"
    ) -> list[dict[str, Any]]:
        """发布推文串 (Thread)
        
        Args:
            tweets: 推文列表
            delay_seconds: 每条间隔秒数
            method: 发帖方式
            
        Returns:
            每条推文的结果列表
        """
        results = []
        last_tweet_id: str | None = None
        
        for i, tweet in enumerate(tweets):
            self.logger.info(f"[{i+1}/{len(tweets)}] Posting: {truncate_text(tweet, 50)}...")
            
            try:
                result = await self.post(tweet, method=method, reply_to=last_tweet_id)
                results.append(result)
                
                if "error" in result:
                    self.logger.error(f"Failed: {result['error']}")
                    break
                
                # 获取 tweet ID（如果是 RapidAPI）
                if "tweet_id" in result:
                    last_tweet_id = result["tweet_id"]
                
                # 延迟（除了最后一条）
                if i < len(tweets) - 1:
                    self.logger.info(f"Waiting {delay_seconds}s...")
                    await asyncio.sleep(delay_seconds)
                    
            except Exception as e:
                self.logger.error(f"Exception in thread: {e}")
                results.append({"error": str(e)})
                break
        
        return results
    
    async def post_from_file(
        self,
        filepath: Path | str,
        method: str = "auto"
    ) -> dict[str, Any]:
        """从文件发推
        
        Args:
            filepath: 文件路径
            method: 发帖方式
            
        Returns:
            操作结果
        """
        filepath = Path(filepath)
        
        if not filepath.exists():
            raise ConfigurationError(f"File not found: {filepath}")
        
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                text = f.read().strip()
        except IOError as e:
            raise ConfigurationError(f"Cannot read file: {e}")
        
        return await self.post(text, method=method)
