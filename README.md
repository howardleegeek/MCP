# 🦞 Twitter Poster

专业 Twitter 发帖工具，支持多种后端。

## 功能特性

- ✅ **RapidAPI 模式** - 官方 API 接口（需要 Key）
- ✅ **Browser 模式** - 浏览器模拟（需要 Cookies）
- ✅ **CDP 模式** - 直连已登录 Chrome（稳定、不弹窗）
- ✅ **无人值守队列** - SQLite job queue + worker + 退避重试
- ✅ **Hybrid 模式** - 关键步骤失败时自动启用 LLM 视觉恢复（可选）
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

# CDP (推荐): 复用已登录 Chrome，避免弹窗/扩展断连
python3 twitter_poster.py post "Hello" --method cdp --cdp-endpoint http://127.0.0.1:9222
```

### 指纹浏览器接入（可选）

如果你用 **MoreLogin / AdsPower** 这类指纹浏览器，每个账号可以绑定一个 profile，然后 `--method cdp` 会自动：
1) start profile（可选 headless）
2) 拿到 debugPort / ws endpoint
3) Playwright `connect_over_cdp(...)` 执行发帖

配置方式：在 `~/.twitter-poster/accounts.json` 给账号加字段（示例）：

```json
[
  {
    "handle": "@UBSPHONE",
    "method": "cdp",
    "enabled": true,

    "fp_provider": "morelogin",
    "fp_profile_id": "1993240903193203",
    "fp_base_url": "http://127.0.0.1:40000",
    "fp_headless": true,
    "fp_cdp_evasion": true,
    "fp_auto_stop": false
  }
]
```

用法（不需要再传 `--cdp-endpoint`）：

```bash
python3 twitter_poster.py post "Hello" --method cdp --expected-handle @UBSPHONE
```

无弹窗策略：默认会用 headless 启动指纹浏览器；如果你的 MoreLogin 版本不支持 headless（<2.36.0），会直接失败而不会自动降级到弹窗模式（如需允许 headed fallback，设置 `TWITTER_POSTER_FP_ALLOW_HEADED=1`）。

安全策略：默认只允许 loopback（127.0.0.1/localhost/::1）CDP 端点；如确实要连远端，需显式设置 `TWITTER_POSTER_ALLOW_REMOTE_CDP=1`（不推荐）。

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

### Hybrid: LLM 视觉 fallback（全自动，无需人工参与）

当 X UI selector 变化导致关键步骤失败时，自动启用 LLM 视觉代理恢复（只在失败时调用）。

前置：
- 可选：设置 `OPENAI_API_KEY` / `KIMI_API_KEY`；如果你没有 API credits，也可以用 `--agent-provider codex-cli`（走 codex login 的 ChatGPT 配额）或 `--agent-provider ollama`（本地模型）

用法：
```bash
python3 twitter_poster.py post "Hello" --method cdp --agent-fallback

# 可选调参
python3 twitter_poster.py post "Hello" --method cdp --agent-fallback \
  --agent-model gpt-4o-mini --agent-max-steps 6 --agent-timeout-s 45

# 使用 Kimi/Moonshot（推荐 vision preview）
KIMI_API_KEY=sk-... python3 twitter_poster.py post "Hello" --method cdp --agent-fallback --agent-provider moonshot \
  --agent-model moonshot-v1-8k-vision-preview

# 使用 Codex CLI（走 ChatGPT 登录，不需要 OpenAI API credits；但更慢）
python3 twitter_poster.py post "Hello" --method cdp --agent-fallback --agent-provider codex-cli

# 使用本地 Ollama（真正 0 云端费用；需要本地跑 vision 模型）
# 1) 安装并启动服务（一次性）
#    brew install ollama
#    brew services start ollama
# 2) 拉取一个 vision 模型（一次性，体积较大）
#    ollama pull llava
# 3) 使用
OLLAMA_MODEL=llava python3 twitter_poster.py post "Hello" --method cdp --agent-fallback --agent-provider ollama
```

Agent 运行时会写 trace 到 `~/.twitter-poster/traces/YYYYMMDD/`，用于后续 prompt/策略训练。

### 队列系统（无人值守）

```bash
# 入队
python3 twitter_poster.py enqueue "Hello" --method cdp

# 跑 worker（可加 --agent-fallback 增强鲁棒性）
python3 twitter_poster.py worker --agent-fallback
```

### 审计与清理（debug/step/traces 缓存）

```bash
# 看最近 posted jobs
python3 twitter_poster.py recent --limit 20

# 预览删除 7 天前的 debug/step 文件
python3 twitter_poster.py cleanup-artifacts --days 7

# 真删
python3 twitter_poster.py cleanup-artifacts --days 7 --apply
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
| `enqueue` | 加入无人值守队列 | `enqueue "Hello" --method cdp` |
| `worker` | 运行队列执行器 | `worker --agent-fallback` |
| `queue-stats` | 队列统计 | `queue-stats` |
| `recent` | 最近 jobs 审计 | `recent --limit 20` |
| `cleanup-artifacts` | 清理截图/HTML 缓存 | `cleanup-artifacts --days 7 --apply` |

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
