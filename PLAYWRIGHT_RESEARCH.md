# Playwright 深度研究

## 📚 架构概览

Playwright 是由 Microsoft 开发的浏览器自动化库，支持 Python、Node.js、Java、C#。

### 核心架构

```
┌─────────────────────────────────────────────────────────────┐
│                    Playwright Library                       │
│  (Python/Node.js/Java/C#)                                   │
└──────────────────────┬──────────────────────────────────────┘
                       │ Protocol (WebSocket/stdio)
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                  Playwright Driver                          │
│              (Node.js-based)                                │
└──────────────────────┬──────────────────────────────────────┘
                       │ CDP / WebDriver BiDi / Custom Protocol
                       ▼
┌──────────┬──────────┬──────────┬──────────┬─────────────────┐
│  Chrome  │ Firefox  │  Safari  │  Edge    │   Chromium      │
│   (CDP)  │ (Juggler)│(WebKit)  │  (CDP)   │   (CDP)         │
└──────────┴──────────┴──────────┴──────────┴─────────────────┘
```

### 协议层

1. **CDP (Chrome DevTools Protocol)** - Chrome/Chromium/Edge
2. **Juggler** - Firefox (Firefox PNP)
3. **WebKit Protocol** - Safari
4. **WebDriver BiDi** - 未来标准

---

## 🔍 核心组件分析

### 1. Browser (浏览器实例)

```python
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        # 启动浏览器
        browser = await p.chromium.launch(
            headless=False,  # 是否无头
            args=['--disable-gpu']  # 启动参数
        )
        
        # 创建新页面
        page = await browser.new_page()
        
        # 操作...
        await page.goto('https://example.com')
        
        # 关闭
        await browser.close()
```

**关键源码逻辑** (playwright/driver):
```javascript
// packages/playwright-core/src/server/chromium/chromium.ts
async launch(options) {
  const browser = await this._innerLaunch();
  await browser._init();
  return browser;
}
```

### 2. Context (浏览器上下文)

Context 是隔离的浏览会话，相当于隐私窗口：

```python
# 创建隔离上下文
context = await browser.new_context(
    viewport={'width': 1280, 'height': 720},
    user_agent='Custom Agent',
    locale='zh-CN',
    timezone_id='Asia/Shanghai',
    permissions=['geolocation'],
    geolocation={'latitude': 39.9042, 'longitude': 116.4074},
    color_scheme='dark',
)

# 每个 Context 有独立的:
# - Cookies
# - localStorage
# - Cache
# - Service Workers

# 创建多个页面
page1 = await context.new_page()
page2 = await context.new_page()
```

### 3. Page (页面)

核心操作对象：

```python
# 导航
await page.goto('https://twitter.com', 
    wait_until='networkidle',  # load/domcontentloaded/networkidle
    timeout=30000
)

# 元素操作
await page.click('button#submit')
await page.fill('input[name="username"]', 'howard')
await page.select_option('select#country', 'China')

# 等待
await page.wait_for_selector('.tweet', timeout=5000)
await page.wait_for_load_state('networkidle')

# 截图
await page.screenshot(path='screenshot.png', full_page=True)

# PDF
await page.pdf(path='page.pdf')

# 执行 JS
result = await page.evaluate('() => document.title')

# 监听事件
page.on('dialog', lambda dialog: dialog.accept())
page.on('console', lambda msg: print(msg.text))
page.on('request', lambda req: print(req.url))
```

---

## 🧠 选择器引擎

Playwright 支持多种选择器：

```python
# CSS 选择器
await page.click('button.submit')

# XPath
await page.click('xpath=//button[@class="submit"]')

# Text 选择器
await page.click('text=Submit')
await page.click('text=/Submit/i')  # 正则

# Role 选择器 (ARIA)
await page.click('role=button[name="Submit"]')

# Test ID
await page.click('data-testid=tweet-button')

# 链式选择器
await page.click('nav >> text=Home')  # nav 下的 Home 文本

#  nth-child
await page.click('.tweet:nth-child(3)')
```

**内部实现** (playwright-core):
```javascript
// 解析选择器 → 查询元素
function parseSelector(selector) {
  if (selector.startsWith('text=')) {
    return { engine: 'text', body: selector.slice(5) };
  }
  if (selector.startsWith('xpath=')) {
    return { engine: 'xpath', body: selector.slice(6) };
  }
  return { engine: 'css', body: selector };
}
```

---

## ⚡ 自动等待机制

Playwright 的核心优势：**自动等待元素可操作**

```python
# 自动执行以下步骤：
await page.click('button')

# 1. 等待元素出现在 DOM 中
# 2. 等待元素可见 (visibility)
# 3. 等待元素启用 (enabled)
# 4. 等待元素停止移动 (stable)
# 5. 滚动到视图中
# 6. 执行点击
```

对比 Selenium:
```python
# Selenium - 手动等待
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

wait = WebDriverWait(driver, 10)
element = wait.until(EC.element_to_be_clickable((By.CSS, 'button')))
element.click()

# Playwright - 自动等待
await page.click('button')  # 一行搞定
```

---

## 🔐 反检测机制

### 1. Stealth 模式

```python
# 隐藏自动化特征
browser = await p.chromium.launch_persistent_context(
    user_data_dir='/path/to/profile',
    args=[
        '--disable-blink-features=AutomationControlled',
    ]
)

# 修改 navigator.webdriver
await page.add_init_script('''
    Object.defineProperty(navigator, 'webdriver', {
        get: () => undefined
    });
''')
```

### 2. 指纹伪装

```python
context = await browser.new_context(
    viewport={'width': 1920, 'height': 1080},
    user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
    locale='en-US',
    timezone_id='America/New_York',
    geolocation={'latitude': 40.7128, 'longitude': -74.0060},
    permissions=['notifications'],
    color_scheme='light',
    reduced_motion='no-preference',
    
    # 更高级
    extra_http_headers={
        'Accept-Language': 'en-US,en;q=0.9'
    }
)
```

---

## 📡 网络拦截

```python
# 拦截请求
async def handle_route(route, request):
    if request.resource_type == 'image':
        await route.abort()  # 屏蔽图片
    elif 'api' in request.url:
        await route.fulfill(
            status=200,
            content_type='application/json',
            body='{"mocked": true}'
        )
    else:
        await route.continue_()

await page.route('**/*', handle_route)

# 监听所有请求
page.on('request', lambda request: print(f'>> {request.method} {request.url}'))
page.on('response', lambda response: print(f'<< {response.status} {response.url}'))

# 等待特定请求
async with page.expect_request('**/api/tweets') as req:
    await page.click('button.load-more')
request = await req.value
```

---

## 🎭 高级用法

### 1. 多浏览器并行

```python
import asyncio

async def scrape(browser_type, url):
    browser = await browser_type.launch()
    page = await browser.new_page()
    await page.goto(url)
    title = await page.title()
    await browser.close()
    return title

async def main():
    async with async_playwright() as p:
        results = await asyncio.gather(
            scrape(p.chromium, 'https://example.com'),
            scrape(p.firefox, 'https://example.com'),
            scrape(p.webkit, 'https://example.com'),
        )
        print(results)
```

### 2. 移动端模拟

```python
# 模拟 iPhone
iphone = p.devices['iPhone 13 Pro']
context = await browser.new_context(**iphone)
page = await context.new_page()

# 触摸事件
await page.tap('button')
await page.swipe({'x': 100, 'y': 200}, {'x': 100, 'y': 100})
```

### 3. 文件上传下载

```python
# 上传
await page.set_input_files('input[type="file"]', ['photo.jpg', 'doc.pdf'])

# 下载
async with page.expect_download() as download_info:
    await page.click('button#download')
download = await download_info.value
await download.save_as('/path/to/save.pdf')
```

### 4. 弹窗处理

```python
# 自动处理
page.on('dialog', lambda dialog: asyncio.create_task(dialog.accept()))

# 手动处理
dialog = await page.wait_for_event('dialog')
await dialog.accept('输入的值')
# await dialog.dismiss()
```

---

## 🔧 调试技巧

```python
# 1. 可视化调试
await page.pause()  # 打开 Playwright Inspector

# 2. 慢动作
browser = await p.chromium.launch(slow_mo=100)  # 每步延迟 100ms

# 3. 视频录制
context = await browser.new_context(
    record_video_dir='videos/',
    record_video_size={'width': 1280, 'height': 720}
)

# 4. 追踪
await context.tracing.start(screenshots=True, snapshots=True)
# ... 操作 ...
await context.tracing.stop(path='trace.zip')
# 打开: npx playwright show-trace trace.zip

# 5. 日志
page.on('console', lambda msg: print(f'{msg.type}: {msg.text}'))
page.on('pageerror', lambda err: print(f'Page error: {err}'))
```

---

## 🆚 对比分析

| 特性 | Playwright | Selenium | Puppeteer |
|------|-----------|----------|-----------|
| **语言** | Python/Node/Java/C# | Python/Java/JS | Node.js |
| **浏览器** | Chromium/Firefox/WebKit | All | Chromium only |
| **自动等待** | ✅ 内置 | ❌ 手动 | ✅ 部分 |
| **多页面** | ✅ 优秀 | ⚠️ 一般 | ✅ 好 |
| **移动端** | ✅ 设备库 | ⚠️ 需配置 | ⚠️ 有限 |
| **稳定性** | ⭐⭐⭐⭐⭐ | ⭐⭐⭐ | ⭐⭐⭐⭐ |
| **速度** | ⭐⭐⭐⭐⭐ | ⭐⭐⭐ | ⭐⭐⭐⭐ |
| **社区** | 增长快 | 最大 | Google |

---

## 💡 最佳实践

### 1. 复用浏览器实例

```python
# ❌ 不好
for url in urls:
    browser = await p.chromium.launch()  # 每次都启动
    page = await browser.new_page()
    await page.goto(url)
    await browser.close()

# ✅ 好
browser = await p.chromium.launch()
for url in urls:
    page = await browser.new_page()
    await page.goto(url)
    await page.close()
await browser.close()
```

### 2. 错误处理

```python
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

try:
    await page.click('button', timeout=5000)
except PlaywrightTimeoutError:
    print('Element not found or not clickable')
except Exception as e:
    print(f'Unexpected error: {e}')
```

### 3. 资源清理

```python
# 使用上下文管理器
async with async_playwright() as p:
    browser = await p.chromium.launch()
    try:
        page = await browser.new_page()
        await page.goto('https://example.com')
    finally:
        await browser.close()
```

---

## 🎯 在 Twitter Poster 中的应用

```python
# twitter_poster.py 中的 Browser 模式

async def post_browser(self, text: str, cookies_file: str = None):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        
        try:
            context = await browser.new_context()
            
            # 加载 cookies
            if Path(cookies_file).exists():
                with open(cookies_file) as f:
                    cookies = json.load(f)
                await context.add_cookies(cookies)
            
            page = await context.new_page()
            
            # 访问 Twitter
            await page.goto('https://twitter.com/home')
            
            # 检查登录状态
            if 'login' in page.url:
                return {"error": "Not logged in"}
            
            # 发推流程
            await page.click('[data-testid="SideNav_NewTweet_Button"]')
            await page.fill('[data-testid="tweetTextarea_0"]', text)
            await page.click('[data-testid="tweetButton"]')
            
            # 验证成功
            success = await page.locator('[data-testid="toast"]').count() > 0
            
            return {"success": success}
            
        finally:
            await browser.close()
```

---

## 📚 核心源码目录 (playwright-python)

```
playwright/
├── sync_api/           # 同步 API 包装
├── async_api/          # 异步 API 包装  
├── _impl/              # 内部实现
│   ├── _api_types.py   # 类型定义
│   ├── _browser.py     # Browser 实现
│   ├── _browser_context.py
│   ├── _page.py        # Page 实现
│   ├── _frame.py       # Frame 处理
│   ├── _locator.py     # 选择器引擎
│   ├── _network.py     # 网络拦截
│   └── _connection.py  # WebSocket 连接
└── driver/             # Node.js driver
    └── package/        # playwright-core
        ├── lib/
        │   ├── server/     # 服务器端实现
        │   ├── client/     # 客户端协议
        │   └── utils/      # 工具函数
        └── bin/            # 浏览器管理
```

---

## 🔗 相关资源

- **官方文档**: https://playwright.dev/python/
- **GitHub**: https://github.com/microsoft/playwright-python
- **API 参考**: https://playwright.dev/python/docs/api/class-playwright
- **最佳实践**: https://playwright.dev/python/docs/best-practices

---

**结论**: Playwright 是目前最先进的浏览器自动化工具，自动等待机制、多浏览器支持、稳定性都优于 Selenium。特别适合 Twitter 这类需要高可靠性、反检测的场景。

**推荐**: Twitter Poster 项目中使用 Playwright 作为 Browser 模式的后端是正确选择。
