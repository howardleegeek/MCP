# Twitter Poster Examples

## 示例 1: 快速发帖

```bash
# 配置
python twitter_poster.py config --rapidapi-key YOUR_KEY

# 发帖
python twitter_poster.py post "Hello from ClawGlasses! 🦞"
```

## 示例 2: 推文串

```bash
# 创建推文文件
cat > thread.txt << 'EOF'
推文 1: 介绍项目 🦞
推文 2: 展示功能
推文 3: 呼吁行动
EOF

# 分行保存
split -l 1 thread.txt tweet_

# 发布
python twitter_poster.py thread tweet_* --delay 10
```

## 示例 3: Python API

```python
from twitter_poster import TwitterPoster
import asyncio

async def main():
    poster = TwitterPoster()
    
    # 单条
    result = await poster.post("Hello World!")
    print(result)
    
    # 批量
    tweets = [
        "推文 1",
        "推文 2", 
        "推文 3"
    ]
    results = await poster.post_thread(tweets, delay_seconds=5)
    print(f"成功: {len([r for r in results if 'error' not in r])}")

asyncio.run(main())
```

## 示例 4: MCP 调用

```json
{
  "method": "tools/call",
  "params": {
    "name": "post_tweet",
    "arguments": {
      "text": "Hello from MCP! 🦞",
      "method": "rapidapi"
    }
  },
  "id": 1
}
```
