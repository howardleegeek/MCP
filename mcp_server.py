#!/usr/bin/env python3
"""
Twitter Poster MCP Server
作为 MCP 工具使用
"""

import asyncio
import json
import sys
from pathlib import Path

# 导入 poster
sys.path.insert(0, str(Path(__file__).parent))
from twitter_poster import TwitterPoster

# MCP 协议实现
class MCPServer:
    def __init__(self):
        self.poster = TwitterPoster()
        self.tools = {
            "post_tweet": self.handle_post_tweet,
            "post_thread": self.handle_post_thread,
            "get_config": self.handle_get_config,
            "check_status": self.handle_check_status,
        }
    
    def handle_post_tweet(self, params):
        """处理发推请求"""
        text = params.get("text", "")
        method = params.get("method", "auto")
        reply_to = params.get("reply_to")
        
        if not text:
            return {"error": "text is required"}
        
        result = asyncio.run(self.poster.post(text, method, reply_to))
        return result
    
    def handle_post_thread(self, params):
        """处理推文串请求"""
        tweets = params.get("tweets", [])
        delay = params.get("delay_seconds", 5)
        
        if not tweets:
            return {"error": "tweets list is required"}
        
        results = asyncio.run(self.poster.post_thread(tweets, delay))
        return {"results": results}
    
    def handle_get_config(self, params):
        """获取配置"""
        return {
            "rapidapi_configured": bool(self.poster.rapidapi_key),
            "rapidapi_host": self.poster.rapidapi_host,
        }
    
    def handle_check_status(self, params):
        """检查状态"""
        return {
            "status": "ok",
            "rapidapi": bool(self.poster.rapidapi_key),
            "methods": ["rapidapi", "browser"] if self.poster.rapidapi_key else ["browser"],
        }
    
    def run(self):
        """运行 MCP 服务器 (stdio 模式)"""
        print("🦞 Twitter Poster MCP Server started", file=sys.stderr)
        
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            
            try:
                request = json.loads(line)
                method = request.get("method", "")
                params = request.get("params", {})
                req_id = request.get("id")
                
                # 处理请求
                if method in self.tools:
                    result = self.tools[method](params)
                elif method == "initialize":
                    result = {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "twitter-poster", "version": "1.0.0"}
                    }
                elif method == "tools/list":
                    result = {
                        "tools": [
                            {
                                "name": "post_tweet",
                                "description": "Post a tweet",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {
                                        "text": {"type": "string", "description": "Tweet content"},
                                        "method": {"type": "string", "enum": ["rapidapi", "browser", "auto"]},
                                        "reply_to": {"type": "string", "description": "Tweet ID to reply to"}
                                    },
                                    "required": ["text"]
                                }
                            },
                            {
                                "name": "post_thread",
                                "description": "Post a thread of tweets",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {
                                        "tweets": {"type": "array", "items": {"type": "string"}},
                                        "delay_seconds": {"type": "integer", "default": 5}
                                    },
                                    "required": ["tweets"]
                                }
                            },
                            {
                                "name": "get_config",
                                "description": "Get current configuration",
                                "inputSchema": {"type": "object"}
                            },
                            {
                                "name": "check_status",
                                "description": "Check server status",
                                "inputSchema": {"type": "object"}
                            }
                        ]
                    }
                elif method == "tools/call":
                    tool_name = params.get("name")
                    tool_params = params.get("arguments", {})
                    if tool_name in self.tools:
                        result = self.tools[tool_name](tool_params)
                    else:
                        result = {"error": f"Unknown tool: {tool_name}"}
                else:
                    result = {"error": f"Unknown method: {method}"}
                
                # 发送响应
                response = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": result
                }
                print(json.dumps(response, ensure_ascii=False))
                
            except json.JSONDecodeError:
                error_response = {
                    "jsonrpc": "2.0",
                    "error": {"code": -32700, "message": "Parse error"}
                }
                print(json.dumps(error_response))
            except Exception as e:
                error_response = {
                    "jsonrpc": "2.0",
                    "id": req_id if 'req_id' in locals() else None,
                    "error": {"code": -32603, "message": str(e)}
                }
                print(json.dumps(error_response))


if __name__ == "__main__":
    server = MCPServer()
    server.run()
