#!/usr/bin/env python3
"""
Twitter Poster - 专业发推工具
支持: RapidAPI / Browser模拟 / 定时发布
"""

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, List, Dict
import argparse

# 配置路径
CONFIG_DIR = Path.home() / ".twitter-poster"
CONFIG_FILE = CONFIG_DIR / "config.json"
SCHEDULE_FILE = CONFIG_DIR / "schedule.json"
LOG_FILE = CONFIG_DIR / "posts.log"

class TwitterPoster:
    """Twitter 发帖工具"""
    
    def __init__(self):
        self.config = self._load_config()
        self.rapidapi_key = self.config.get("rapidapi_key", "")
        self.rapidapi_host = self.config.get("rapidapi_host", "twitter-api45.p.rapidapi.com")
    
    def _load_config(self) -> Dict:
        """加载配置"""
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE) as f:
                return json.load(f)
        return {}
    
    def _save_config(self):
        """保存配置"""
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, 'w') as f:
            json.dump(self.config, f, indent=2)
    
    def _log(self, message: str):
        """记录日志"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = f"[{timestamp}] {message}\n"
        print(log_entry, end='')
        
        with open(LOG_FILE, 'a') as f:
            f.write(log_entry)
    
    # ========== RapidAPI 后端 ==========
    
    async def post_rapidapi(self, text: str, reply_to: str = None) -> Dict:
        """使用 RapidAPI 发推"""
        if not self.rapidapi_key:
            return {"error": "RapidAPI key not configured. Run: twitter-poster config"}
        
        import httpx
        
        url = f"https://{self.rapidapi_host}/tweet.php"
        
        payload = {"text": text}
        if reply_to:
            payload["reply_to"] = reply_to
        
        headers = {
            "X-RapidAPI-Key": self.rapidapi_key,
            "X-RapidAPI-Host": self.rapidapi_host,
            "Content-Type": "application/json"
        }
        
        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(url, json=payload, headers=headers, timeout=30)
                
                if response.status_code == 200:
                    result = response.json()
                    self._log(f"✅ Posted via RapidAPI: {text[:50]}...")
                    return result
                else:
                    error = f"HTTP {response.status_code}: {response.text}"
                    self._log(f"❌ RapidAPI error: {error}")
                    return {"error": error}
                    
            except Exception as e:
                self._log(f"❌ Exception: {str(e)}")
                return {"error": str(e)}
    
    # ========== Browser 模拟后端 ==========
    
    async def post_browser(self, text: str, cookies_file: str = None) -> Dict:
        """使用浏览器模拟发推（需要 cookies）"""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return {"error": "Playwright not installed. Run: pip install playwright"}
        
        cookies_path = cookies_file or CONFIG_DIR / "twitter_cookies.json"
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            
            try:
                context = await browser.new_context()
                
                # 加载 cookies
                if Path(cookies_path).exists():
                    with open(cookies_path) as f:
                        cookies = json.load(f)
                    await context.add_cookies(cookies)
                else:
                    return {"error": f"Cookies file not found: {cookies_path}"}
                
                page = await context.new_page()
                
                # 访问 Twitter
                await page.goto('https://twitter.com/home', wait_until='domcontentloaded')
                await asyncio.sleep(2)
                
                # 检查是否登录
                if 'login' in page.url:
                    return {"error": "Not logged in. Please login manually first."}
                
                # 点击发推按钮
                compose_btn = await page.locator('[data-testid="SideNav_NewTweet_Button"]').first
                await compose_btn.click()
                await asyncio.sleep(1)
                
                # 输入内容
                editor = await page.locator('[data-testid="tweetTextarea_0"]').first
                await editor.fill(text)
                await asyncio.sleep(0.5)
                
                # 发布
                post_btn = await page.locator('[data-testid="tweetButton"]').first
                await post_btn.click()
                await asyncio.sleep(3)
                
                # 检查成功
                success = await page.locator('[data-testid="toast"]').count() > 0
                
                if success:
                    self._log(f"✅ Posted via Browser: {text[:50]}...")
                    return {"success": True, "method": "browser"}
                else:
                    return {"error": "Post may have failed"}
                    
            finally:
                await browser.close()
    
    # ========== 主要接口 ==========
    
    async def post(self, text: str, method: str = "auto", reply_to: str = None) -> Dict:
        """
        发推主入口
        
        Args:
            text: 推文内容
            method: 发帖方式 (rapidapi/browser/auto)
            reply_to: 回复的推文ID
        """
        if len(text) > 280:
            return {"error": "Tweet exceeds 280 characters"}
        
        # 选择方法
        if method == "auto":
            if self.rapidapi_key:
                method = "rapidapi"
            else:
                method = "browser"
        
        # 执行发帖
        if method == "rapidapi":
            return await self.post_rapidapi(text, reply_to)
        elif method == "browser":
            return await self.post_browser(text)
        else:
            return {"error": f"Unknown method: {method}"}
    
    async def post_thread(self, tweets: List[str], delay_seconds: int = 5) -> List[Dict]:
        """
        发布推文串 (Thread)
        
        Args:
            tweets: 推文列表
            delay_seconds: 每条间隔秒数
        """
        results = []
        last_tweet_id = None
        
        for i, tweet in enumerate(tweets):
            print(f"\n[{i+1}/{len(tweets)}] Posting: {tweet[:50]}...")
            
            result = await self.post(tweet, reply_to=last_tweet_id)
            results.append(result)
            
            if "error" in result:
                print(f"❌ Failed: {result['error']}")
                break
            
            # 获取 tweet ID（如果是 RapidAPI）
            if "tweet_id" in result:
                last_tweet_id = result["tweet_id"]
            
            # 延迟（除了最后一条）
            if i < len(tweets) - 1:
                print(f"⏱️  Waiting {delay_seconds}s...")
                await asyncio.sleep(delay_seconds)
        
        return results
    
    # ========== 配置管理 ==========
    
    def config(self, rapidapi_key: str = None, rapidapi_host: str = None):
        """配置工具"""
        if rapidapi_key:
            self.config["rapidapi_key"] = rapidapi_key
            print(f"✅ RapidAPI Key saved")
        
        if rapidapi_host:
            self.config["rapidapi_host"] = rapidapi_host
            print(f"✅ RapidAPI Host: {rapidapi_host}")
        
        self._save_config()
        
        # 显示当前配置
        print("\n📋 Current config:")
        print(f"  RapidAPI Key: {'*' * 10 if self.config.get('rapidapi_key') else 'Not set'}")
        print(f"  RapidAPI Host: {self.config.get('rapidapi_host', 'Not set')}")
    
    def show_config(self):
        """显示配置"""
        print("📋 Twitter Poster Config:")
        print(f"  Config dir: {CONFIG_DIR}")
        print(f"  RapidAPI Key: {'✅ Set' if self.config.get('rapidapi_key') else '❌ Not set'}")
        print(f"  RapidAPI Host: {self.config.get('rapidapi_host', 'twitter-api45.p.rapidapi.com')}")


# ========== 命令行接口 ==========

def main():
    parser = argparse.ArgumentParser(
        description='🦞 Twitter Poster - Professional Tweet Tool',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 配置 RapidAPI Key
  twitter-poster config --rapidapi-key YOUR_KEY
  
  # 发一条推文
  twitter-poster post "Hello World! 🦞"
  
  # 使用 Browser 模式
  twitter-poster post "Hello" --method browser
  
  # 发布推文串
  twitter-poster thread tweet1.txt tweet2.txt tweet3.txt
  
  # 从文件发推
  twitter-poster file post.txt
        """
    )
    
    subparsers = parser.add_subparsers(dest='command', help='命令')
    
    # config 命令
    config_parser = subparsers.add_parser('config', help='配置')
    config_parser.add_argument('--rapidapi-key', help='RapidAPI Key')
    config_parser.add_argument('--rapidapi-host', default='twitter-api45.p.rapidapi.com', help='RapidAPI Host')
    
    # post 命令
    post_parser = subparsers.add_parser('post', help='发推')
    post_parser.add_argument('text', help='推文内容')
    post_parser.add_argument('--method', choices=['rapidapi', 'browser', 'auto'], default='auto', help='发帖方式')
    post_parser.add_argument('--reply-to', help='回复的推文ID')
    
    # thread 命令
    thread_parser = subparsers.add_parser('thread', help='发布推文串')
    thread_parser.add_argument('files', nargs='+', help='推文文件列表（每行一个推文）')
    thread_parser.add_argument('--delay', type=int, default=5, help='间隔秒数')
    
    # file 命令
    file_parser = subparsers.add_parser('file', help='从文件发推')
    file_parser.add_argument('filepath', help='文件路径')
    file_parser.add_argument('--method', choices=['rapidapi', 'browser', 'auto'], default='auto')
    
    # show-config 命令
    subparsers.add_parser('show-config', help='显示配置')
    
    # log 命令
    subparsers.add_parser('log', help='查看日志')
    
    args = parser.parse_args()
    
    poster = TwitterPoster()
    
    if args.command == 'config':
        poster.config(args.rapidapi_key, args.rapidapi_host)
    
    elif args.command == 'show-config':
        poster.show_config()
    
    elif args.command == 'post':
        result = asyncio.run(poster.post(args.text, args.method, args.reply_to))
        print(json.dumps(result, indent=2, ensure_ascii=False))
    
    elif args.command == 'thread':
        # 读取所有推文
        tweets = []
        for filepath in args.files:
            with open(filepath) as f:
                content = f.read().strip()
                tweets.append(content)
        
        results = asyncio.run(poster.post_thread(tweets, args.delay))
        successful = len([r for r in results if 'error' not in r])
        print(f"\n✅ Posted {successful}/{len(tweets)} tweets")
    
    elif args.command == 'file':
        with open(args.filepath) as f:
            text = f.read().strip()
        
        result = asyncio.run(poster.post(text, args.method))
        print(json.dumps(result, indent=2, ensure_ascii=False))
    
    elif args.command == 'log':
        if LOG_FILE.exists():
            with open(LOG_FILE) as f:
                print(f.read())
        else:
            print("No logs yet")
    
    else:
        parser.print_help()


if __name__ == '__main__':
    main()
