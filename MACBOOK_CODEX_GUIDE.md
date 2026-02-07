# MacBook + Codex CLI 部署指南

在 MacBook 上使用 OpenAI Codex CLI 运行 Twitter Poster MCP

---

## 📋 前提条件

- macOS 12+ (Monterey 或更新)
- Python 3.9+
- Node.js 18+ (用于 Codex CLI)
- Git

---

## 🚀 快速安装

### 1. 安装 Codex CLI

```bash
# 使用 npm 安装
npm install -g @openai/codex

# 或者使用 Homebrew
brew install codex

# 验证安装
codex --version
```

### 2. 配置 OpenAI API Key

```bash
# 设置环境变量
export OPENAI_API_KEY="your-api-key-here"

# 添加到 ~/.zshrc 永久保存
echo 'export OPENAI_API_KEY="your-api-key-here"' >> ~/.zshrc
source ~/.zshrc
```

### 3. 克隆项目

```bash
# 克隆到本地
git clone https://github.com/howardleegeek/clawglasses.git ~/clawglasses

# 或者只下载 Twitter Poster
cd ~/
git clone --depth 1 --filter=blob:none --sparse https://github.com/howardleegeek/clawglasses.git
cd clawglasses
git sparse-checkout set tools/twitter-poster
```

### 4. 安装 Python 依赖

```bash
cd ~/clawglasses/tools/twitter-poster

# 创建虚拟环境
python3 -m venv venv
source venv/bin/activate

# 安装依赖
pip install httpx playwright
playwright install chromium

# 可选：安装 stealth 插件
pip install playwright-stealth
```

---

## ⚙️ Codex 配置

### 创建 codex.md 配置文件

```bash
cd ~/clawglasses/tools/twitter-poster

cat > codex.md << 'EOF'
---
mcpServers:
  twitter-poster:
    command: /Users/$(whoami)/clawglasses/tools/twitter-poster/venv/bin/python
    args:
      - /Users/$(whoami)/clawglasses/tools/twitter-poster/mcp_server.py
    env:
      HOME: /Users/$(whoami)
      RAPIDAPI_KEY: "${RAPIDAPI_KEY}"
      RAPIDAPI_HOST: "twitter-api45.p.rapidapi.com"
---

# Twitter Poster MCP

使用 twitter-poster MCP 工具发推。

可用工具：
- post_tweet(text, method, reply_to) - 发布单条推文
- post_thread(tweets, delay_seconds) - 发布推文串
- get_config() - 获取配置
- check_status() - 检查状态

发帖方式：
- rapidapi: 使用 RapidAPI (推荐，稳定)
- browser: 使用浏览器模拟

示例：
- "帮我发一条推文说 Hello World"
- "发布推文串: 1. 介绍项目 2. 展示功能 3. 呼吁关注"
EOF
```

### 配置 RapidAPI Key

```bash
# 方法1: 环境变量
export RAPIDAPI_KEY="your-rapidapi-key"

# 方法2: 配置文件
cd ~/clawglasses/tools/twitter-poster
python3 twitter_poster.py config --rapidapi-key "your-key"
```

---

## 🎯 使用方法

### 启动 Codex

```bash
cd ~/clawglasses/tools/twitter-poster

codex

# 或者指定配置文件
codex --config codex.md
```

### 自然语言发推

```
> 帮我发一条推文说 Hello from my MacBook! 🦞

> 发布推文串：
> 1. 今天开始用 AI 自动化 Twitter
> 2. 测试 ClawGlasses 的 Twitter Poster
> 3. 效果很不错，推荐给大家

> 检查一下 Twitter Poster 的状态

> 用 Browser 模式发推：测试浏览器自动化
```

### 使用 Codex 命令

```bash
# 直接执行命令
codex "post a tweet saying 'Hello World'"

# 使用工具调用
codex --tools "post_tweet(text='Hello from Codex')"
```

---

## 🔧 高级配置

### 1. 创建快捷命令

```bash
# 添加到 ~/.zshrc
cat >> ~/.zshrc << 'EOF'

# Twitter Poster 快捷命令
alias tweet='cd ~/clawglasses/tools/twitter-poster && codex'
alias tweet-post='cd ~/clawglasses/tools/twitter-poster && python3 twitter_poster.py post'
alias tweet-config='cd ~/clawglasses/tools/twitter-poster && python3 twitter_poster.py config'
EOF

source ~/.zshrc

# 现在可以使用：
tweet                    # 启动 Codex
tweet-post "Hello"       # 快速发推
tweet-config --rapidapi-key XXX  # 配置
```

### 2. Automator 快捷方式

创建 macOS 快捷指令：

```bash
# 打开 Automator
open -a Automator

# 创建 "快速操作"
# 添加 "运行 Shell 脚本"
# 输入：
cd ~/clawglasses/tools/twitter-poster && python3 twitter_poster.py post "$1"

# 保存为 "发推"
# 在系统偏好设置 → 键盘 → 快捷键中配置
```

### 3. Alfred Workflow（如果使用 Alfred）

```bash
# 创建 Alfred Workflow
# Keyword: tweet
# Script:
cd ~/clawglasses/tools/twitter-poster
python3 twitter_poster.py post "{query}"
```

---

## 🛠️ 故障排除

### Codex 找不到 MCP Server

```bash
# 检查路径
which python3
ls -la ~/clawglasses/tools/twitter-poster/mcp_server.py

# 确保虚拟环境激活
source ~/clawglasses/tools/twitter-poster/venv/bin/activate

# 测试直接运行
python3 ~/clawglasses/tools/twitter-poster/mcp_server.py
```

### Playwright 浏览器安装失败

```bash
# 手动安装 Chromium
playwright install chromium

# 如果失败，尝试指定路径
PLAYWRIGHT_BROWSERS_PATH=0 playwright install chromium
```

### 权限问题

```bash
# 修复权限
chmod +x ~/clawglasses/tools/twitter-poster/*.py
chmod +x ~/clawglasses/tools/twitter-poster/*.sh

# 如果还是不行，尝试：
codesign --force --deep --sign - ~/clawglasses/tools/twitter-poster/venv/bin/python
```

### Python 版本

```bash
# 检查 Python 版本
python3 --version  # 需要 3.9+

# 如果使用 Homebrew Python
brew install python@3.11
export PATH="/opt/homebrew/opt/python@3.11/bin:$PATH"
```

---

## 📱 可选：Chrome 扩展

```bash
# 1. 图标转换（需要 ImageMagick 或 sips）
cd ~/clawglasses/tools/twitter-poster/chrome-extension/icons

# 使用 sips (macOS 自带)
sips -s format png icon16.svg --out icon16.png
sips -s format png icon48.svg --out icon48.png
sips -s format png icon128.svg --out icon128.png

# 或者使用 ImageMagick
# convert icon16.svg icon16.png

# 2. 加载扩展
# Chrome → 扩展程序 → 开发者模式 → 加载已解压
# 选择 ~/clawglasses/tools/twitter-poster/chrome-extension
```

---

## 🔄 更新维护

```bash
# 更新代码
cd ~/clawglasses
git pull

# 更新依赖
source venv/bin/activate
pip install --upgrade httpx playwright
playwright install chromium

# 更新 Codex
npm update -g @openai/codex
```

---

## 📝 示例工作流

### 日常发推

```bash
# 1. 打开终端
⌘ + Space → 输入 "Terminal"

# 2. 启动 Codex
tweet

# 3. 自然语言发推
> 发推：今天完成了 Twitter Poster 的 Mac 适配，测试成功！🦞

# 4. 检查状态
> 检查今天的发帖统计
```

### 批量发推

```bash
# 创建推文文件
cat > ~/tweets.txt << 'EOF'
推文1: 早上好！☀️
推文2: 今天分享一个有趣的发现
推文3: 感谢大家的关注
EOF

# 使用 Codex 批量发布
codex "读取 ~/tweets.txt 并发布为推文串，间隔 10 秒"
```

---

## 🎨 自定义配置

### 修改提示模板

编辑 `~/clawglasses/tools/twitter-poster/codex.md`：

```markdown
---
mcpServers:
  twitter-poster:
    command: ...
---

# 自定义提示

发推时自动添加签名：
- 在推文末尾添加 "🦞 via ClawGlasses"
- 如果推文超过 270 字符，提醒用户
- 建议使用 RapidAPI 模式
```

### 环境变量

```bash
# 添加到 ~/.zshrc
export TWITTER_POSTER_DEFAULT_METHOD="rapidapi"
export TWITTER_POSTER_AUTO_ADD_SIGNATURE="true"
export TWITTER_POSTER_LOG_LEVEL="INFO"
```

---

## 📚 相关链接

- **Codex CLI**: https://github.com/openai/codex
- **OpenAI Docs**: https://platform.openai.com/docs
- **RapidAPI**: https://rapidapi.com
- **Playwright**: https://playwright.dev/python/

---

**Ready to tweet from your MacBook! 🦞**

有问题随时问我。
