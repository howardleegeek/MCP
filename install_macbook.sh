#!/bin/bash
# MacBook 一键安装脚本

echo "🦞 Twitter Poster - MacBook 一键安装"
echo "======================================"
echo ""

# 颜色
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# 检查系统
if [[ "$OSTYPE" != "darwin"* ]]; then
    echo "${RED}❌ 此脚本仅适用于 macOS${NC}"
    exit 1
fi

echo "✅ 检测到 macOS"

# 检查依赖
echo ""
echo "📦 检查依赖..."

# Python
if ! command -v python3 &> /dev/null; then
    echo "${YELLOW}⚠️  未检测到 Python3，建议安装:${NC}"
    echo "   brew install python@3.11"
    exit 1
fi
PYTHON_VERSION=$(python3 --version | cut -d' ' -f2 | cut -d'.' -f1,2)
echo "✅ Python: $PYTHON_VERSION"

# Node.js
if ! command -v node &> /dev/null; then
    echo "${YELLOW}⚠️  未检测到 Node.js，建议安装:${NC}"
    echo "   brew install node"
    exit 1
fi
echo "✅ Node.js: $(node --version)"

# Git
if ! command -v git &> /dev/null; then
    echo "${YELLOW}⚠️  未检测到 Git，建议安装:${NC}"
    echo "   brew install git"
    exit 1
fi
echo "✅ Git: $(git --version | cut -d' ' -f3)"

echo ""
echo "🚀 开始安装..."

# 1. 安装 Codex CLI
echo ""
echo "📥 安装 Codex CLI..."
if ! command -v codex &> /dev/null; then
    npm install -g @openai/codex
    echo "✅ Codex CLI 安装完成"
else
    echo "✅ Codex CLI 已安装: $(codex --version)"
fi

# 2. 克隆项目
echo ""
echo "📥 下载 Twitter Poster..."
INSTALL_DIR="$HOME/clawglasses"
if [ -d "$INSTALL_DIR" ]; then
    echo "⚠️  目录已存在，更新代码..."
    cd "$INSTALL_DIR" && git pull
else
    git clone https://github.com/howardleegeek/clawglasses.git "$INSTALL_DIR"
fi
echo "✅ 代码已下载到: $INSTALL_DIR"

# 3. 安装 Python 依赖
echo ""
echo "📥 安装 Python 依赖..."
cd "$INSTALL_DIR/tools/twitter-poster"

# 创建虚拟环境
if [ ! -d "venv" ]; then
    python3 -m venv venv
fi

# 激活虚拟环境
source venv/bin/activate

# 安装依赖
pip install -q httpx playwright
playwright install chromium

echo "✅ Python 依赖安装完成"

# 4. 设置权限
echo ""
echo "🔧 设置权限..."
chmod +x *.py *.sh
echo "✅ 权限设置完成"

# 5. 创建快捷命令
echo ""
echo "🔧 创建快捷命令..."

SHELL_CONFIG=""
if [ -f "$HOME/.zshrc" ]; then
    SHELL_CONFIG="$HOME/.zshrc"
elif [ -f "$HOME/.bash_profile" ]; then
    SHELL_CONFIG="$HOME/.bash_profile"
fi

if [ -n "$SHELL_CONFIG" ]; then
    # 检查是否已添加
    if ! grep -q "Twitter Poster" "$SHELL_CONFIG"; then
        cat >> "$SHELL_CONFIG" << 'EOF'

# 🦞 Twitter Poster 快捷命令
alias tweet='cd ~/clawglasses/tools/twitter-poster && source venv/bin/activate && codex'
alias tweet-post='cd ~/clawglasses/tools/twitter-poster && source venv/bin/activate && python3 twitter_poster.py post'
alias tweet-config='cd ~/clawglasses/tools/twitter-poster && python3 twitter_poster.py config'
export PATH="$HOME/clawglasses/tools/twitter-poster:$PATH"
EOF
        echo "✅ 快捷命令已添加到 $(basename $SHELL_CONFIG)"
    else
        echo "✅ 快捷命令已存在"
    fi
fi

# 6. 创建 Codex 配置
echo ""
echo "🔧 创建 Codex 配置..."

cat > codex.md << EOF
---
mcpServers:
  twitter-poster:
    command: $HOME/clawglasses/tools/twitter-poster/venv/bin/python
    args:
      - $HOME/clawglasses/tools/twitter-poster/mcp_server.py
    env:
      HOME: $HOME
---

# Twitter Poster MCP

使用 twitter-poster MCP 工具发推。
EOF

echo "✅ Codex 配置已创建: codex.md"

echo ""
echo "======================================"
echo "${GREEN}✅ 安装完成!${NC}"
echo "======================================"
echo ""
echo "📝 下一步:"
echo ""
echo "1. 配置 RapidAPI Key:"
echo "   ${YELLOW}tweet-config --rapidapi-key YOUR_KEY${NC}"
echo ""
echo "   获取 Key: https://rapidapi.com → Twitter API"
echo ""
echo "2. 启动 Codex:"
echo "   ${YELLOW}tweet${NC}"
echo ""
echo "3. 或直接发推:"
echo "   ${YELLOW}tweet-post 'Hello World! 🦞'${NC}"
echo ""
echo "4. 重新加载 shell 配置:"
echo "   ${YELLOW}source $SHELL_CONFIG${NC}"
echo ""
echo "📚 详细文档:"
echo "   $INSTALL_DIR/tools/twitter-poster/MACBOOK_CODEX_GUIDE.md"
echo ""
