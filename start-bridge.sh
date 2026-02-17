#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"
echo "🦞 Twitter Poster MCP (HTTP Bridge)"
echo "==================================="
python3 bridge.py "$@"

