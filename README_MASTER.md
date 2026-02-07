# Twitter Poster 🦞

[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![MCP](https://img.shields.io/badge/MCP-Compatible-green.svg)](https://modelcontextprotocol.io/)

专业的 Twitter 发帖工具，支持多种后端：RapidAPI、Browser 模拟、增强反检测。

---

## 🚀 快速开始

### 安装

```bash
# 方式1: 一键安装
bash install.sh

# 方式2: pip 安装
pip install twitter-poster

# 方式3: 手动安装
git clone https://github.com/howardleegeek/clawglasses.git
cd clawglasses/tools/twitter-poster
pip install -r requirements.txt
```

### 配置

```bash
# 配置 RapidAPI Key（推荐）
python twitter_poster.py config --rapidapi-key YOUR_KEY

# 获取 Key: https://rapidapi.com → 搜索 "Twitter API"
```

### 发推

```bash
# 单条推文
python twitter_poster.py post "Hello World! 🦞"

# Python API
from twitter_poster import TwitterPoster
poster = TwitterPoster()
poster.post("Hello World! 🦞")
```

---

## 📦 功能特性

| 功能 | RapidAPI | Browser | Stealth |
|------|---------|---------|---------|
| **稳定性** | ⭐⭐⭐⭐⭐ | ⭐⭐⭐ | ⭐⭐⭐⭐ |
| **易用性** | ⭐⭐⭐⭐⭐ | ⭐⭐⭐ | ⭐⭐⭐ |
| **反检测** | ✅ 天然免疫 | ❌ 易检测 | ✅ 增强 |
| **成本** | 免费/付费 | 免费 | 免费 |
| **速度** | 快 | 慢 | 慢 |

**推荐**: RapidAPI 模式（不会被 Twitter 检测，最稳定）

---

## 🎯 使用场景

### 轻度使用 (< 100 条/月)
```bash
# RapidAPI 免费套餐足够
python twitter_poster.py post "内容"
```

### 中度使用 (100-1000 条/月)
```bash
# RapidAPI + Browser 备用
python twitter_poster.py post "内容" --method auto
```

### 重度使用 (> 1000 条/月)
```bash
# 建议 Twitter API v2 ($100/月) + 多账号
```

---

## 📂 项目结构

```
twitter-poster/
├── README.md                 # 本文件
├── requirements.txt          # Python 依赖
├── setup.py                  # pip 安装配置
├── Dockerfile                # Docker 支持
├── install.sh                # 一键安装脚本
│
├── twitter_poster.py         # 主程序（CLI）
├── mcp_server.py             # MCP 服务器
├── twitter_stealth.py        # 增强反检测版
├── playwright_demo.py        # Playwright 演示
│
├── chrome-extension/         # Chrome 扩展
│   ├── manifest.json
│   ├── popup/
│   └── ...
│
└── docs/                     # 文档
    ├── MACBOOK_CODEX_GUIDE.md
    ├── TROUBLESHOOTING.md
    └── PLAYWRIGHT_RESEARCH.md
```

---

## 🔌 MCP 集成

与 Claude Desktop / Codex CLI 集成：

```bash
# 启动 MCP 服务器
python mcp_server.py
```

配置 Claude Desktop：
```json
{
  "mcpServers": {
    "twitter-poster": {
      "command": "python3",
      "args": ["/path/to/mcp_server.py"]
    }
  }
}
```

自然语言发推：
```
> 帮我发一条推文说 Hello World
> 发布推文串介绍 ClawGlasses 项目
```

---

## 🖥️ Chrome 扩展

浏览器内一键发推：

1. 打开 `chrome://extensions/`
2. 开启"开发者模式"
3. 加载 `chrome-extension/` 文件夹
4. 点击图标使用

功能：
- 快速发推
- 推文串 (Thread)
- 右键菜单
- 使用统计

---

## 🛠️ 高级用法

### 批量发推

```bash
# 从文件读取
python twitter_poster.py file tweets.txt

# 推文串
python twitter_poster.py thread tweet1.txt tweet2.txt --delay 10
```

### Python API

```python
import asyncio
from twitter_poster import TwitterPoster

async def main():
    poster = TwitterPoster()
    
    # 单条
    result = await poster.post("Hello!")
    
    # 批量
    tweets = ["推文1", "推文2", "推文3"]
    results = await poster.post_thread(tweets, delay_seconds=10)

asyncio.run(main())
```

### 自动切换方案

```bash
bash post_with_fallback.sh "推文内容"
# 自动尝试 RapidAPI → Browser → 其他方案
```

---

## 📖 文档

- [详细文档](docs/README.md)
- [MacBook + Codex 指南](docs/MACBOOK_CODEX_GUIDE.md)
- [问题排查](docs/TROUBLESHOOTING.md)
- [Playwright 研究](docs/PLAYWRIGHT_RESEARCH.md)
- [API 参考](docs/API.md)

---

## 🐛 常见问题

**Q: 为什么 Browser 模式发推失败？**  
A: Twitter 加强了反爬虫。建议使用 RapidAPI 模式，或尝试 `twitter_stealth.py` 增强版。

**Q: RapidAPI 免费额度多少？**  
A: 通常 100-500 请求/月，足够轻度使用。

**Q: 会被封号吗？**  
A: RapidAPI 模式不会，Browser 模式有低风险。建议控制频率（间隔 5-10 分钟）。

---

## 📝 更新日志

### v1.0.0
- ✅ 基础发推功能
- ✅ RapidAPI / Browser 双模式
- ✅ 增强反检测 (Stealth)
- ✅ MCP 服务器支持
- ✅ Chrome 扩展
- ✅ 完整文档

---

## 🤝 贡献

欢迎提交 Issue 和 PR！

---

## 📄 许可证

MIT License - 详见 [LICENSE](../../LICENSE)

---

**Built with 🦞 by ClawGlasses**

Part of the [ClawGlasses](https://clawglasses.com) ecosystem
