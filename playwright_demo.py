#!/usr/bin/env python3
"""
Playwright 实战示例 - Twitter 自动化
展示 Playwright 核心功能
"""

import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError


class TwitterAutomator:
    """Twitter 自动化类 - 基于 Playwright"""
    
    def __init__(self, headless=True, slow_mo=0):
        self.headless = headless
        self.slow_mo = slow_mo
        self.browser = None
        self.context = None
        self.page = None
    
    async def __aenter__(self):
        """异步上下文管理器入口"""
        self.playwright = await async_playwright().start()
        
        # 启动浏览器
        self.browser = await self.playwright.chromium.launch(
            headless=self.headless,
            slow_mo=self.slow_mo,  # 慢动作，用于调试
            args=[
                '--disable-blink-features=AutomationControlled',
                '--disable-web-security',
                '--disable-features=IsolateOrigins,site-per-process',
            ]
        )
        
        # 创建上下文（带反检测）
        self.context = await self.browser.new_context(
            viewport={'width': 1280, 'height': 800},
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            locale='en-US',
            timezone_id='America/New_York',
            permissions=['notifications'],
            color_scheme='light',
        )
        
        # 注入反检测脚本
        await self.context.add_init_script('''
            // 隐藏 webdriver 标记
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
            
            // 伪装 plugins
            Object.defineProperty(navigator, 'plugins', {
                get: () => [1, 2, 3, 4, 5]
            });
            
            // 伪装 languages
            Object.defineProperty(navigator, 'languages', {
                get: () => ['en-US', 'en']
            });
        ''')
        
        self.page = await self.context.new_page()
        
        # 设置超时
        self.page.set_default_timeout(30000)
        
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """异步上下文管理器出口"""
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
    
    async def load_cookies(self, cookies_file: str):
        """加载 Cookies"""
        if Path(cookies_file).exists():
            with open(cookies_file) as f:
                cookies = json.load(f)
            await self.context.add_cookies(cookies)
            print(f"✅ Loaded {len(cookies)} cookies")
        else:
            print(f"⚠️  Cookies file not found: {cookies_file}")
    
    async def save_cookies(self, cookies_file: str):
        """保存 Cookies"""
        cookies = await self.context.cookies()
        Path(cookies_file).parent.mkdir(parents=True, exist_ok=True)
        with open(cookies_file, 'w') as f:
            json.dump(cookies, f, indent=2)
        print(f"✅ Saved {len(cookies)} cookies to {cookies_file}")
    
    async def goto(self, url: str, wait_until='networkidle'):
        """访问页面"""
        print(f"🌐 Navigating to: {url}")
        response = await self.page.goto(url, wait_until=wait_until)
        print(f"✅ Loaded: {response.status} {response.url}")
        return response
    
    async def is_logged_in(self) -> bool:
        """检查是否已登录 Twitter"""
        await self.page.goto('https://twitter.com/home')
        await asyncio.sleep(2)
        
        # 检查 URL
        if 'login' in self.page.url:
            return False
        
        # 检查是否有主页元素
        try:
            await self.page.wait_for_selector('[data-testid="primaryColumn"]', timeout=5000)
            return True
        except PlaywrightTimeoutError:
            return False
    
    async def post_tweet(self, text: str) -> dict:
        """发布推文"""
        result = {'success': False, 'text': text}
        
        try:
            # 1. 点击发推按钮
            print("📝 Clicking compose button...")
            compose_btn = await self.page.wait_for_selector(
                '[data-testid="SideNav_NewTweet_Button"]',
                timeout=10000
            )
            await compose_btn.click()
            
            # 2. 等待编辑器出现
            print("⌨️  Waiting for editor...")
            editor = await self.page.wait_for_selector(
                '[data-testid="tweetTextarea_0"]',
                timeout=10000
            )
            
            # 3. 输入内容
            print(f"📝 Typing: {text[:50]}...")
            await editor.fill(text)
            await asyncio.sleep(0.5)
            
            # 4. 点击发布按钮
            print("🚀 Clicking post button...")
            post_btn = await self.page.wait_for_selector(
                '[data-testid="tweetButton"]',
                timeout=10000
            )
            await post_btn.click()
            
            # 5. 等待发布成功（通过 toast 或页面变化判断）
            print("⏳ Waiting for confirmation...")
            try:
                await self.page.wait_for_selector(
                    '[data-testid="toast"]',
                    timeout=5000
                )
                result['success'] = True
                print("✅ Tweet posted successfully!")
            except PlaywrightTimeoutError:
                # 检查是否还在编辑器
                if await self.page.locator('[data-testid="tweetTextarea_0"]').count() == 0:
                    result['success'] = True
                    print("✅ Tweet posted (editor closed)")
                else:
                    result['error'] = "Post button clicked but tweet may not have been posted"
                    print("⚠️  Tweet status uncertain")
            
            # 6. 截图保存
            screenshot_path = f"tweet_{asyncio.get_event_loop().time()}.png"
            await self.page.screenshot(path=screenshot_path)
            result['screenshot'] = screenshot_path
            
        except PlaywrightTimeoutError as e:
            result['error'] = f"Timeout: {str(e)}"
            print(f"❌ Timeout error: {e}")
        except Exception as e:
            result['error'] = str(e)
            print(f"❌ Error: {e}")
        
        return result
    
    async def get_user_tweets(self, username: str, count: int = 10) -> list:
        """获取用户推文"""
        tweets = []
        
        try:
            # 访问用户主页
            await self.page.goto(f'https://twitter.com/{username}')
            await self.page.wait_for_selector('article[data-testid="tweet"]', timeout=10000)
            
            # 获取推文
            tweet_elements = await self.page.locator('article[data-testid="tweet"]').all()
            
            for i, tweet in enumerate(tweet_elements[:count]):
                try:
                    # 提取文本
                    text_elem = await tweet.locator('[data-testid="tweetText"]').first
                    text = await text_elem.inner_text() if text_elem else ""
                    
                    # 提取时间
                    time_elem = await tweet.locator('time').first
                    time = await time_elem.get_attribute('datetime') if time_elem else ""
                    
                    tweets.append({
                        'index': i,
                        'text': text[:200],
                        'time': time,
                    })
                except Exception as e:
                    print(f"⚠️  Error parsing tweet {i}: {e}")
                    continue
                    
        except Exception as e:
            print(f"❌ Error getting tweets: {e}")
        
        return tweets
    
    async def search_tweets(self, query: str, count: int = 10) -> list:
        """搜索推文"""
        tweets = []
        
        try:
            # 搜索
            encoded_query = query.replace(' ', '%20')
            await self.page.goto(f'https://twitter.com/search?q={encoded_query}&src=typed_query&f=live')
            
            # 等待结果
            await self.page.wait_for_selector('article[data-testid="tweet"]', timeout=10000)
            
            # 获取推文
            tweet_elements = await self.page.locator('article[data-testid="tweet"]').all()
            
            for tweet in tweet_elements[:count]:
                try:
                    text_elem = await tweet.locator('[data-testid="tweetText"]').first
                    text = await text_elem.inner_text() if text_elem else ""
                    
                    author_elem = await tweet.locator('[data-testid="User-Names"] a').first
                    author = await author_elem.get_attribute('href') if author_elem else ""
                    
                    tweets.append({
                        'text': text[:200],
                        'author': author.replace('/', ''),
                    })
                except:
                    continue
                    
        except Exception as e:
            print(f"❌ Error searching: {e}")
        
        return tweets
    
    async def intercept_network(self):
        """网络拦截示例"""
        
        # 拦截图片请求，加速加载
        await self.page.route('**/*.{png,jpg,jpeg,gif,svg,webp}', lambda route: route.abort())
        
        # 监听 API 请求
        self.page.on('request', lambda request: 
            print(f'📡 Request: {request.method} {request.url[:80]}') if 'api' in request.url else None
        )
        
        self.page.on('response', lambda response: 
            print(f'📨 Response: {response.status} {response.url[:80]}') if 'api' in response.url else None
        )


# ========== 使用示例 ==========

async def demo_post_tweet():
    """演示：发推"""
    print("=" * 60)
    print("🦞 Demo: Post Tweet")
    print("=" * 60)
    
    async with TwitterAutomator(headless=False, slow_mo=100) as bot:
        # 加载 cookies（如果存在）
        await bot.load_cookies('twitter_cookies.json')
        
        # 检查登录状态
        if not await bot.is_logged_in():
            print("❌ Not logged in. Please login manually.")
            # 这里可以添加登录逻辑
            return
        
        print("✅ Logged in")
        
        # 发推
        result = await bot.post_tweet("Hello from Playwright! 🦞 #Automation")
        print(f"\n📊 Result: {json.dumps(result, indent=2)}")
        
        # 保存 cookies
        await bot.save_cookies('twitter_cookies.json')


async def demo_get_tweets():
    """演示：获取推文"""
    print("\n" + "=" * 60)
    print("🦞 Demo: Get User Tweets")
    print("=" * 60)
    
    async with TwitterAutomator(headless=True) as bot:
        await bot.load_cookies('twitter_cookies.json')
        
        tweets = await bot.get_user_tweets('openclaw', count=5)
        
        print(f"\n📊 Found {len(tweets)} tweets:\n")
        for tweet in tweets:
            print(f"[{tweet['index']}] {tweet['text'][:100]}...")
            print(f"    🕐 {tweet['time']}\n")


async def demo_search():
    """演示：搜索"""
    print("\n" + "=" * 60)
    print("🦞 Demo: Search Tweets")
    print("=" * 60)
    
    async with TwitterAutomator(headless=True) as bot:
        await bot.load_cookies('twitter_cookies.json')
        await bot.intercept_network()  # 启用网络拦截
        
        tweets = await bot.search_tweets('AI agent', count=5)
        
        print(f"\n📊 Found {len(tweets)} tweets:\n")
        for tweet in tweets:
            print(f"@{tweet['author']}: {tweet['text'][:100]}...\n")


async def demo_advanced():
    """演示：高级功能"""
    print("\n" + "=" * 60)
    print("🦞 Demo: Advanced Features")
    print("=" * 60)
    
    async with TwitterAutomator(headless=False) as bot:
        await bot.load_cookies('twitter_cookies.json')
        
        # 启用网络拦截
        await bot.intercept_network()
        
        # 访问页面并执行 JS
        await bot.goto('https://twitter.com/openclaw')
        
        # 获取页面信息
        title = await bot.page.title()
        url = bot.page.url
        
        print(f"\n📄 Page Info:")
        print(f"   Title: {title}")
        print(f"   URL: {url}")
        
        # 执行自定义 JS
        follower_count = await bot.page.evaluate('''() => {
            // 尝试获取粉丝数
            const elements = document.querySelectorAll('a[href*="followers"]');
            for (let el of elements) {
                const text = el.textContent;
                if (text.includes('Followers')) {
                    return text;
                }
            }
            return 'Not found';
        }''')
        
        print(f"   Followers: {follower_count}")
        
        # 截图
        await bot.page.screenshot(path='profile.png', full_page=True)
        print(f"   📸 Screenshot saved: profile.png")


async def main():
    """主函数 - 选择演示"""
    import argparse
    
    parser = argparse.ArgumentParser(description='Playwright Twitter Demo')
    parser.add_argument('demo', choices=['post', 'tweets', 'search', 'advanced', 'all'])
    args = parser.parse_args()
    
    if args.demo == 'post' or args.demo == 'all':
        await demo_post_tweet()
    
    if args.demo == 'tweets' or args.demo == 'all':
        await demo_get_tweets()
    
    if args.demo == 'search' or args.demo == 'all':
        await demo_search()
    
    if args.demo == 'advanced' or args.demo == 'all':
        await demo_advanced()


if __name__ == '__main__':
    # 运行: python playwright_demo.py post
    # 或: python playwright_demo.py all
    
    if len(sys.argv) == 1:
        # 默认运行所有演示
        sys.argv.append('all')
    
    asyncio.run(main())
