# 🦞 Twitter Poster

专业 Twitter 发帖工具，支持多种后端。

## 功能特性

- ✅ **RapidAPI 模式** - 官方 API 接口（需要 Key）
- ✅ **Browser 模式** - 浏览器模拟（需要 Cookies）
- ✅ **自动选择** - 智能选择可用后端
- ✅ **推文串 (Thread)** - 批量发布推文串
- ✅ **配置管理** - 本地安全存储配置
- ✅ **操作日志** - 记录所有发帖历史

## 快速开始

### 1. 安装依赖

```bash
pip install httpx playwright
playwright install chromium
```

### 2. 配置 RapidAPI（推荐）

```bash
# 获取 RapidAPI Key
# 1. 访问 https://rapidapi.com
# 2. 搜索 "Twitter API"
# 3. 订阅免费套餐（100-500 请求/月）
# 4. 复制 X-RapidAPI-Key

# 配置
python twitter_poster.py config --rapidapi-key YOUR_KEY
```

### 3. 或使用 Browser 模式

```bash
# 手动登录 Twitter 获取 Cookies
# 1. 用浏览器登录 Twitter
# 2. 导出 Cookies 到 ~/.twitter-poster/twitter_cookies.json
```

## 使用示例

### 发一条推文

```bash
python twitter_poster.py post "Hello World! 🦞"
```

### 指定后端

```bash
# RapidAPI
python twitter_poster.py post "Hello" --method rapidapi

# Browser
python twitter_poster.py post "Hello" --method browser
```

### 发布推文串

```bash
# 准备多个文件
echo "推文 1" > tweet1.txt
echo "推文 2" > tweet2.txt
echo "推文 3" > tweet3.txt

# 发布
python twitter_poster.py thread tweet1.txt tweet2.txt tweet3.txt --delay 10
```

### 从文件发推

```bash
echo "这是一条推文内容" > post.txt
python twitter_poster.py file post.txt
```

## 命令参考

| 命令 | 说明 | 示例 |
|------|------|------|
| `config` | 配置 RapidAPI Key | `config --rapidapi-key XXX` |
| `show-config` | 显示配置 | `show-config` |
| `post` | 发推 | `post "Hello"` |
| `thread` | 发推文串 | `thread *.txt --delay 5` |
| `file` | 从文件发推 | `file post.txt` |
| `log` | 查看日志 | `log` |

## 配置

配置文件存储在 `~/.twitter-poster/config.json`：

```json
{
  "rapidapi_key": "your_key_here",
  "rapidapi_host": "twitter-api45.p.rapidapi.com"
}
```

## 日志

所有操作记录在 `~/.twitter-poster/posts.log`：

```
[2024-01-15 10:30:00] ✅ Posted via RapidAPI: Hello World! ...
[2024-01-15 10:35:00] ❌ RapidAPI error: HTTP 429
```

## Python API

```python
from twitter_poster import TwitterPoster
import asyncio

poster = TwitterPoster()

# 发帖
async def main():
    result = await poster.post("Hello World! 🦞")
    print(result)
    
    # 发推文串
    tweets = ["推文1", "推文2", "推文3"]
    results = await poster.post_thread(tweets, delay_seconds=10)

asyncio.run(main())
```

## 注意事项

1. **频率限制**
   - RapidAPI 免费套餐：100-500 请求/月
   - Twitter 官方限制：每小时 300 条推文
   - 建议每次发帖间隔 5-10 秒

2. **账号安全**
   - 不要在公共环境暴露 API Key
   - Cookies 文件权限设为 600
   - 使用 Browser 模式时注意 IP 被封

3. **错误处理**
   - 检查日志排查问题
   - 429 错误表示频率限制
   - 403 错误表示权限问题

## 故障排除

### RapidAPI 返回 429

```
❌ RapidAPI error: HTTP 429
```

**解决**: 免费额度用完，等待下个月或升级套餐

### Browser 模式显示未登录

```
❌ Not logged in. Please login manually first.
```

**解决**: 更新 Cookies 文件

### 推文超过 280 字符

```
❌ Tweet exceeds 280 characters
```

**解决**: 缩短推文或使用推文串

---

**Built with 🦞 by ClawGlasses**
