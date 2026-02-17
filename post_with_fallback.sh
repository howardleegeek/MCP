#!/bin/bash
# Twitter 发帖 - 多方案脚本
# 当一种方法失效时自动切换

echo "🦞 Twitter Poster - 多方案自动切换"
echo "====================================="
echo ""

TWEET_TEXT="$1"

if [ -z "$TWEET_TEXT" ]; then
    echo "用法: $0 '推文内容'"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$SCRIPT_DIR/venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="python3"
fi

# 方案 1: RapidAPI（推荐，最稳定）
echo "🔄 尝试方案 1: RapidAPI..."
$PY -c "
import asyncio
import sys
sys.path.insert(0, '.')
from twitter_poster import TwitterPoster

async def main():
    poster = TwitterPoster()
    result = await poster.post('$TWEET_TEXT', method='rapidapi')
    if 'error' not in result:
        print('✅ RapidAPI 成功')
        print(result)
        return True
    else:
        print('❌ RapidAPI 失败:', result.get('error'))
        return False

success = asyncio.run(main())
sys.exit(0 if success else 1)
"

if [ $? -eq 0 ]; then
    echo "✅ 发帖成功！"
    exit 0
fi

echo ""
echo "🔄 方案 1 失败，尝试方案 2..."

# 方案 2: Browser + Stealth 模式
echo "🔄 尝试方案 2: Browser + Stealth..."
$PY -c "
import asyncio
import sys
sys.path.insert(0, '.')
from twitter_stealth import TwitterStealthPoster

async def main():
    async with TwitterStealthPoster() as bot:
        result = await bot.post_tweet('$TWEET_TEXT')
        if result.get('success'):
            print('✅ Stealth 成功')
            return True
        else:
            print('❌ Stealth 失败:', result.get('error'))
            return False

success = asyncio.run(main())
sys.exit(0 if success else 1)
"

if [ $? -eq 0 ]; then
    echo "✅ 发帖成功！"
    exit 0
fi

echo ""
echo "🔄 方案 2 失败，尝试方案 3..."

# 方案 3: 使用第三方 API 服务
echo "🔄 尝试方案 3: 第三方 API..."

# 你可以集成 tweetpik, rapidapi 其他 endpoint 等
echo "⚠️  方案 3 需要配置第三方 API"

# 如果没有更多方案
echo ""
echo "❌ 所有方案均失败"
echo ""
echo "建议:"
echo "1. 检查 RapidAPI Key 是否有效"
echo "2. 使用 Browser 模式前确保已登录并导出 Cookies"
echo "3. 尝试手动在浏览器中发帖"
echo "4. 等待一段时间后重试（避免频率限制）"
