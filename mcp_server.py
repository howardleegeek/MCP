#!/usr/bin/env python3
"""
Twitter Poster MCP Server
作为 MCP 工具使用
"""

import os
import sys

# If `python3` points to a different interpreter (e.g. Homebrew Python without deps),
# transparently re-exec into the repo venv when present.
_HERE = os.path.dirname(os.path.abspath(__file__))
_VENV_PY = os.path.join(_HERE, "venv", "bin", "python")
try:
    if os.path.exists(_VENV_PY) and os.path.realpath(sys.executable) != os.path.realpath(_VENV_PY):
        os.execv(_VENV_PY, [_VENV_PY] + sys.argv)
except Exception:
    pass

import asyncio
import json
from pathlib import Path

# 导入 poster
sys.path.insert(0, str(Path(__file__).parent))
from twitter_poster import TwitterPoster, TwitterJobQueue

# MCP 协议实现
class MCPServer:
    def __init__(self):
        self.poster = TwitterPoster()
        self.tools = {
            "post_tweet": self.handle_post_tweet,
            "post_thread": self.handle_post_thread,
            "get_config": self.handle_get_config,
            "check_status": self.handle_check_status,
            "recent_jobs": self.handle_recent_jobs,
        }
    
    def handle_post_tweet(self, params):
        """处理发推请求"""
        text = params.get("text", "")
        method = params.get("method", "auto")
        reply_to = params.get("reply_to")
        expected_handle = params.get("expected_handle")
        cdp_endpoint = params.get("cdp_endpoint")
        auth_state = params.get("auth_state")
        dry_run = bool(params.get("dry_run") or False)

        # Debug knobs (best-effort): these mirror CLI flags.
        if params.get("step_dumps"):
            os.environ["TWITTER_POSTER_STEP_DUMPS"] = "1"
        if params.get("step_dumps_fullpage"):
            os.environ["TWITTER_POSTER_STEP_DUMPS_FULLPAGE"] = "1"
        if params.get("viewport"):
            os.environ["TWITTER_POSTER_VIEWPORT"] = str(params.get("viewport"))
        if params.get("device_scale_factor") is not None:
            os.environ["TWITTER_POSTER_DEVICE_SCALE_FACTOR"] = str(params.get("device_scale_factor"))
        if params.get("agent_fallback"):
            os.environ["TWITTER_POSTER_AGENT_FALLBACK"] = "1"
        if params.get("agent_provider"):
            os.environ["TWITTER_POSTER_AGENT_PROVIDER"] = str(params.get("agent_provider"))
        if params.get("agent_model"):
            os.environ["TWITTER_POSTER_AGENT_MODEL"] = str(params.get("agent_model"))
        if params.get("agent_max_steps") is not None:
            os.environ["TWITTER_POSTER_AGENT_MAX_STEPS"] = str(params.get("agent_max_steps"))
        if params.get("agent_timeout_s") is not None:
            os.environ["TWITTER_POSTER_AGENT_TIMEOUT_S"] = str(params.get("agent_timeout_s"))
        if params.get("agent_fullpage"):
            os.environ["TWITTER_POSTER_AGENT_FULLPAGE"] = "1"
        
        if not text:
            return {"error": "text is required"}
        
        result = asyncio.run(
            self.poster.post(
                text,
                method=method,
                reply_to=reply_to,
                expected_handle=expected_handle,
                cdp_endpoint=cdp_endpoint,
                auth_state=auth_state,
                dry_run=dry_run,
            )
        )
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
            "methods": ["auto", "api", "cdp", "browser", "rapidapi"],
        }

    def handle_recent_jobs(self, params):
        """查看最近 jobs（用于核对已发推文 / 失败原因）。"""
        status = params.get("status", "posted")
        limit = int(params.get("limit", 20) or 20)
        queue_db = params.get("queue_db")  # optional path override
        q = TwitterJobQueue(Path(queue_db).expanduser()) if queue_db else TwitterJobQueue()
        st = (status or "").strip()
        if st.lower() == "all":
            st = ""
        return {"jobs": q.recent(status=st or None, limit=limit)}
    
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
                                        "method": {"type": "string", "enum": ["rapidapi", "api", "cdp", "browser", "auto"]},
                                        "reply_to": {"type": "string", "description": "Tweet ID to reply to"},
                                        "expected_handle": {"type": "string", "description": "Target @handle"},
                                        "cdp_endpoint": {"type": "string", "description": "CDP endpoint (for cdp method)"},
                                        "auth_state": {"type": "string", "description": "Playwright storage state (browser method)"},
                                        "dry_run": {"type": "boolean", "description": "Do not click Post/Reply"},
                                        "step_dumps": {"type": "boolean", "description": "Save step_* screenshots/HTML"},
                                        "step_dumps_fullpage": {"type": "boolean", "description": "Use fullPage screenshots for step dumps"},
                                        "viewport": {"type": "string", "description": "Viewport for browser method, e.g. 1600x900"},
                                        "device_scale_factor": {"type": "number", "description": "DPI scale for browser method, e.g. 2.0"},
                                        "agent_fallback": {"type": "boolean", "description": "Enable LLM visual fallback (OPENAI_API_KEY / KIMI_API_KEY or codex-cli/ollama local)"},
                                        "agent_provider": {"type": "string", "enum": ["auto", "openai", "moonshot", "codex-cli", "ollama"], "description": "Agent provider selection"},
                                        "agent_model": {"type": "string", "description": "Model name (OpenAI or Moonshot), e.g. gpt-4o-mini / moonshot-v1-8k-vision-preview"},
                                        "agent_max_steps": {"type": "integer", "description": "Max agent steps per recovery"},
                                        "agent_timeout_s": {"type": "integer", "description": "Agent timeout seconds per recovery"},
                                        "agent_fullpage": {"type": "boolean", "description": "Use fullPage screenshots for agent observations"}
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
                            },
                            {
                                "name": "recent_jobs",
                                "description": "List recent queue jobs",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {
                                        "status": {"type": "string", "description": "posted/failed/queued/in_progress/all"},
                                        "limit": {"type": "integer", "default": 20},
                                        "queue_db": {"type": "string", "description": "Optional queue sqlite path override"}
                                    }
                                }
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
                print(json.dumps(response, ensure_ascii=False), flush=True)
                
            except json.JSONDecodeError:
                error_response = {
                    "jsonrpc": "2.0",
                    "error": {"code": -32700, "message": "Parse error"}
                }
                print(json.dumps(error_response), flush=True)
            except Exception as e:
                error_response = {
                    "jsonrpc": "2.0",
                    "id": req_id if 'req_id' in locals() else None,
                    "error": {"code": -32603, "message": str(e)}
                }
                print(json.dumps(error_response), flush=True)


if __name__ == "__main__":
    server = MCPServer()
    server.run()
