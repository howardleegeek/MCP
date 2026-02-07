#!/bin/bash
# Twitter Poster 一键安装脚本

echo "🦞 Twitter Poster 安装脚本"
echo "=========================="
echo ""

# 检查 Python
if ! command -v python3 &> /dev/null; then
    echo "❌ 需要 Python 3.8+"
    exit 1
fi

echo "✅ Python 版本: $(python3 --version)"

# 创建目录
INSTALL_DIR="$HOME/.local/bin"
CONFIG_DIR="$HOME/.twitter-poster"

mkdir -p "$INSTALL_DIR"
mkdir -p "$CONFIG_DIR"

# 复制脚本
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cp "$SCRIPT_DIR/twitter_poster.py" "$INSTALL_DIR/twitter-poster"
chmod +x "$INSTALL_DIR/twitter-poster"

echo ""
echo "✅ 安装完成!"
echo ""

# 检查 PATH
if [[ ":$PATH:" != *":$INSTALL_DIR:"* ]]; then
    echo "⚠️  需要将 $INSTALL_DIR 添加到 PATH"
    echo ""
    echo "运行以下命令:"
    echo "  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc"
    echo "  source ~/.bashrc"
    echo ""
fi

# 检查依赖
echo "📦 检查依赖..."

python3 -c "import httpx" 2>/dev/null || {
    echo "  安装 httpx..."
    pip3 install -q httpx
}

echo ""
echo "🚀 快速开始:"
echo ""
echo "1. 配置 RapidAPI Key:"
echo "   twitter-poster config --rapidapi-key YOUR_KEY"
echo ""
echo "2. 发一条推文测试:"
echo "   twitter-poster post 'Hello World! 🦞'"
echo ""
echo "3. 查看配置:"
echo "   twitter-poster show-config"
echo ""
