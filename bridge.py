#!/usr/bin/env python3
"""Twitter Poster MCP HTTP Bridge

Expose the stdio MCP server (mcp_server.py) over HTTP so it can be routed by the
existing MCP gateway (`~/Downloads/mcp-servers/gateway`).

Endpoints:
  - GET  /health
  - GET  /tools
  - POST /call   { "tool": "...", "args": {...} }
"""

from __future__ import annotations

import argparse
import json
import queue
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class MCPClient:
    def __init__(self, command: str, args: list[str]):
        self.proc = subprocess.Popen(
            [command] + args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._lock = threading.Lock()
        self._pending: dict[int, "queue.Queue[dict]"] = {}
        self._next_id = 1
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self.tools = []
        self._initialize()

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            line = (line or "").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            msg_id = msg.get("id")
            if msg_id is None:
                continue
            q = self._pending.pop(int(msg_id), None)
            if q:
                q.put(msg)

    def _send(self, payload: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None, timeout: int = 20) -> dict:
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
        q: "queue.Queue[dict]" = queue.Queue()
        self._pending[req_id] = q
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)
        try:
            return q.get(timeout=timeout)
        except queue.Empty:
            self._pending.pop(req_id, None)
            raise TimeoutError(method)

    def _initialize(self) -> None:
        self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}})
        # Some servers don't implement this (it's a notification in MCP). Best-effort.
        try:
            self.request("initialized", {})
        except Exception:
            pass
        tools = self.request("tools/list", {})
        self.tools = tools.get("result", {}).get("tools", [])

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        resp = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        return resp.get("result")  # already in MCP tool format


class BridgeHandler(BaseHTTPRequestHandler):
    client: MCPClient | None = None

    def _send_json(self, data, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            tools_count = len(self.client.tools) if self.client else 0
            return self._send_json({"ok": True, "server": "twitter-poster-mcp", "tools_count": tools_count})
        if self.path == "/tools":
            return self._send_json({"tools": (self.client.tools if self.client else [])})
        return self._send_json({"error": "not found"}, status=404)

    def do_POST(self) -> None:
        if self.path != "/call":
            return self._send_json({"error": "not found"}, status=404)
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8")
        try:
            payload = json.loads(body) if body else {}
        except Exception:
            return self._send_json({"error": "invalid json"}, status=400)

        name = payload.get("tool") or payload.get("name")
        args = payload.get("args") or payload.get("arguments") or {}
        if not name:
            return self._send_json({"error": "missing tool name"}, status=400)
        try:
            result = self.client.call_tool(str(name), dict(args) if isinstance(args, dict) else {})
            return self._send_json({"ok": True, "result": result})
        except Exception as exc:
            return self._send_json({"ok": False, "error": str(exc)}, status=500)

    def log_message(self, format, *args) -> None:
        # Silence default HTTP logs (these bridges can be chatty).
        return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=7337)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    here = Path(__file__).resolve().parent
    server_path = str(here / "mcp_server.py")

    client = MCPClient("python3", [server_path])
    BridgeHandler.client = client

    server = ThreadingHTTPServer((args.host, int(args.port)), BridgeHandler)
    print(f"🦞 Twitter Poster MCP on http://{args.host}:{args.port}")
    print(f"Tools: {len(client.tools)}")
    server.serve_forever()


if __name__ == "__main__":
    main()

