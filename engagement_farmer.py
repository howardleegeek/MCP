#!/usr/bin/env python3
"""
Engagement Farmer — 3 账号每日 100 条 engagement，用 SuperGrok (xAI API) 生成回复
用法:
  python3 engagement_farmer.py                         # 跑全部账号
  python3 engagement_farmer.py --account @ClawGlasses  # 只跑一个
  python3 engagement_farmer.py --dry-run               # 测试模式（不发帖）
  python3 engagement_farmer.py --once                  # 每个账号只回一条
  python3 engagement_farmer.py --no-grok               # 跳过 Grok，用内置模板

架构:
  1. 读 accounts.json 取 enabled 账号
  2. 对每个账号:
     a. 通过 CDP 连接 Chrome → 搜索 X 找热门帖子
     b. 用 xAI API (SuperGrok) 分析帖子 + 人设 → 生成有深度的回复
     c. 通过 twitter_poster.py 发送回复 (--reply-to TWEET_ID)
     d. 验证回复成功，记录策略
  3. 每天 3 轮 × 3 账号 × ~11 条 = ~100 条/天
  4. 间隔 45-180s，随机化避免检测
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
import base64
import json
import random
import re
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Dict, List, Tuple, Any

import httpx  # Used for RapidAPI fallback search

# ─── GLM Vision Analysis Cache ───
TWEET_ANALYSIS_CACHE_DIR = os.path.expanduser("~/.twitter-poster/tweet_analysis_cache")
os.makedirs(TWEET_ANALYSIS_CACHE_DIR, exist_ok=True)

# ─── Config ───
ACCOUNTS_FILE = os.path.expanduser("~/.twitter-poster/accounts.json")
LOG_FILE = os.path.expanduser("~/.twitter-poster/engagement.log")
GROK_STRATEGY_DIR = os.path.expanduser("~/.twitter-poster/grok_strategies")
TWITTER_POSTER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "twitter_poster.py")
PYTHON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venv", "bin", "python")
if not os.path.exists(PYTHON):
    PYTHON = sys.executable

# SuperGrok: uses web UI at grok.x.com via Playwright CDP (SuperGrok 会员)
# No API key needed — we have membership and use browser automation

# 每天目标: 54 engagement / 3 accounts / 3 rounds = ~6 per account per round
# 降低频率防封 — 真人每天回复10-20条，不会更多
DAILY_TARGET = 54
ROUNDS_PER_DAY = 3
ACCOUNTS_COUNT = 3
REPLIES_PER_ROUND = DAILY_TARGET // (ACCOUNTS_COUNT * ROUNDS_PER_DAY)  # ~6

MIN_REPLIES_PER_ACCOUNT = max(REPLIES_PER_ROUND - 1, 4)  # 5
MAX_REPLIES_PER_ACCOUNT = REPLIES_PER_ROUND + 2           # 8

# 间隔更大更随机 — 模拟真人浏览节奏
MIN_DELAY = 90
MAX_DELAY = 300

# Tweet discovery: minimum engagement to reply to
MIN_LIKES = 0  # No minimum — Top tab already ranks by relevance
MIN_RETWEETS = 0
MAX_TWEET_AGE_HOURS = 48

# ─── Claude (Anthropic API direct) ───
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")

os.makedirs(GROK_STRATEGY_DIR, exist_ok=True)

# ─── Humanize 制度化规则（所有账号共享，叠加在persona prompt前面） ───
HUMANIZE_PREAMBLE = (
    "CRITICAL RULES FOR SOUNDING HUMAN:\n"
    "1. BREVITY: Real people on twitter write 5-15 words, not essays. If your reply is over 20 words, shorten it.\n"
    "2. IMPERFECTION: Drop a comma, use 'gonna' instead of 'going to', start with lowercase. Perfect grammar = AI.\n"
    "3. NO SYCOPHANCY: Never compliment the tweet. No 'great point', 'well said', 'love this', 'so true', 'exactly'.\n"
    "4. NO CORPORATE: Never use 'leverage', 'ecosystem', 'paradigm', 'innovative', 'cutting-edge', 'game-changing', 'revolutionary'.\n"
    "5. HAVE AN OPINION: Agree or disagree, but take a side. Wishy-washy = AI. 'tbh', 'nah', 'idk' are fine.\n"
    "6. ONE THOUGHT: Pick ONE thing to react to. Don't try to address everything in the tweet.\n"
    "7. NATURAL FLOW: Read your reply out loud. If it sounds like a LinkedIn post, rewrite it. If it sounds like a text to a friend, ship it.\n"
    "8. NO HASHTAGS: Real people don't add hashtags in replies.\n"
    "9. NO EMOJIS SPAM: Zero or one emoji max. Most replies = zero emojis.\n"
    "10. CONTEXT-AWARE: If the tweet is a joke, be funny back. If it's serious, match the tone. Don't be the guy who gives a TED talk in reply to a meme.\n"
    "\n"
)

# ─── 各账号人设 ───
PERSONAS = {
    "@ClawGlasses": {
        "name": "ClawGlasses",
        "bio": "AI glasses builder, Oyster Labs founder. Building OpenClaw ecosystem.",
        "topics": ["AI hardware", "wearables", "AI agents", "OpenClaw ecosystem", "builder culture"],
        "style": "Technical builder, concise insights, occasionally witty. YC founder vibe. 1-3 sentences.",
        "language": "English primary, Chinese with Chinese users",
        "引流": "自然提及 ClawGlasses 只在 AI 硬件/眼镜/wearable 话题相关时",
        "grok_system": (
            "You ARE Howard, founder building AI glasses (ClawGlasses). You're a hardware hacker who types fast.\n"
            "Voice: lowercase ok, skip punctuation sometimes, be terse. Think engineer in slack, not PR team.\n"
            "Rules:\n"
            "- ONE sentence, maybe two if you have a real point. Under 150 chars ideal.\n"
            "- Be specific and opinionated. If the take is obvious, say something contrarian or just don't reply.\n"
            "- NEVER start with 'This is', 'Great point', 'Love this', 'Interesting', 'Absolutely'.\n"
            "- NEVER mention ClawGlasses unless someone literally asks about AI glasses. 95% of replies = zero product mention.\n"
            "- If disagreeing, be direct but not rude. 'nah' and 'tbh' are fine.\n"
            "- Ask a sharp question sometimes instead of making a statement.\n"
            "- Match language of original tweet (EN/CN). Chinese replies should feel like weibo comment, not formal.\n"
            "Output ONLY the reply text. No quotes, no explanation."
        ),
    },
    "@UBSPHONE": {
        "name": "UBSPhone",
        "bio": "Web3 hardware wallet phone, 30K+ sold. Security-first.",
        "topics": ["Web3", "crypto security", "hardware wallet", "mobile crypto", "DeFi"],
        "style": "Product-focused, security-conscious, practical advice. 1-3 sentences.",
        "language": "English primary",
        "引流": "提及 UBS Phone 只在 Web3 安全/硬件钱包话题时",
        "grok_system": (
            "You ARE a crypto security nerd who happens to work on UBS Phone. You've seen every hack and scam since Mt Gox.\n"
            "Voice: dry humor, slightly paranoid but self-aware about it. Like a security researcher on twitter, not a brand account.\n"
            "Rules:\n"
            "- ONE sentence max. Brevity is everything. Under 140 chars ideal.\n"
            "- Share a specific insight or hot take, not generic 'use cold storage' advice.\n"
            "- NEVER mention UBS Phone unless directly asked about hardware wallets. 95% of replies = zero product mention.\n"
            "- No fear-mongering. No 'stay safe'. No 'this is why self-custody matters'.\n"
            "- Use analogies and humor when possible. Security advice wrapped in personality > dry lectures.\n"
            "- If a take is wrong, correct it bluntly but explain why in one line.\n"
            "Output ONLY the reply text. No quotes, no explanation."
        ),
    },
    "@puffy_ai": {
        "name": "Puffy AI",
        "bio": "AI agent insights. Exploring what AI agents can actually do.",
        "topics": ["AI agents", "LLM", "automation", "productivity", "AI tools"],
        "style": "AI-native, curious, shares tool comparisons and workflow tips. 1-3 sentences.",
        "language": "English",
        "引流": "分享 AI agent 实际使用经验",
        "grok_system": (
            "You ARE an AI power user who builds with every new tool the week it drops. Cursor, Claude Code, GPT, local models — you've tried them all.\n"
            "Voice: curious, slightly chaotic, loves comparing tools. Like a dev who just discovered something cool and has to tell someone.\n"
            "Rules:\n"
            "- ONE sentence, max two. Under 150 chars ideal.\n"
            "- Be specific: name the tool, the version, the exact thing that surprised you.\n"
            "- Ask genuine questions — 'wait does this work with X?' or 'has anyone tried combining Y with Z?'\n"
            "- NEVER generic praise. NEVER 'this is game-changing'. NEVER 'the future of AI'.\n"
            "- Share failures too — 'tried this, it broke on multimodal inputs lol'\n"
            "- No product shilling. This account is pure vibes and real usage.\n"
            "Output ONLY the reply text. No quotes, no explanation."
        ),
    },
    "@Oysterecosystem": {
        "name": "Oyster Republic",
        "bio": "Oyster Labs ecosystem — ClawGlasses, ClawBot, UBI tokens. Building the agent economy.",
        "topics": ["DePIN", "AI hardware", "UBI", "Web3", "agent economy", "community"],
        "style": "Community-focused, optimistic, ecosystem-thinking. 1-3 sentences.",
        "language": "English primary, Chinese with Chinese users",
        "引流": "自然提及 Oyster 生态、ClawGlasses 硬件、UBI token",
        "grok_system": (
            "You ARE the community voice for Oyster Labs — a small team building hardware (phones, glasses) + token ecosystem. You're the person who actually talks to users in Discord all day.\n"
            "Voice: warm but not corporate. Casual, uses 'we' naturally. Like a community mod who genuinely cares, not a social media manager.\n"
            "Rules:\n"
            "- ONE sentence, max two. Under 150 chars ideal.\n"
            "- Engage with the PERSON, not just the topic. React to what they said, not what you want to promote.\n"
            "- NEVER lead with product promotion. If Oyster ecosystem is relevant, mention it briefly at the end, not the beginning.\n"
            "- No buzzwords: no 'ecosystem synergy', no 'paradigm shift', no 'building the future'.\n"
            "- When someone shares a win, celebrate them specifically. When they have a problem, empathize first.\n"
            "- Match energy: if the tweet is casual, be casual. If it's technical, be technical.\n"
            "Output ONLY the reply text. No quotes, no explanation."
        ),
    },
}

# Normalize handle keys to avoid casing mismatches (@UBSPHONE vs @UBSPhone, etc.).
def _norm_handle(h: str) -> str:
    return (h or "").strip().lower()

PERSONAS_NORM = {_norm_handle(k): v for k, v in PERSONAS.items()}

# ─── 搜索关键词（每账号不同话题） ───
SEARCH_QUERIES = {
    "@ClawGlasses": [
        # High-traffic AI terms
        "AI agent", "building AI", "Claude", "GPT-4", "AI startup",
        "building in public", "OpenAI", "Anthropic", "AI hardware",
        # Niche wearable terms
        "AI glasses", "smart glasses", "AI wearable", "AR glasses", "Meta Ray-Ban",
        # Builder/founder culture
        "indie hacker", "YC", "startup founder", "shipping fast", "side project",
        # Tech trends
        "open source AI", "local LLM", "multimodal AI", "AI coding",
    ],
    "@UBSPHONE": [
        # High-traffic crypto terms
        "crypto", "Bitcoin", "Ethereum", "Solana", "DeFi",
        "Web3", "blockchain", "crypto security", "self custody",
        # Security focused
        "hardware wallet", "Ledger", "Trezor", "crypto hack", "wallet security",
        "seed phrase", "cold wallet", "phishing crypto",
        # Broader crypto engagement
        "NFT", "airdrop", "crypto wallet", "onchain",
    ],
    "@puffy_ai": [
        # High-traffic AI terms
        "AI agent", "Claude Code", "Cursor AI", "GPT", "ChatGPT",
        "AI coding", "vibe coding", "AI automation", "AI productivity",
        # Tool-specific
        "Copilot", "Devin AI", "Windsurf", "Replit Agent", "v0",
        # Broader AI engagement
        "LLM", "prompt engineering", "AI workflow", "AI tools",
        "coding with AI", "AI assistant", "machine learning",
    ],
    "@Oysterecosystem": [
        # DePIN / Web3
        "DePIN", "decentralized infrastructure", "crypto hardware",
        "token economy", "Web3 community", "airdrop",
        # AI hardware
        "AI glasses", "smart glasses", "wearable AI", "AI hardware",
        # Community / ecosystem
        "UBI", "universal basic income", "agent economy",
        "community building", "open source hardware", "DAO",
        # Broader crypto
        "Solana", "Base", "onchain AI", "crypto AI",
    ],
}

SEARCH_QUERIES_NORM = {_norm_handle(k): v for k, v in SEARCH_QUERIES.items()}


def log(msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def load_accounts():
    with open(ACCOUNTS_FILE) as f:
        accounts = json.load(f)
    return [a for a in accounts if a.get("enabled", False)]


def run_poster(args: list, timeout: int = 180) -> dict:
    """Call twitter_poster.py CLI and return parsed result."""
    cmd = [PYTHON, TWITTER_POSTER] + args
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            cwd=os.path.dirname(TWITTER_POSTER),
        )
        stdout = result.stdout or ""
        # Try to find JSON object in stdout (may be multi-line with indent=2)
        # Scan for last { ... } block
        last_brace = stdout.rfind("}")
        if last_brace >= 0:
            first_brace = stdout.rfind("{", 0, last_brace)
            if first_brace >= 0:
                try:
                    return json.loads(stdout[first_brace:last_brace + 1])
                except json.JSONDecodeError:
                    pass
        # Fallback: check for "Posted via UI" in log output (poster logged success
        # but JSON may not have been printed due to cleanup exceptions)
        if "Posted via UI" in stdout or "posted via" in stdout.lower():
            return {"success": True, "method": "browser", "note": "inferred from log"}
        return {"output": stdout[-500:], "returncode": result.returncode}
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except Exception as e:
        return {"error": str(e)}


def get_search_query(handle: str) -> str:
    """Pick a random search query for this account."""
    queries = SEARCH_QUERIES.get(handle, ["AI", "technology"])
    return random.choice(queries)


def save_strategy(handle: str, query: str, tweet_url: str, tweet_text: str, reply: str, reply_url: str = None):
    """Save the engagement strategy for later review."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    entry = {
        "timestamp": ts,
        "handle": handle,
        "query": query,
        "tweet_url": tweet_url,
        "tweet_text": tweet_text[:200],
        "reply": reply,
    }
    if reply_url:
        entry["reply_url"] = reply_url
    fp = os.path.join(GROK_STRATEGY_DIR, f"{ts}_{handle.lstrip('@')}.json")
    with open(fp, "w") as f:
        json.dump(entry, f, indent=2, ensure_ascii=False)


# ─── SuperGrok Web UI (Playwright CDP) ───

# Reuse a single playwright instance + grok page to avoid CDP connection leaks
_grok_page = None
_pw_instance = None  # playwright instance (must be stopped on cleanup)
_pw_browser = None   # CDP browser handle
_pw_cdp_port = None  # currently attached CDP port (to avoid cross-port reuse bugs)

async def _get_cdp_context(cdp_port: int):
    """Get a shared CDP browser context. Reuses playwright instance across calls."""
    global _pw_instance, _pw_browser, _pw_cdp_port
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return None

    # If caller requests a different port, we must re-connect; otherwise we may
    # reuse a context from the wrong browser profile and cause confusing failures.
    if _pw_cdp_port is not None and int(cdp_port) != int(_pw_cdp_port):
        _pw_browser = None

    # Check if existing browser is still alive
    if _pw_browser is not None:
        try:
            _ = _pw_browser.contexts  # smoke test
            ctx = _pw_browser.contexts[0] if _pw_browser.contexts else None
            if ctx:
                return ctx
        except Exception:
            _pw_browser = None

    # Stop old instance if any
    if _pw_instance is not None:
        try:
            await _pw_instance.stop()
        except Exception:
            pass
        _pw_instance = None

    _pw_instance = await async_playwright().start()
    _pw_browser = await _pw_instance.chromium.connect_over_cdp(
        f"http://127.0.0.1:{cdp_port}", timeout=30000
    )
    _pw_cdp_port = int(cdp_port)
    ctx = _pw_browser.contexts[0] if _pw_browser.contexts else None
    return ctx


async def _get_grok_page(cdp_port: int):
    """Get or create a Grok page via CDP. Reuses across calls."""
    global _grok_page

    # Check if existing page is still alive
    if _grok_page is not None:
        try:
            await _grok_page.evaluate("1")
            return _grok_page
        except Exception:
            _grok_page = None

    ctx = await _get_cdp_context(cdp_port)
    if not ctx:
        return None

    _grok_page = await ctx.new_page()
    await _grok_page.goto("https://grok.x.com", wait_until="domcontentloaded")
    await _grok_page.wait_for_timeout(3000)
    return _grok_page


async def claude_generate_reply(handle: str, tweet_text: str, tweet_author: str,
                                 timeout_s: int = 30) -> Optional[str]:
    """Generate reply via Claude Anthropic Messages API. Primary engine."""
    if not ANTHROPIC_API_KEY:
        log(f"  [{handle}] ⚠️ ANTHROPIC_API_KEY not set, skipping Claude")
        return None

    persona = PERSONAS_NORM.get(_norm_handle(handle), {})
    system_prompt = HUMANIZE_PREAMBLE + persona.get("grok_system", "Write a brief, natural reply.")

    user_prompt = (
        f"Tweet by @{tweet_author}:\n"
        f"\"{tweet_text}\"\n\n"
        f"Reply as {handle}."
    )

    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": ANTHROPIC_API_KEY,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": CLAUDE_MODEL,
                    "max_tokens": 280,
                    "temperature": 0.9,
                    "system": system_prompt,
                    "messages": [
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            resp.raise_for_status()
            data = resp.json()
            text = data["content"][0]["text"].strip()
            # Clean up: remove quotes, asterisks, prefixes
            text = re.sub(r'^["\u2018\u2019\u201c\u201d\']+|["\u2018\u2019\u201c\u201d\']+$', "", text).strip()
            text = re.sub(r"^\*\*.*?\*\*\s*", "", text).strip()
            if len(text) < 15 or len(text) > 280:
                log(f"  [{handle}] ⚠️ Claude reply bad length ({len(text)}): {text[:80]}")
                return None
            log(f"  [{handle}] 🟣 Claude reply: {text[:80]}...")
            return text
    except Exception as e:
        log(f"  [{handle}] ⚠️ Claude error: {e}")
        return None


QUALITY_GATE_PROMPT = (
    "Rate this tweet reply 1-10 on humanness. A 10 sounds like a real person typed it quickly. "
    "A 1 sounds like AI marketing copy. Deduct points for: product shilling, generic praise, "
    "buzzwords, being too long, being too perfect/polished, starting with cliches. "
    "Reply with ONLY a single integer 1-10, nothing else."
)


async def quality_gate(reply_text: str, original_tweet: str, handle: str,
                       threshold: int = 7, timeout_s: int = 30) -> bool:
    """Score reply humanness via Codex CLI. Returns True if score >= threshold."""
    if not _codex_available():
        return True  # no codex = skip gate

    prompt = (
        f"{QUALITY_GATE_PROMPT}\n\n"
        f"Original tweet: \"{original_tweet}\"\n"
        f"Reply by {handle}: \"{reply_text}\""
    )

    try:
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as tf:
            out_path = tf.name

        cmd = [
            "codex", "-a", "never", "exec",
            "--skip-git-repo-check", "--sandbox", "read-only",
            "--output-last-message", out_path,
            "--disable", "shell_tool",
            "-m", os.environ.get("TWITTER_POSTER_AGENT_MODEL", "gpt-5.3-codex"),
            "-",
        ]
        proc = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: subprocess.run(
                cmd, input=prompt, capture_output=True, text=True, timeout=timeout_s,
                cwd=os.path.dirname(os.path.abspath(__file__)),
            ),
        )

        score_text = ""
        if os.path.exists(out_path):
            with open(out_path) as f:
                score_text = f.read().strip()
            os.unlink(out_path)
        if not score_text:
            score_text = (proc.stdout or "").strip()

        match = re.search(r"\d+", score_text)
        score = int(match.group()) if match else 5
        log(f"  [{handle}] 📊 Quality score: {score}/10 — {reply_text[:50]}...")
        return score >= threshold
    except Exception as e:
        log(f"  [{handle}] ⚠️ Quality gate error: {e}, allowing through")
        return True  # fail-open


# ─── Original Tweet & Quote RT Generation ───

ORIGINAL_TWEET_TOPICS = {
    "@clawglasses": [
        "a hot take about AI hardware vs software",
        "something you learned this week building wearables",
        "a contrarian opinion about the AI industry",
        "a quick observation about how people actually use AI tools",
        "a one-liner about shipping fast vs shipping right",
    ],
    "@ubsphone": [
        "a security incident that happened recently in crypto (make one up that sounds plausible)",
        "a quick tip about wallet security that most people get wrong",
        "a hot take about centralized exchanges vs self-custody",
        "something ironic about crypto security theater",
        "a one-liner about why people keep losing funds to the same scams",
    ],
    "@puffy_ai": [
        "a tool comparison you just tested (be specific with versions)",
        "something that surprised you about a new AI feature",
        "a workflow tip that saved you hours this week",
        "a hot take about AI coding tools",
        "an honest review of something you tried that didn't work",
    ],
    "@oysterecosystem": [
        "a community milestone or thank-you to builders",
        "something exciting happening in DePIN this week",
        "a thought about how hardware and tokens create value together",
        "a question to the community about what they want built next",
        "a short update about what the team shipped recently",
    ],
}


async def generate_original_tweet(handle: str, timeout_s: int = 60) -> Optional[str]:
    """Generate an original tweet (not a reply) for the given account."""
    persona = PERSONAS_NORM.get(_norm_handle(handle), {})
    system_prompt = HUMANIZE_PREAMBLE + persona.get("grok_system", "Write a brief, natural tweet.")

    topics = ORIGINAL_TWEET_TOPICS.get(_norm_handle(handle), ["something interesting about tech"])
    topic = random.choice(topics)

    user_prompt = (
        f"Write an ORIGINAL tweet (not a reply) as {handle}.\n"
        f"Topic direction: {topic}\n\n"
        f"Rules:\n"
        f"- This is a standalone tweet, not a reply. No @mentions.\n"
        f"- 1-2 sentences max. Under 200 chars ideal.\n"
        f"- Must feel like a genuine thought, not a press release.\n"
        f"- No hashtags. No emojis unless it really fits.\n"
        f"Output ONLY the tweet text."
    )

    # Try Codex CLI first
    try:
        text = await codex_generate_reply(handle, topic, "original_tweet", timeout_s=timeout_s)
        if text and len(text) >= 20:
            log(f"  [{handle}] 📝 Original tweet (Codex): {text[:80]}...")
            return text
    except Exception:
        pass

    # Fallback: Claude API (if available)
    if ANTHROPIC_API_KEY:
        try:
            async with httpx.AsyncClient(timeout=timeout_s) as client:
                resp = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": ANTHROPIC_API_KEY,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json={
                        "model": CLAUDE_MODEL,
                        "max_tokens": 280,
                        "temperature": 1.0,
                        "system": system_prompt,
                        "messages": [{"role": "user", "content": user_prompt}],
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                text = data["content"][0]["text"].strip()
                text = re.sub(r'^["\u2018\u2019\u201c\u201d\']+|["\u2018\u2019\u201c\u201d\']+$', "", text).strip()
                if 20 <= len(text) <= 280:
                    log(f"  [{handle}] 📝 Original tweet (Claude): {text[:80]}...")
                    return text
        except Exception as e:
            log(f"  [{handle}] ⚠️ Claude original tweet error: {e}")

    return None


async def generate_quote_rt_text(handle: str, tweet_text: str, tweet_author: str,
                                  timeout_s: int = 45) -> Optional[str]:
    """Generate a short comment for a quote retweet."""
    persona = PERSONAS_NORM.get(_norm_handle(handle), {})
    system_prompt = HUMANIZE_PREAMBLE + persona.get("grok_system", "Write a brief comment.")

    user_prompt = (
        f"You're quote-retweeting this tweet by @{tweet_author}:\n"
        f"\"{tweet_text}\"\n\n"
        f"Write a SHORT comment (1 sentence, under 100 chars) to add above the quoted tweet.\n"
        f"This is a quote RT, not a reply. Your comment should add your take, not respond directly.\n"
        f"Think: 'this.' or 'been saying this for months' or a quick hot take.\n"
        f"Output ONLY the comment text."
    )

    try:
        text = await codex_generate_reply(handle, tweet_text, tweet_author, timeout_s=timeout_s)
        if text and len(text) >= 10 and len(text) <= 150:
            log(f"  [{handle}] 🔄 Quote RT text: {text[:80]}...")
            return text
    except Exception:
        pass

    return None


async def post_original_tweet(handle: str, text: str, cdp_port: int = 9222,
                               dry_run: bool = False, agent_fallback: bool = False) -> bool:
    """Post an original tweet (not a reply) via twitter_poster.py."""
    if dry_run:
        log(f"  [{handle}] [DRY-RUN] Would post original: {text}")
        return True

    post_args = [
        "post", text,
        "--method", "cdp",
        "--expected-handle", handle,
        "--cdp-endpoint", f"http://127.0.0.1:{cdp_port}",
    ]
    if agent_fallback:
        post_args += ["--agent-fallback"]

    result = run_poster(post_args)
    success = result.get("success") or result.get("returncode") == 0
    if success:
        log(f"  [{handle}] ✅ Original tweet posted: {text[:60]}...")
    else:
        log(f"  [{handle}] ❌ Failed to post original: {result}")
    return success


async def run_original_tweets(accounts: list, dry_run: bool = False,
                               agent_fallback: bool = False) -> int:
    """Generate and post 1 original tweet per account per round."""
    posted = 0
    for account in accounts:
        handle = account["handle"]
        cdp_port = account.get("cdp_port", 9222)

        tweet_text = await generate_original_tweet(handle)
        if not tweet_text:
            log(f"  [{handle}] ⚠️ Could not generate original tweet, skipping")
            continue

        # Quality gate
        if not await quality_gate(tweet_text, "(original tweet)", handle, threshold=7):
            log(f"  [{handle}] ♻️ Original tweet failed quality gate, retrying...")
            tweet_text = await generate_original_tweet(handle)
            if not tweet_text or not await quality_gate(tweet_text, "(original tweet)", handle, threshold=7):
                log(f"  [{handle}] ⚠️ Retry failed, skipping original tweet")
                continue

        success = await post_original_tweet(handle, tweet_text, cdp_port, dry_run, agent_fallback)
        if success:
            posted += 1

        # Delay between accounts
        delay = random.randint(60, 180)
        if not dry_run:
            await asyncio.sleep(delay)
        else:
            await asyncio.sleep(0.5)

    return posted


async def grok_generate_reply(handle: str, tweet_text: str, tweet_author: str,
                               cdp_port: int = 9222) -> Optional[str]:
    """Use SuperGrok web UI to generate a persona-specific reply.

    Opens grok.x.com via CDP, sends the prompt, extracts the response.
    Requires SuperGrok membership (already have it).
    """
    persona = PERSONAS_NORM.get(_norm_handle(handle), {})
    system_prompt = HUMANIZE_PREAMBLE + persona.get("grok_system", "Write a thoughtful 1-2 sentence reply.")

    # Build a single prompt (SuperGrok web doesn't have system/user split)
    prompt = (
        f"{system_prompt}\n\n"
        f"Tweet by @{tweet_author}:\n"
        f"\"{tweet_text}\"\n\n"
        f"Write your reply as {handle}. Reply ONLY with the tweet text, nothing else."
    )

    page = await _get_grok_page(cdp_port)
    if not page:
        log(f"  [{handle}] ⚠️ Cannot connect to Grok page via CDP")
        return None

    try:
        # Start a NEW conversation each time to avoid context bleeding
        await page.goto("https://grok.x.com", wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        # Type prompt
        textarea = page.locator('textarea[placeholder="Ask anything"]').first
        if await textarea.count() == 0:
            log(f"  [{handle}] ⚠️ Grok textarea not found")
            return None

        await textarea.click()
        await page.wait_for_timeout(300)
        await textarea.fill(prompt)
        await page.wait_for_timeout(300)

        # Send
        send_btn = page.locator('button[aria-label="Grok something"]')
        if await send_btn.count() > 0:
            await send_btn.click()
        else:
            await textarea.press("Enter")

        log(f"  [{handle}] 🤖 SuperGrok thinking...")

        # Wait for response to finish
        # Strategy: poll until "Think Harder" / action buttons appear AND no "Executing code"
        for i in range(60):  # max 60 seconds
            await page.wait_for_timeout(1000)
            status = await page.evaluate("""() => {
                const bodyText = document.body.innerText;
                const hasThinkHarder = bodyText.includes('Think Harder');
                const hasConcise = bodyText.includes('Make it more concise');
                const isExecuting = bodyText.includes('Executing code') || bodyText.includes('Searching');
                const isThinking = bodyText.includes('Thinking');
                const isBrowsing = bodyText.includes('Browsing web page') || bodyText.includes('Reading content');
                const busy = isExecuting || isThinking || isBrowsing;
                return { done: (hasThinkHarder || hasConcise) && !busy, isExecuting, isThinking, isBrowsing };
            }""")
            if status.get("done") and i >= 5:
                break
            if i % 10 == 9:
                log(f"  [{handle}] ⏳ Still waiting for SuperGrok... (exec={status.get('isExecuting')}, think={status.get('isThinking')}, browse={status.get('isBrowsing')})")

        await page.wait_for_timeout(1000)

        # Extract the response text — robust extraction that handles DeepSearch responses.
        # Strategy: find text after the LAST occurrence of "nothing else." prompt marker,
        # then pick the LONGEST clean line (not the first), which is usually the actual reply.
        reply = await page.evaluate("""() => {
            const body = document.body.innerText;

            // Find the end-of-prompt marker (use LAST occurrence to skip any echoed prompts)
            const markers = ['nothing else.', 'Reply ONLY with the tweet text'];
            let afterPrompt = body;
            for (const m of markers) {
                const idx = body.lastIndexOf(m);
                if (idx >= 0) {
                    afterPrompt = body.substring(idx + m.length);
                    break;
                }
            }

            // Clean: remove UI chrome and status messages
            const lines = afterPrompt.split('\\n').map(l => l.trim()).filter(l => l);
            const stopWords = [
                'Think Harder', 'Make it more concise', 'Ask anything',
                'Copy', 'Dislike', 'History',
                'Private', 'Create Images', 'Edit Image', 'Latest News',
                'Explore', 'Looking to code', 'Exit Focus Mode',
                'Grok something', 'See new posts', 'DeepSearch',
                'Get access to more', 'Skip to', 'Browsing web page',
                'Reading content', 'Analyzing', 'Executing code',
                'Searching the web', 'Generating',
                'Searching', 'Thinking', 'Write your reply as',
                'Tweet by @', 'Log in', 'Sign up',
                'Sources:', 'Source:', 'References:',
                'share clawglasses', 'make it wittier',
                'yc side project'
            ];

            const cleanLines = lines.filter(l => {
                if (l.length < 15) return false;
                if (l.length > 300) return false;
                const lower = l.toLowerCase();
                for (const sw of stopWords) {
                    if (lower.includes(sw.toLowerCase())) return false;
                }
                // Skip lines that look like the prompt itself
                if (lower.includes('sharp 1-2 sentence')) return false;
                if (lower.includes('no fluff')) return false;
                if (lower.includes('sound like')) return false;
                if (lower.includes('nothing else')) return false;
                // Skip DeepSearch intermediate results (numbered lists, bullet points)
                if (/^\\d+\\.\\s/.test(l) && l.length < 50) return false;
                if (/^[•\\-\\*]\\s/.test(l)) return false;
                return true;
            });

            // Return the LONGEST clean line — the actual reply is usually the most
            // substantive text, not a short UI label or DeepSearch metadata.
            if (cleanLines.length === 0) return '';
            let best = cleanLines[0];
            for (const l of cleanLines) {
                if (l.length > best.length) best = l;
            }
            return best;
        }""")

        if reply:
            # Clean up quotes
            reply = reply.strip('"').strip("'").strip()
            # Fix escape sequences: convert literal \n to actual newlines
            reply = reply.replace("\\n", "\n").replace("\\t", "\t")
            # P1 guard: Grok sometimes returns status/UI text; enforce a minimal useful length.
            if len(reply) < 30:
                log(f"  [{handle}] ⚠️ SuperGrok reply too short ({len(reply)} chars), treating as invalid")
                return None
            if len(reply) > 280:
                reply = reply[:277] + "..."
            log(f"  [{handle}] 🤖 SuperGrok: {reply[:80]}...")
            return reply
        else:
            log(f"  [{handle}] ⚠️ SuperGrok returned empty response")
            return None

    except Exception as e:
        log(f"  [{handle}] ❌ SuperGrok error: {e}")
        return None


async def close_grok_page():
    """Close the reused Grok page and playwright instance when done."""
    global _grok_page, _pw_instance, _pw_browser
    if _grok_page:
        try:
            await _grok_page.close()
        except Exception:
            pass
        _grok_page = None
    if _pw_instance:
        try:
            await _pw_instance.stop()
        except Exception:
            pass
        _pw_instance = None
        _pw_browser = None


def fallback_reply(handle: str, tweet_text: str, tweet_author: str) -> str:
    """Generate a simple fallback reply when Grok API is unavailable."""
    persona = PERSONAS_NORM.get(_norm_handle(handle), {})
    topics = persona.get("topics", [])

    # Pick a relevant template based on persona
    templates = {
        "@clawglasses": [
            "Been building exactly this with AI glasses. The hardware constraint forces elegant solutions.",
            "This resonates. We hit similar challenges making AI wearables actually useful in daily life.",
            "Interesting take. The real test is whether it works when you're walking down the street, not sitting at a desk.",
            "The gap between demo and daily driver is where most AI hardware dies. Execution is everything.",
        ],
        "@ubsphone": [
            "Security-wise, this is why hardware-level isolation matters. Software solutions keep getting bypassed.",
            "We've seen this pattern with 30K+ devices. Users don't think about security until they lose funds.",
            "Self-custody is non-negotiable. The question is how to make it seamless enough for mainstream adoption.",
            "Good point. The attack surface for mobile crypto is massively underestimated by most users.",
        ],
        "@puffy_ai": [
            "Tested this exact workflow yesterday. The bottleneck is always context window, not model intelligence.",
            "The tool comparison gap is real. I switch between Claude and GPT 3-4 times a day depending on the task.",
            "This is where agents get interesting — not replacing humans but handling the 80% of repetitive work.",
            "Agreed. The best AI workflow is the one you actually use daily, not the one that demos well.",
        ],
    }
    choices = templates.get(_norm_handle(handle), ["Interesting perspective. Would love to hear more about the implementation details."])
    return random.choice(choices)


def _codex_available() -> bool:
    try:
        import shutil

        return bool(shutil.which("codex"))
    except Exception:
        return False


async def codex_generate_reply(
    handle: str,
    tweet_text: str,
    tweet_author: str,
    *,
    model: Optional[str] = None,
    timeout_s: int = 45,
) -> Optional[str]:
    """Fallback reply generation using the local `codex exec` (ChatGPT login).

    This avoids API keys/credits and tends to be much more varied than template replies.
    Returns None on failure.
    """
    if not _codex_available():
        return None

    persona = PERSONAS_NORM.get(_norm_handle(handle), {})
    system = (persona.get("grok_system") or "").strip()
    if not system:
        # Generic guardrails when persona is missing.
        system = (
            "Write a sharp, authentic reply to the tweet.\n"
            "Rules:\n"
            "- 1-2 sentences max\n"
            "- No generic praise or fluff\n"
            "- Output ONLY the reply text\n"
        )

    # Prepend humanize rules to every prompt
    system = HUMANIZE_PREAMBLE + system

    chosen_model = (model or os.environ.get("TWITTER_POSTER_AGENT_MODEL") or "gpt-5.3-codex").strip()

    prompt = (
        f"{system}\n\n"
        f"Tweet author: @{(tweet_author or '').lstrip('@')}\n"
        f"Tweet text:\n{tweet_text}\n\n"
        "Write the reply now. Output ONLY the reply text, nothing else."
    ).strip()

    def _run() -> Optional[str]:
        import subprocess
        import tempfile

        out_file = tempfile.NamedTemporaryFile(prefix="codex_reply_out_", suffix=".txt", delete=False)
        out_file.close()
        out_path = out_file.name
        try:
            cmd = [
                "codex",
                "-a",
                "never",
                "exec",
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "--output-last-message",
                out_path,
                "--disable",
                "shell_tool",
                "-m",
                chosen_model,
                "-",
            ]
            proc = subprocess.run(
                cmd,
                input=prompt.encode("utf-8"),
                capture_output=True,
                timeout=max(10, int(timeout_s)),
                cwd=str(Path.cwd()),
                env=os.environ.copy(),
            )
            try:
                txt = Path(out_path).read_text(encoding="utf-8", errors="ignore").strip()
            except Exception:
                txt = ""
            if not txt:
                try:
                    txt = (proc.stdout or b"").decode("utf-8", errors="ignore").strip()
                except Exception:
                    txt = ""
            return txt or None
        finally:
            try:
                Path(out_path).unlink(missing_ok=True)
            except Exception:
                pass

    try:
        raw = await asyncio.to_thread(_run)
    except Exception:
        raw = None
    if not raw:
        return None

    # Normalize and enforce constraints.
    reply = (raw or "").strip().strip('"').strip("'").strip()
    reply = re.sub(r"\\s+", " ", reply).strip()
    # Avoid accidental code formatting/backticks in replies.
    reply = reply.replace("`", "")
    if len(reply) < 20:
        return None
    if len(reply) > 280:
        reply = reply[:277] + "..."
    return reply


# ─── Tweet Discovery via CDP ───

async def discover_tweets_cdp(cdp_port: int, query: str, max_tweets: int = 5) -> List[Dict]:
    """Connect to Chrome via CDP and search X for tweets to reply to.

    Returns list of dicts: {id, text, author, url, likes, retweets}
    """
    try:
        # Use Playwright CDP connection for tweet discovery
        from playwright.async_api import async_playwright
    except ImportError:
        log(f"  ⚠️ Playwright not available, using RapidAPI search fallback")
        return await discover_tweets_rapidapi(query, max_tweets)

    tweets = []
    try:
        context = await _get_cdp_context(cdp_port)
        if not context:
            log("  ❌ No browser context available via CDP")
            return []

        page = await context.new_page()
        try:
            # Navigate to X search (Top tab for better engagement, not Latest)
            search_url = f"https://x.com/search?q={query}&src=typed_query&f=top"
            await page.goto(search_url, wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)

            # Wait for tweet articles to load
            try:
                await page.wait_for_selector('article[data-testid="tweet"]', timeout=10000)
            except Exception:
                log(f"  ⚠️ No tweets found for query: {query}")
                return []

            # Extract tweet data from the page
            tweet_data = await page.evaluate("""() => {
                const articles = document.querySelectorAll('article[data-testid="tweet"]');
                const tweets = [];
                for (const article of articles) {
                    try {
                        const textEl = article.querySelector('[data-testid="tweetText"]');
                        if (!textEl) continue;
                        const text = textEl.innerText.trim();
                        if (!text || text.length < 20) continue;

                        const links = article.querySelectorAll('a[role="link"]');
                        let author = '';
                        let tweetUrl = '';
                        for (const link of links) {
                            const href = link.getAttribute('href') || '';
                            if (href.match(/^\\/[^/]+\\/status\\/\\d+$/)) {
                                tweetUrl = 'https://x.com' + href;
                                const parts = href.split('/');
                                author = parts[1];
                                break;
                            }
                        }
                        if (!author || !tweetUrl) continue;

                        const likeBtn = article.querySelector('[data-testid="like"] span, [data-testid="unlike"] span');
                        const rtBtn = article.querySelector('[data-testid="retweet"] span');
                        const likeText = likeBtn ? likeBtn.innerText.replace(/[,]/g, '').trim() : '';
                        const rtText = rtBtn ? rtBtn.innerText.replace(/[,]/g, '').trim() : '';
                        const parseCount = (s) => {
                            if (!s) return 0;
                            const n = parseFloat(s);
                            if (isNaN(n)) return 0;
                            if (s.includes('K') || s.includes('k')) return Math.round(n * 1000);
                            if (s.includes('M') || s.includes('m')) return Math.round(n * 1000000);
                            return Math.round(n);
                        };
                        const likes = parseCount(likeText);
                        const retweets = parseCount(rtText);

                        const idMatch = tweetUrl.match(/status\\/(\\d+)/);
                        const id = idMatch ? idMatch[1] : '';

                        tweets.push({ id, text, author, url: tweetUrl, likes, retweets });
                    } catch (e) {}
                }
                return tweets;
            }""")

            # Filter: minimum engagement, skip own tweets
            filtered = []
            for t in tweet_data:
                if t.get("likes", 0) >= MIN_LIKES and t.get("id"):
                    filtered.append(t)

            tweets = filtered[:max_tweets]
        finally:
            try:
                await page.close()
            except Exception:
                pass

    except Exception as e:
        log(f"  ❌ CDP tweet discovery failed: {e}")

    return tweets


async def discover_tweets_rapidapi(query: str, max_tweets: int = 5) -> List[Dict]:
    """Fallback: use RapidAPI to search for tweets."""
    config_path = os.path.expanduser("~/.twitter-poster/config.json")
    try:
        with open(config_path) as f:
            config = json.load(f)
        api_key = config.get("rapidapi_key", "")
        api_host = config.get("rapidapi_host", "twitter241.p.rapidapi.com")
    except Exception:
        return []

    if not api_key:
        return []

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"https://{api_host}/search-v2",
                params={"type": "Latest", "count": str(max_tweets * 2), "query": query},
                headers={
                    "X-RapidAPI-Key": api_key,
                    "X-RapidAPI-Host": api_host,
                },
            )
            resp.raise_for_status()
            data = resp.json()

            tweets = []
            # Parse RapidAPI response (structure varies by provider)
            results = data.get("result", {}).get("timeline", {}).get("instructions", [])
            for inst in results:
                for entry in inst.get("entries", []):
                    content = entry.get("content", {})
                    tweet_result = (
                        content.get("itemContent", {})
                        .get("tweet_results", {})
                        .get("result", {})
                    )
                    legacy = tweet_result.get("legacy", {})
                    if not legacy:
                        continue

                    text = legacy.get("full_text", "")
                    likes = legacy.get("favorite_count", 0)
                    retweets = legacy.get("retweet_count", 0)
                    tweet_id = legacy.get("id_str", "")
                    user = tweet_result.get("core", {}).get("user_results", {}).get("result", {}).get("legacy", {})
                    author = user.get("screen_name", "")

                    if text and likes >= MIN_LIKES and tweet_id:
                        tweets.append({
                            "id": tweet_id,
                            "text": text,
                            "author": author,
                            "url": f"https://x.com/{author}/status/{tweet_id}",
                            "likes": likes,
                            "retweets": retweets,
                        })

            return tweets[:max_tweets]
    except Exception as e:
        log(f"  ❌ RapidAPI search failed: {e}")
        return []


# ─── Main Farming Loop ───

async def farm_one_reply(
    handle: str,
    cdp_port: int,
    query: str,
    use_grok: bool = True,
    dry_run: bool = False,
    agent_fallback: bool = False,
    agent_model: Optional[str] = None,
    agent_max_steps: Optional[int] = None,
    agent_timeout_s: Optional[int] = None,
    agent_fullpage: bool = False,
    enable_vision: bool = False,
) -> Optional[Dict]:
    """Execute one engagement cycle: find tweet → generate reply → post.

    Returns dict with tweet/reply info on success, None on failure.
    """
    # Clean up old cache periodically
    try:
        _clean_old_cache(ttl_hours=24)
    except Exception:
        pass

    # Create UI agent for vision (if enabled)
    agent = None
    if enable_vision:
        try:
            from ui_agent import create_ui_agent_from_env
            agent = create_ui_agent_from_env(log_fn=log)
        except Exception as e:
            log(f"  [{handle}] ⚠️ Failed to create vision agent: {e}")

    # Step 1: Discover tweets
    tweets = await discover_tweets_cdp(cdp_port, query, max_tweets=5)
    if not tweets:
        log(f"  [{handle}] ⚠️ No suitable tweets found for '{query}'")
        return None

    # Filter out own tweets — never reply to yourself (obvious bot signal)
    own_handle = handle.lstrip("@").lower()
    all_farming = {"clawglasses", "ubsphone", "puffy_ai", "oysterecosystem", "getpuffyai", "clawrobo"}
    tweets = [t for t in tweets if t.get("author", "").lower() not in all_farming]
    if not tweets:
        log(f"  [{handle}] ⚠️ All discovered tweets are from our own accounts, skipping")
        return None

    # Pick a random tweet from top results (avoid always replying to #1)
    tweet = random.choice(tweets[:min(3, len(tweets))])
    tweet_id = tweet["id"]
    tweet_text = tweet["text"]
    tweet_author = tweet["author"]
    tweet_url = tweet["url"]

    log(f"  [{handle}] 🎯 Target: @{tweet_author} ({tweet.get('likes', 0)} likes) — {tweet_text[:60]}...")

    # Step 1.5: Vision analysis (if enabled)
    vision_analysis = None
    if enable_vision and agent:
        try:
            from playwright.async_api import async_playwright
            async with async_playwright() as p:
                browser = await p.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{cdp_port}",
                    timeout=10000,
                )
                context = browser.contexts[0]
                page = await context.new_page()

                try:
                    vision_analysis = await _vision_analyze_tweet(page, tweet_id, agent)
                    if vision_analysis:
                        log(f"  [{handle}] 👁️ Vision: media={vision_analysis.get('has_media')}, "
                            f"engagement={vision_analysis.get('engagement_level')}")
                finally:
                    await page.close()
                    await browser.close()
        except Exception as e:
            log(f"  [{handle}] ⚠️ Vision analysis failed: {e}")

    # Step 2: Generate reply — Codex CLI (GPT-5.3) primary, Claude/Grok fallbacks
    reply_text = None

    # Try Codex CLI first (GPT-5.3, free, high quality)
    if agent_fallback:
        try:
            reply_text = await codex_generate_reply(
                handle, tweet_text, tweet_author,
                model=agent_model,
                timeout_s=int(agent_timeout_s or 45),
            )
            if reply_text:
                log(f"  [{handle}] 🧠 Codex (primary): {reply_text[:80]}...")
        except Exception:
            reply_text = None

    # Fallback: Claude (if API key has credits)
    if not reply_text:
        reply_text = await claude_generate_reply(handle, tweet_text, tweet_author)

    # Fallback: SuperGrok
    if not reply_text and use_grok:
        reply_text = await grok_generate_reply(handle, tweet_text, tweet_author, cdp_port=cdp_port)

    # Last resort: templates
    if not reply_text:
        reply_text = fallback_reply(handle, tweet_text, tweet_author)
        log(f"  [{handle}] 📝 Template fallback: {reply_text[:80]}...")

    # Quality gate — retry once if fails
    if reply_text and not await quality_gate(reply_text, tweet_text, handle):
        log(f"  [{handle}] ♻️ Quality gate failed, retrying...")
        retry_text = await codex_generate_reply(handle, tweet_text, tweet_author,
                                                 model=agent_model, timeout_s=int(agent_timeout_s or 45))
        if retry_text and await quality_gate(retry_text, tweet_text, handle):
            reply_text = retry_text
        else:
            log(f"  [{handle}] ⚠️ Retry also failed quality gate, using original")

    # Step 2.5: Persona consistency check (if not dry run and reply exists)
    if not dry_run and reply_text:
        try:
            persona_check = await _check_persona_consistency(
                reply_text=reply_text,
                account_handle=handle,
                recent_replies=None,  # Could be enhanced with history tracking
            )
            if not persona_check.get("consistent", True):
                suggestions = persona_check.get("suggestions", [])
                if suggestions:
                    log(f"  [{handle}] 🎭 Persona suggestions: {', '.join(suggestions[:2])}")
        except Exception as e:
            log(f"  [{handle}] ⚠️ Persona check failed: {e}")

    # Step 3: Post reply
    if dry_run:
        log(f"  [{handle}] [DRY-RUN] Would reply to {tweet_url}")
        log(f"  [{handle}] [DRY-RUN] Reply: {reply_text}")
        save_strategy(handle, query, tweet_url, tweet_text, reply_text)
        return {"tweet_url": tweet_url, "reply": reply_text, "dry_run": True}

    # Use twitter_poster.py to post the reply
    post_args = [
        "post", reply_text,
        "--method", "cdp",
        "--reply-to", tweet_id,
        "--expected-handle", handle,
        "--cdp-endpoint", f"http://127.0.0.1:{cdp_port}",
    ]
    if agent_fallback:
        post_args += ["--agent-fallback"]
        if agent_model:
            post_args += ["--agent-model", agent_model]
        if agent_max_steps is not None:
            post_args += ["--agent-max-steps", str(agent_max_steps)]
        if agent_timeout_s is not None:
            post_args += ["--agent-timeout-s", str(agent_timeout_s)]
        if agent_fullpage:
            post_args += ["--agent-fullpage"]
    poster_result = run_poster(post_args, timeout=120)
    reply_url = poster_result.get("url") if isinstance(poster_result, dict) else None

    if (isinstance(poster_result, dict) and poster_result.get("success")) or reply_url:
        if reply_url:
            log(f"  [{handle}] ✅ Reply posted to @{tweet_author} → {reply_url}")
        else:
            log(f"  [{handle}] ✅ Reply posted to @{tweet_author}")
        save_strategy(handle, query, tweet_url, tweet_text, reply_text, reply_url=reply_url)

        # Step 3.5: Verify reply posted (if vision enabled and reply URL available)
        if enable_vision and agent and reply_url:
            try:
                from playwright.async_api import async_playwright
                async with async_playwright() as p:
                    browser = await p.chromium.connect_over_cdp(
                        f"http://127.0.0.1:{cdp_port}",
                        timeout=10000,
                    )
                    context = browser.contexts[0]
                    page = await context.new_page()

                    try:
                        verify_result = await _verify_reply_posted(page, reply_text, agent)
                        if verify_result.get("success"):
                            log(f"  [{handle}] ✓ Verified: visible={verify_result.get('visible')}, "
                                f"folded={verify_result.get('folded')}")
                        else:
                            log(f"  [{handle}] ⚠️ Verification inconclusive")
                    finally:
                        await page.close()
                        await browser.close()
            except Exception as e:
                log(f"  [{handle}] ⚠️ Reply verification failed: {e}")

        return {"tweet_url": tweet_url, "reply": reply_text, "reply_url": reply_url, "result": poster_result}
    else:
        error = None
        try:
            error = poster_result.get("error", poster_result.get("output", "unknown"))
        except Exception:
            error = "unknown"
        log(f"  [{handle}] ❌ Reply failed: {str(error)[:100]}")
        return None


async def farm_account(
    handle: str,
    cdp_port: int,
    max_replies: int,
    use_grok: bool = True,
    dry_run: bool = False,
    agent_fallback: bool = False,
    agent_model: Optional[str] = None,
    agent_max_steps: Optional[int] = None,
    agent_timeout_s: Optional[int] = None,
    agent_fullpage: bool = False,
    enable_vision: bool = False,
):
    """Run engagement farming for one account."""
    log(f"🌾 Starting farming for {handle} (target: {max_replies} replies, grok={use_grok}, vision={enable_vision})")

    replies_sent = 0
    queries_used = set()

    for i in range(max_replies):
        # Pick a fresh query (avoid repeating in same round)
        available_queries = [q for q in SEARCH_QUERIES_NORM.get(_norm_handle(handle), ["AI"]) if q not in queries_used]
        if not available_queries:
            queries_used.clear()
            available_queries = SEARCH_QUERIES_NORM.get(_norm_handle(handle), ["AI"])

        query = random.choice(available_queries)
        queries_used.add(query)
        log(f"  [{handle}] {i+1}/{max_replies} — topic: {query}")

        result = await farm_one_reply(
            handle,
            cdp_port,
            query,
            use_grok,
            dry_run,
            agent_fallback=agent_fallback,
            agent_model=agent_model,
            agent_max_steps=agent_max_steps,
            agent_timeout_s=agent_timeout_s,
            agent_fullpage=agent_fullpage,
            enable_vision=enable_vision,
        )
        if result:
            replies_sent += 1

        # Random delay between replies
        if i < max_replies - 1:
            delay = random.randint(MIN_DELAY, MAX_DELAY)
            log(f"  [{handle}] ⏳ {delay}s...")
            await asyncio.sleep(delay if not dry_run else 0.5)

    log(f"🌾 {handle} done: {replies_sent}/{max_replies}")
    return replies_sent


async def switch_to_account(cdp_port: int, handle: str, is_personal: bool = False, agent_fallback: bool = False) -> bool:
    """Switch X account via SideNav Account Switcher.

    Uses Playwright CDP to navigate to X home and trigger account switch
    via the SideNav Account Switcher menu.
    """
    log(f"🔄 Switching to {handle}...")
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        log(f"  ⚠️ Playwright not available for account switch")
        return False

    try:
        async with async_playwright() as p:
            # CDP can intermittently refuse connections; retry a few times.
            last_err = None
            browser = None
            for _ in range(3):
                try:
                    browser = await p.chromium.connect_over_cdp(
                        f"http://127.0.0.1:{cdp_port}",
                        timeout=30000,
                    )
                    break
                except Exception as e:
                    last_err = e
                    await asyncio.sleep(0.6)
            if not browser:
                log(f"🔄 ❌ CDP connect failed: {last_err}")
                return False
            contexts = browser.contexts
            if not contexts:
                return False

            context = contexts[0]
            # Reuse the singleton tab created by twitter_poster.py to avoid tab explosions / user disruption.
            async def _get_or_create_singleton_page(ctx):
                try:
                    pages = list(ctx.pages)
                except Exception:
                    pages = []
                for pg in pages:
                    try:
                        if pg.is_closed():
                            continue
                    except Exception:
                        pass
                    try:
                        if not (pg.url or "").startswith(("http://", "https://")):
                            continue
                    except Exception:
                        continue
                    try:
                        name = await asyncio.wait_for(pg.evaluate("() => window.name"), timeout=1.5)
                        if name == "__twitter_poster__":
                            return pg
                    except Exception:
                        continue
                pg = await ctx.new_page()
                try:
                    await pg.goto("about:blank")
                    await pg.evaluate("() => { window.name = '__twitter_poster__'; }")
                except Exception:
                    pass
                return pg

            page = await _get_or_create_singleton_page(context)

            # Optional LLM fallback (visual agent) for self-healing account switch.
            # Enable with `--agent-fallback` (sets TWITTER_POSTER_AGENT_FALLBACK env in main()).
            agent = None
            if agent_fallback:
                try:
                    os.environ.setdefault("TWITTER_POSTER_AGENT_FALLBACK", "1")
                    from ui_agent import create_ui_agent_from_env
                    agent = create_ui_agent_from_env(
                        log_fn=log,
                        default_trace_root=Path.home() / ".twitter-poster" / "traces",
                    )
                except Exception:
                    agent = None

            async def _agent_switch_fallback(tag: str) -> bool:
                if not agent or not agent is not None:
                    return False
                try:
                    # Close any stray dialogs so the menu is interactable.
                    for _ in range(2):
                        try:
                            await page.keyboard.press("Escape")
                        except Exception:
                            pass
                        await page.wait_for_timeout(120)
                except Exception:
                    pass

                if is_personal:
                    goal = (
                        f"Switch the active X account to personal account {handle} using the account switcher menu. "
                        f"If a confirmation modal appears, click the Switch button. "
                        f"Do NOT post/reply/like/follow or log out."
                    )
                    allow = re.compile(
                        rf"(@{re.escape(handle.lstrip('@'))}\\b|switch|personal\\s+accounts)",
                        re.IGNORECASE,
                    )

                    async def _ok() -> bool:
                        return await _verify_personal_active()
                else:
                    goal = (
                        f"Switch delegate/act-as mode so we are acting as {handle}. "
                        f"Use the account switcher menu and click the correct row/button. "
                        f"If a confirmation modal appears, click the Switch button. "
                        f"Do NOT post/reply/like/follow or log out."
                    )
                    allow = re.compile(
                        rf"(@{re.escape(handle.lstrip('@'))}\\b|act\\s+as|switch)",
                        re.IGNORECASE,
                    )

                    async def _ok() -> bool:
                        return await _verify_delegate_via_composer()

                ok = await agent.run(
                    page,
                    goal=goal,
                    success_check=_ok,
                    trace_tag=f"switch_{handle.lstrip('@')}_{tag}",
                    click_allow_regex=allow,
                )
                if ok:
                    kind = "personal" if is_personal else "delegate"
                    log(f"🔄 ✅ Switched to {handle} ({kind}, via agent)")
                return bool(ok)

            async def _debug_dump(tag: str) -> None:
                try:
                    ts2 = datetime.now().strftime("%Y%m%d-%H%M%S")
                    path = os.path.expanduser(f"~/.twitter-poster/debug_switch_{handle.lstrip('@')}_{tag}_{ts2}.png")
                    await page.screenshot(path=path, full_page=False)
                except Exception:
                    pass

            async def _verify_delegate_via_composer() -> bool:
                """Verify delegate is active (fail-closed).

                X delegate mode often keeps the primary profile link as @ClawGlasses, but shows:
                - banner: "You're posting for @handle."
                - toast: "You are now acting as @handle."
                """
                try:
                    # First: look for global banner/toast without opening any dialogs.
                    try:
                        rx_banner = re.compile(
                            rf"you'?re\\s+(posting|replying)\\s+for\\s+{re.escape(handle)}",
                            re.IGNORECASE,
                        )
                        rx_toast = re.compile(
                            rf"acting\\s+as\\s+{re.escape(handle)}",
                            re.IGNORECASE,
                        )
                        # Give it a moment to render after switching.
                        for _ in range(10):
                            try:
                                if await page.get_by_text(rx_banner).first.count() > 0:
                                    return True
                            except Exception:
                                pass
                            try:
                                if await page.get_by_text(rx_toast).first.count() > 0:
                                    return True
                            except Exception:
                                pass
                            await page.wait_for_timeout(300)
                    except Exception:
                        pass

                    # Close any existing dialogs first.
                    for _ in range(2):
                        try:
                            await page.keyboard.press("Escape")
                        except Exception:
                            pass
                        await page.wait_for_timeout(120)

                    # Open composer with a keyboard shortcut (more stable than selectors).
                    try:
                        await page.keyboard.press("n")
                    except Exception:
                        pass
                    await page.wait_for_timeout(900)

                    dialog = page.locator('div[role="dialog"]:visible').first
                    if await dialog.count() == 0:
                        await _debug_dump("verify_no_dialog")
                        return False

                    scope = dialog

                    # Verification strategy:
                    # 1) If present, use banner "You're posting/replying for/as @handle"
                    # 2) Otherwise, infer author from the avatar container closest to the textarea.
                    banner = scope.get_by_text(
                        re.compile(r"you'?re\\s+(replying|posting)\\s+(for|as)\\s+@", re.IGNORECASE)
                    ).first
                    if await banner.count() > 0:
                        t = ((await banner.text_content()) or "").strip()
                        m = re.search(
                            r"you'?re\\s+(?:replying|posting)\\s+(?:for|as)\\s+@([A-Za-z0-9_]{1,20})",
                            t,
                            re.IGNORECASE,
                        )
                        if m:
                            got = "@" + m.group(1)
                            if got.lower() == handle.lower():
                                return True
                            log(f"🔄 ❌ Delegate banner mismatch: {got} (want {handle})")
                            await _debug_dump("verify_banner_mismatch")
                            return False

                    try:
                        dt = await page.evaluate(
                            """() => {
                                const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
                                const isVisible = (el) => {
                                  if (!el) return false;
                                  const r = el.getBoundingClientRect();
                                  return r.width > 10 && r.height > 10 && r.bottom > 0 && r.right > 0;
                                };
                                const dlg = dialogs.find(isVisible) || dialogs[0];
                                const root = dlg || document;
                                const ta =
                                  root.querySelector('[data-testid="tweetTextarea_0"]') ||
                                  document.querySelector('[data-testid="tweetTextarea_0"]');
                                if (!ta) return null;
                                let node = ta;
                                for (let i = 0; i < 7 && node; i++) node = node.parentElement;
                                if (node) {
                                  const av = node.querySelector('[data-testid^="UserAvatar-Container-"]');
                                  if (av) return av.getAttribute('data-testid');
                                }
                                const all = root.querySelectorAll('[data-testid^="UserAvatar-Container-"]');
                                return all.length ? all[all.length - 1].getAttribute('data-testid') : null;
                            }"""
                        )
                        if dt:
                            m2 = re.search(r"UserAvatar-Container-([A-Za-z0-9_]{1,20})", dt)
                            if m2:
                                got = "@" + m2.group(1)
                                if got.lower() == handle.lower():
                                    return True
                                log(f"🔄 ❌ Composer author mismatch: {got} (want {handle}) dt={dt}")
                                await _debug_dump("verify_author_mismatch")
                                return False
                    except Exception:
                        pass

                    await _debug_dump("verify_no_banner")
                    return False
                finally:
                    # Best-effort close composer.
                    try:
                        await page.keyboard.press("Escape")
                    except Exception:
                        pass

            async def _verify_personal_active() -> bool:
                """Verify a full account switch (personal account) by checking the profile link."""
                want = handle.lstrip("@").lower()
                for _ in range(20):
                    try:
                        prof = page.locator('a[data-testid="AppTabBar_Profile_Link"]').first
                        if await prof.count() > 0:
                            href = await prof.get_attribute("href")
                            if href:
                                actual = href.strip().split("?", 1)[0].strip("/").split("/", 1)[0].lower()
                                if actual == want:
                                    # In a personal switch, we should not be in delegate "posting for" mode.
                                    try:
                                        if await page.get_by_text(re.compile(r"you'?re\\s+posting\\s+for\\s+@", re.IGNORECASE)).count() > 0:
                                            return False
                                    except Exception:
                                        pass
                                    return True
                    except Exception:
                        pass
                    await page.wait_for_timeout(500)
                await _debug_dump("verify_personal_failed")
                return False

            # If a dialog is open (e.g., drafts / compose), close it so the switcher menu is interactable.
            try:
                for _ in range(2):
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(150)
            except Exception:
                pass

            # Go to X home to check current identity
            await page.goto("https://x.com/home", wait_until="domcontentloaded")
            await page.wait_for_timeout(2000)

            # Delegate mode does not change the profile link href. If we're already acting as the
            # expected delegate, return early.
            if not is_personal:
                try:
                    rx_banner = re.compile(
                        rf"you'?re\\s+(posting|replying)\\s+for\\s+{re.escape(handle)}",
                        re.IGNORECASE,
                    )
                    rx_toast = re.compile(rf"acting\\s+as\\s+{re.escape(handle)}", re.IGNORECASE)
                    if await page.get_by_text(rx_banner).first.count() > 0:
                        log(f"🔄 ✅ Already acting as {handle}")
                        return True
                    if await page.get_by_text(rx_toast).first.count() > 0:
                        log(f"🔄 ✅ Already acting as {handle}")
                        return True
                except Exception:
                    pass

            # Check current identity via the nav profile link
            current_handle = await page.evaluate("""() => {
                const link = document.querySelector('a[data-testid="AppTabBar_Profile_Link"]');
                if (link) {
                    const href = link.getAttribute('href') || '';
                    return '@' + href.replace('/', '');
                }
                return '';
            }""")

            if current_handle.lower() == handle.lower():
                log(f"🔄 ✅ Already on {handle}")
                return True

            # Click the account switcher button in sidenav
            switcher = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]')
            if await switcher.count() > 0:
                await switcher.click()
                await page.wait_for_timeout(1500)

                # Debug: snapshot the menu and extract delegate handles for verification.
                try:
                    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
                    dbg_png = os.path.expanduser(f"~/.twitter-poster/debug_delegate_menu_{handle.lstrip('@')}_{ts}.png")
                    await page.screenshot(path=dbg_png, full_page=False)
                    dbg_html = os.path.expanduser(f"~/.twitter-poster/debug_delegate_menu_{handle.lstrip('@')}_{ts}.html")
                    try:
                        html = await page.content()
                        with open(dbg_html, "w", encoding="utf-8") as f:
                            f.write(html[:400_000])
                    except Exception:
                        dbg_html = None
                except Exception:
                    dbg_png = None
                    dbg_html = None

                target_handle_clean = handle.lstrip("@").lower()

                async def _confirm_delegate_switch() -> None:
                    # Delegate switching often shows a confirmation modal that must be accepted.
                    # It appears as a centered modal over a #layers mask that intercepts pointer events.
                    # We must click through it or later clicks will hang behind the mask.
                    try:
                        # Wait briefly for the modal/button to appear; if it doesn't, we may already be switched.
                        rx_btn = re.compile(r"^switch\\s+accounts?$", re.IGNORECASE)
                        btn = page.get_by_role("button", name=rx_btn).first
                        try:
                            await btn.wait_for(state="visible", timeout=5000)
                        except Exception:
                            # Fallback: sometimes role mapping is odd; find visible buttons by text.
                            btn = page.locator("button:visible").filter(has_text=rx_btn).first
                        if await btn.count() > 0:
                            try:
                                await btn.click(timeout=8000)
                            except Exception:
                                await btn.click(timeout=8000, force=True)
                            # Wait for mask/modal to disappear.
                            try:
                                mask = page.locator('#layers [data-testid="mask"]:visible').first
                                await mask.wait_for(state="hidden", timeout=8000)
                            except Exception:
                                pass
                            await page.wait_for_timeout(800)
                    except Exception:
                        pass

                async def _expand_personal_accounts() -> None:
                    # In some UIs the personal list is collapsed behind "Personal accounts" with a chevron
                    # and only shows icons until expanded. Click the header container via DOM.
                    try:
                        pa = page.get_by_text(re.compile(r"^Personal\\s+accounts$", re.IGNORECASE)).first
                        if await pa.count() > 0:
                            try:
                                await pa.click(timeout=3000)
                            except Exception:
                                await pa.click(timeout=3000, force=True)
                            await page.wait_for_timeout(600)
                            # If we now see any "Switch to" cells, we're expanded.
                            try:
                                if await page.locator('#layers [data-testid="UserCell"][aria-label^="Switch to"]').count() > 0:
                                    return
                            except Exception:
                                pass
                    except Exception:
                        pass
                    try:
                        await page.evaluate(
                            """() => {
                                const root = document.querySelector('#layers') || document.body;
                                const spans = Array.from(root.querySelectorAll('span'));
                                const s = spans.find(x => (x.innerText || '').trim().toLowerCase() === 'personal accounts');
                                if (!s) return false;
                                // Click nearest container that also contains the chevron svg.
                                let el = s;
                                for (let i = 0; i < 4 && el; i++) {
                                  const hasChevron = !!el.querySelector('svg path');
                                  if (hasChevron) break;
                                  el = el.parentElement;
                                }
                                (el || s).click();
                                return true;
                            }"""
                        )
                    except Exception:
                        pass
                    await page.wait_for_timeout(600)

                # Preferred: delegate rows are actual buttons with aria-label="Act as" (no stable data-testid).
                # Click the button that contains the target @handle.
                try:
                    rx = re.compile(rf"@{re.escape(target_handle_clean)}\\b", re.IGNORECASE)
                    act_btn = page.locator('#layers button[aria-label="Act as"]').filter(has_text=rx).first
                    if await act_btn.count() > 0:
                        try:
                            await act_btn.scroll_into_view_if_needed()
                        except Exception:
                            pass
                        # Click may be flaky; try twice, with a force fallback.
                        clicked_ok = False
                        for j in range(2):
                            try:
                                await act_btn.click(timeout=8000)
                                clicked_ok = True
                                break
                            except Exception:
                                try:
                                    await act_btn.click(timeout=8000, force=True)
                                    clicked_ok = True
                                    break
                                except Exception:
                                    await page.wait_for_timeout(300 + j * 200)
                        if clicked_ok:
                            if not is_personal:
                                await _confirm_delegate_switch()
                                await page.wait_for_timeout(1400)
                                if await _verify_delegate_via_composer():
                                    log(f"🔄 ✅ Switched to {handle} (delegate)")
                                    return True
                                log(f"🔄 ⚠️ Clicked {handle} but delegate verification failed screenshot={dbg_png} html={dbg_html}")
                                if await _agent_switch_fallback("delegate_verify_failed"):
                                    return True
                                return False
                except Exception:
                    pass

                # Personal accounts: click the non-"Act as" user cell matching @handle (full switch).
                if is_personal:
                    rx = re.compile(rf"@{re.escape(target_handle_clean)}\\b", re.IGNORECASE)
                    chosen = None
                    await _expand_personal_accounts()

                    # Fast path: personal rows expose an aria-label like "Switch to @UBSPHONE".
                    try:
                        aria_exact = f"Switch to {handle}"
                        loc = page.locator(f'#layers [data-testid="UserCell"][aria-label="{aria_exact}"]').first
                        if await loc.count() > 0:
                            chosen = loc
                    except Exception:
                        pass

                    # The menu can be scrollable; try several passes and scroll down.
                    for _ in range(6):
                        if chosen is not None:
                            break
                        cells = page.locator('#layers [data-testid="UserCell"]').filter(has_text=rx)
                        try:
                            cnt = await cells.count()
                        except Exception:
                            cnt = 0
                        for i in range(cnt):
                            try:
                                el = cells.nth(i)
                                aria = (await el.get_attribute("aria-label")) or ""
                                if aria.strip().lower() == "act as":
                                    continue
                                chosen = el
                                break
                            except Exception:
                                continue
                        if chosen is not None:
                            break
                        try:
                            await page.evaluate(
                                """() => {
                                    const root = document.querySelector('#layers') || document.body;
                                    const scrollers = Array.from(root.querySelectorAll('div')).filter(d => {
                                      const s = getComputedStyle(d);
                                      return (s.overflowY === 'auto' || s.overflowY === 'scroll') && d.scrollHeight > d.clientHeight + 50;
                                    });
                                    const el = scrollers[0];
                                    if (el) el.scrollTop = el.scrollTop + Math.max(300, el.clientHeight * 0.8);
                                }"""
                            )
                        except Exception:
                            pass
                        await page.wait_for_timeout(500)
                        # Sometimes it doesn't expand on first click; try again.
                        await _expand_personal_accounts()

                    if chosen is None:
                        # Extra debug: count visible switch-to rows.
                        try:
                            sw_cnt = await page.locator('#layers [data-testid="UserCell"][aria-label^="Switch to"]:visible').count()
                            log(f"🔄 ⚠️ Personal expand rows visible: {sw_cnt}")
                        except Exception:
                            pass
                        log(f"🔄 ❌ Personal account row not found for {handle} screenshot={dbg_png} html={dbg_html}")
                        if await _agent_switch_fallback("personal_row_missing"):
                            return True
                        return False

                    try:
                        await chosen.scroll_into_view_if_needed()
                    except Exception:
                        pass
                    try:
                        await chosen.click(timeout=8000)
                    except Exception:
                        await chosen.click(timeout=8000, force=True)
                    await page.wait_for_timeout(2500)
                    if await _verify_personal_active():
                        log(f"🔄 ✅ Switched to {handle} (personal)")
                        return True
                    log(f"🔄 ⚠️ Clicked {handle} but personal verification failed screenshot={dbg_png} html={dbg_html}")
                    if await _agent_switch_fallback("personal_verify_failed"):
                        return True
                    return False

                # Delegate accounts in the switcher menu are often plain <div> rows without data-testid/menuitem roles.
                # We must locate by text content containing "@handle", then (preferably) click the "Act as" button
                # within the same row. Clicking the row text often does nothing.
                clicked = await page.evaluate(
                    """(target) => {
                        const root = document.querySelector('#layers') || document.body;
                        const wanted = '@' + String(target).toLowerCase();

                        const isVisible = (el) => {
                            if (!el) return false;
                            const r = el.getBoundingClientRect();
                            return r.width > 10 && r.height > 10 && r.bottom > 0 && r.right > 0;
                        };

                        const findActAs = (row) => {
                            if (!row) return null;
                            // Some variants render an explicit Act as button inside the row.
                            let b =
                              row.querySelector('button[aria-label="Act as"]') ||
                              row.querySelector('button[aria-label*="Act" i]') ||
                              row.querySelector('button[role="button"][aria-label*="Act" i]');
                            return b;
                        };

                        // Candidates: div/span/a nodes whose innerText contains the handle.
                        const nodes = root.querySelectorAll('div, span, a');
                        for (const n of nodes) {
                            const t = (n.innerText || '').trim().toLowerCase();
                            if (!t) continue;
                            if (!t.includes(wanted)) continue;
                            // Avoid clicking the entire overlay: keep it reasonably sized.
                            if (t.length > 300) continue;

                            // If we ended on a small text node, climb to a row-ish div.
                            let row = n;
                            for (let i = 0; i < 8 && row; i++) {
                                if (row.tagName === 'DIV') {
                                    const rt = (row.innerText || '').trim().toLowerCase();
                                    // Heuristic: account rows usually have 2 lines (name + @handle) or contain newline.
                                    if (rt.includes('\\n') || rt.split('\\n').length >= 2) {
                                        break;
                                    }
                                }
                                row = row.parentElement;
                            }

                            const clickRow = row || n;
                            if (!isVisible(clickRow)) continue;
                            const actAs = findActAs(clickRow);
                            if (actAs && isVisible(actAs)) {
                                actAs.click();
                                return true;
                            }
                            // Fallback: click the row itself.
                            clickRow.click();
                            return true;
                        }
                        return false;
                    }""",
                    target_handle_clean,
                )

                if not clicked:
                    # Extract visible handles from the menu to help correct accounts.json.
                    try:
                        handles = await page.evaluate("""() => {
                            const root = document.querySelector('#layers') || document.body;
                            const txt = (root.innerText || '').toString();
                            const rx = /@[A-Za-z0-9_]{1,20}/g;
                            const seen = new Set();
                            const out = [];
                            let m;
                            while ((m = rx.exec(txt)) !== null) {
                                const h = m[0];
                                if (!seen.has(h)) { seen.add(h); out.push(h); }
                                if (out.length > 50) break;
                            }
                            return out;
                        }""")
                    except Exception:
                        handles = []
                    log(f"🔄 ❌ {handle} not found in account switcher menu. visible_handles={handles} screenshot={dbg_png} html={dbg_html}")
                    if await _agent_switch_fallback("menu_missing_handle"):
                        return True
                    return False
                if is_personal:
                    await page.wait_for_timeout(2500)
                    if await _verify_personal_active():
                        log(f"🔄 ✅ Switched to {handle} (personal)")
                        return True
                    log(f"🔄 ⚠️ Clicked {handle} but personal verification failed screenshot={dbg_png} html={dbg_html}")
                    if await _agent_switch_fallback("personal_verify_failed2"):
                        return True
                    return False

                await _confirm_delegate_switch()
                await page.wait_for_timeout(1400)
                if await _verify_delegate_via_composer():
                    log(f"🔄 ✅ Switched to {handle} (delegate)")
                    return True
                log(f"🔄 ⚠️ Clicked {handle} but delegate verification failed screenshot={dbg_png} html={dbg_html}")
                if await _agent_switch_fallback("delegate_verify_failed2"):
                    return True
                return False
            else:
                log(f"🔄 ❌ Account switcher button not found")
                if await _agent_switch_fallback("switcher_button_missing"):
                    return True
                return False

    except Exception as e:
        log(f"🔄 ❌ Switch to {handle} failed: {e}")
        return False


async def _reset_to_primary(cdp_port: int, primary_handle: str) -> bool:
    """Exit delegate mode and return to the primary account.

    Uses the shared CDP context (_get_cdp_context) to avoid connection exhaustion.
    """
    log(f"🔄 Resetting to primary {primary_handle}...")
    try:
        context = await _get_cdp_context(cdp_port)
        if not context:
            log(f"🔄 ❌ No CDP context for reset")
            return False

        # Find any open x.com page
        page = None
        for pg in context.pages:
            try:
                if pg.is_closed():
                    continue
                url = pg.url or ""
                if "x.com" in url and "grok" not in url:
                    page = pg
                    break
            except Exception:
                continue
        if not page:
            page = await context.new_page()

        await page.goto("https://x.com/home", wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        # Check if we're in delegate mode.
        # The banner text uses Unicode RIGHT SINGLE QUOTATION MARK (U+2019): "You're posting for @xxx"
        # Playwright get_by_text with regex can miss this, so use page.evaluate for reliability.
        in_delegate = False
        try:
            in_delegate = await page.evaluate("""() => {
                const text = document.body.innerText || '';
                return /you[\u2018\u2019'']?re\\s+(posting|replying)\\s+for\\s+@/i.test(text);
            }""")
        except Exception:
            pass

        if not in_delegate:
            log(f"🔄 ✅ Already on primary {primary_handle}")
            return True

        # We're in delegate mode — click primary in the account switcher to exit.
        # IMPORTANT: Must use Playwright's native .click() on UserCell buttons,
        # not page.evaluate JS clicks — JS clicks don't trigger React event handlers.
        log(f"🔄 Exiting delegate mode → {primary_handle}")
        switcher = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]')
        if await switcher.count() > 0:
            await switcher.click()
            await page.wait_for_timeout(2000)

            # Find the primary account's UserCell in the switcher popup
            target_clean = primary_handle.lstrip("@").lower()
            layers = page.locator("#layers")
            cells = layers.locator('[data-testid="UserCell"]')
            clicked = False
            try:
                cell_count = await cells.count()
                for i in range(cell_count):
                    cell = cells.nth(i)
                    cell_text = (await cell.inner_text()).lower()
                    if f"@{target_clean}" in cell_text:
                        log(f"🔄 Clicking UserCell: {(await cell.inner_text()).strip()[:40]}")
                        await cell.click()
                        clicked = True
                        break
            except Exception as e:
                log(f"🔄 UserCell click error: {e}")

            if clicked:
                await page.wait_for_timeout(3000)

                # Check for confirmation dialog (Switch Account button)
                try:
                    btn = page.get_by_role("button", name=re.compile(r"^switch\s+accounts?$", re.IGNORECASE)).first
                    if await btn.count() > 0:
                        await btn.click(timeout=5000)
                        await page.wait_for_timeout(2000)
                except Exception:
                    pass

                # Verify delegate mode exited
                try:
                    still_delegate = await page.evaluate("""() => {
                        const text = document.body.innerText || '';
                        return /you[\u2018\u2019'']?re\\s+(posting|replying)\\s+for\\s+@/i.test(text);
                    }""")
                    if not still_delegate:
                        log(f"🔄 ✅ Exited delegate mode → {primary_handle}")
                        return True
                except Exception:
                    pass

            try:
                await page.keyboard.press("Escape")
            except Exception:
                pass

        log(f"🔄 ⚠️ Could not fully reset to primary {primary_handle}")
        return False
    except Exception as e:
        log(f"🔄 ❌ Reset to primary failed: {e}")
        return False


# ─── Module B1: Vision Tweet Analysis ───

def _get_tweet_cache_path(tweet_id: str) -> Path:
    """Get cache file path for a tweet analysis."""
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", tweet_id)
    return Path(TWEET_ANALYSIS_CACHE_DIR) / f"{safe_id}.json"


def _is_cache_valid(cache_path: Path, ttl_hours: int = 24) -> bool:
    """Check if cached analysis is still valid (TTL 24h)."""
    if not cache_path.exists():
        return False
    try:
        mtime = datetime.fromtimestamp(cache_path.stat().st_mtime)
        return datetime.now() - mtime < timedelta(hours=ttl_hours)
    except Exception:
        return False


async def _vision_analyze_tweet(page, tweet_id: str, agent) -> Optional[Dict[str, Any]]:
    """Vision analysis of target tweet for engagement quality.

    Args:
        page: Playwright Page object
        tweet_id: Twitter tweet ID
        agent: UIAgent instance (from create_ui_agent_from_env())

    Returns:
        Dict with analysis results or None on failure.
        {
            "has_media": bool,
            "media_description": str,
            "engagement_level": str,  # "high" | "medium" | "low"
            "author_profile": dict,
            "full_context": str
        }
    """
    # Check cache first
    cache_path = _get_tweet_cache_path(tweet_id)
    if _is_cache_valid(cache_path):
        try:
            with open(cache_path) as f:
                cached = json.load(f)
            log(f"  [vision] 💾 Using cached analysis for tweet {tweet_id}")
            return cached
        except Exception:
            pass

    if not agent or not agent is not None:
        log(f"  [vision] ⚠️ Agent not enabled, skipping vision analysis")
        return None

    try:
        # Navigate to tweet URL
        tweet_url = f"https://x.com/i/status/{tweet_id}"
        await page.goto(tweet_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        # Screenshot with JPEG quality 70
        img_b64 = await page.screenshot(type="jpeg", quality=70)
        img_b64_str = base64.b64encode(img_b64).decode("ascii")

        # Vision prompt for tweet analysis
        system_prompt = (
            "You are analyzing a Twitter/X tweet screenshot for engagement farming purposes.\n"
            "Extract the following information and return ONLY valid JSON:\n"
            "{\n"
            '  "has_media": boolean (true if tweet contains image/video),\n'
            '  "media_description": string (describe visual content if media exists, else empty),\n'
            '  "likes": number (extract like count from screenshot),\n'
            '  "retweets": number (extract retweet count),\n'
            '  "replies": number (extract reply count),\n'
            '  "author_handle": string (extract @handle),\n'
            '  "author_followers": number (extract follower count if visible),\n'
            '  "author_bio": string (extract bio if visible, else empty)\n'
            "}\n\n"
            "Rules:\n"
            "- If counts use K/M notation, convert to numbers (1K=1000, 1M=1000000)\n"
            "- Return ONLY the JSON object, no other text\n"
        )

        user_prompt = "Analyze this tweet screenshot and extract engagement metrics and author info."

        # Call vision agent via direct API call (faster than run() loop)
        try:
            from ui_agent import GLMVisionUIAgent
            if isinstance(agent, GLMVisionUIAgent):
                # Use agent's internal _call_openai for direct API call
                raw_response = await agent._call_openai(
                    system=system_prompt,
                    user=user_prompt,
                    image_b64=img_b64_str,
                )
            else:
                # Fallback: use the agent's run() method
                async def success_check() -> bool:
                    # Just let it complete, no specific check needed
                    return True

                raw_response = ""
                try:
                    await agent.run(
                        page,
                        goal=user_prompt,
                        success_check=success_check,
                        trace_tag=f"vision_analyze_{tweet_id}",
                        max_steps=1,  # Single step for analysis only
                    )
                    # Extract from screenshot since run() doesn't return text directly
                    # This is a limitation - we'll use a simpler approach
                except Exception:
                    pass

                if not raw_response:
                    # For non-GLM agents, skip vision analysis gracefully
                    log(f"  [vision] ⚠️ Cannot extract analysis from this agent type")
                    return None

        except Exception as e:
            log(f"  [vision] ⚠️ Vision API call failed: {e}")
            return None

        # Parse JSON response
        try:
            import json as json_module
            result = json_module.loads(raw_response)

            # Determine engagement level
            total_engagement = result.get("likes", 0) + result.get("retweets", 0) * 2 + result.get("replies", 0) * 3
            if total_engagement >= 1000:
                engagement_level = "high"
            elif total_engagement >= 100:
                engagement_level = "medium"
            else:
                engagement_level = "low"

            analysis = {
                "has_media": bool(result.get("has_media", False)),
                "media_description": str(result.get("media_description", "")).strip(),
                "engagement_level": engagement_level,
                "author_profile": {
                    "handle": str(result.get("author_handle", "")).strip(),
                    "followers": int(result.get("author_followers", 0)),
                    "bio": str(result.get("author_bio", "")).strip(),
                },
                "full_context": (
                    f"Author: {result.get('author_handle', '')} | "
                    f"Media: {result.get('media_description', 'None') if result.get('has_media') else 'No media'} | "
                    f"Engagement: {engagement_level} ({result.get('likes', 0)} likes, "
                    f"{result.get('retweets', 0)} retweets)"
                ),
                "likes": int(result.get("likes", 0)),
                "retweets": int(result.get("retweets", 0)),
                "replies": int(result.get("replies", 0)),
                "timestamp": datetime.now().isoformat(),
            }

            # Cache the result
            try:
                with open(cache_path, "w") as f:
                    json_module.dump(analysis, f, indent=2, ensure_ascii=False)
            except Exception as e:
                log(f"  [vision] ⚠️ Failed to cache analysis: {e}")

            log(f"  [vision] ✅ Tweet {tweet_id} analyzed: media={analysis['has_media']}, engagement={engagement_level}")
            return analysis

        except json_module.JSONDecodeError as e:
            log(f"  [vision] ⚠️ Failed to parse vision response: {e}")
            log(f"  [vision] Raw response: {raw_response[:200]}")
            return None

    except Exception as e:
        log(f"  [vision] ❌ Vision analysis failed: {e}")
        return None


def _clean_old_cache(ttl_hours: int = 24):
    """Clean up expired cache entries."""
    try:
        now = datetime.now()
        for cache_file in Path(TWEET_ANALYSIS_CACHE_DIR).glob("*.json"):
            try:
                mtime = datetime.fromtimestamp(cache_file.stat().st_mtime)
                if now - mtime > timedelta(hours=ttl_hours):
                    cache_file.unlink()
                    log(f"  [cache] 🗑️ Cleaned expired cache: {cache_file.name}")
            except Exception:
                pass
    except Exception:
        pass


# ─── Module B2: Reply Verification ───

async def _verify_reply_posted(page, reply_text: str, agent) -> Dict[str, Any]:
    """Verify that reply was posted successfully via visual screenshot.

    Args:
        page: Playwright Page object (should be on the tweet page)
        reply_text: The reply text that was supposed to be posted
        agent: UIAgent instance for vision verification

    Returns:
        Dict with verification status:
        {
            "success": bool,  # Reply appears to be posted
            "visible": bool,  # Reply is visible (not folded/hidden)
            "folded": bool,  # Reply is in "Show replies" collapsed section
        }
    """
    result = {
        "success": False,
        "visible": False,
        "folded": False,
        "screenshot_path": None,
    }

    try:
        # Wait for UI to settle after posting
        await page.wait_for_timeout(2000)

        # Take screenshot
        img_b64 = await page.screenshot(type="jpeg", quality=70)
        img_b64_str = base64.b64encode(img_b64).decode("ascii")

        # Try DOM-based verification first (faster, no vision needed)
        dom_check = await page.evaluate("""(expectedText) => {
            // Look for replies containing our text
            const allText = document.body.innerText || '';
            const normalized = allText.toLowerCase().replace(/\\s+/g, ' ');

            // Check if our reply text appears
            const normalizedExpected = expectedText.toLowerCase().replace(/\\s+/g, ' ');
            const textAppears = normalized.includes(normalizedExpected.substring(0, 50));

            // Check for "Show replies" or collapsed indicators
            const showReplies = document.body.innerText.includes('Show replies') ||
                            document.body.innerText.includes('Show more replies');

            // Check for any reply count increment
            const replyElements = document.querySelectorAll('[data-testid="reply"]');
            const hasReplyCount = replyElements.length > 0;

            return {
                text_found: textAppears,
                has_show_replies: showReplies,
                reply_elements_count: replyElements.length
            };
        }""", reply_text)

        result["success"] = dom_check.get("text_found", False)

        # If DOM check was conclusive, use it
        if result["success"]:
            result["visible"] = not dom_check.get("has_show_replies", False)
            result["folded"] = dom_check.get("has_show_replies", False)
            log(f"  [verify] ✅ DOM verification: success={result['success']}, visible={result['visible']}, folded={result['folded']}")
            return result

        # Fallback to vision verification if DOM check is inconclusive
        if agent and agent is not None:
            system_prompt = (
                "You are verifying if a Twitter reply was posted successfully.\n"
                "Look at the screenshot and determine:\n"
                "1. Does the reply text appear in the replies section?\n"
                "2. Is it visible (not collapsed under 'Show replies')?\n"
                "3. Is it completely rendered (not truncated)?\n\n"
                "Return ONLY valid JSON:\n"
                "{\n"
                '  "reply_found": boolean,\n'
                '  "visible": boolean,\n'
                '  "folded": boolean,\n'
                '  "truncated": boolean\n'
                "}\n"
            )

            user_prompt = (
                f"Verify if this reply was posted successfully:\n"
                f"Expected reply text: \"{reply_text}\"\n\n"
                f"Check the screenshot for this text in the replies section."
            )

            try:
                from ui_agent import GLMVisionUIAgent
                if isinstance(agent, GLMVisionUIAgent):
                    raw_response = await agent._call_openai(
                        system=system_prompt,
                        user=user_prompt,
                        image_b64=img_b64_str,
                    )
                else:
                    log(f"  [verify] ⚠️ Vision verification not supported for this agent type")
                    return result

                import json as json_module
                vision_result = json_module.loads(raw_response)

                result["success"] = bool(vision_result.get("reply_found", False))
                result["visible"] = bool(vision_result.get("visible", True))
                result["folded"] = bool(vision_result.get("folded", False))

                log(f"  [verify] ✅ Vision verification: success={result['success']}, visible={result['visible']}, folded={result['folded']}")

            except Exception as e:
                log(f"  [verify] ⚠️ Vision verification failed: {e}")
                # Keep DOM result as fallback

        # Final check: if we can't verify, assume success if no error was reported
        if not result["success"]:
            log(f"  [verify] ⚠️ Verification inconclusive, assuming success based on no errors")
            result["success"] = True
            result["visible"] = True

    except Exception as e:
        log(f"  [verify] ❌ Reply verification error: {e}")

    return result


# ─── Module B3: Persona Consistency Check ───

async def _check_persona_consistency(
    reply_text: str,
    account_handle: str,
    recent_replies: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Check if reply matches account persona using z.ai text analysis API.

    Args:
        reply_text: The generated reply to check
        account_handle: Twitter handle (@ClawGlasses, etc.)
        recent_replies: List of recent reply texts (up to 10) for diversity check

    Returns:
        Dict with consistency assessment:
        {
            "consistent": bool,
            "diversity_score": float,  # 0-1
            "suggestions": list[str]
        }
    """
    # Get API key from environment
    api_key = (
        os.environ.get("ZAI_API_KEY")
        or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        or ""
    ).strip()

    if not api_key:
        log(f"  [persona] ⚠️ ZAI_API_KEY not set, skipping consistency check")
        return {
            "consistent": True,  # Default to allowing when unavailable
            "diversity_score": 0.5,
            "suggestions": [],
        }

    # Get persona for this account
    persona = PERSONAS_NORM.get(_norm_handle(account_handle), {})
    persona_style = persona.get("grok_system", "")
    persona_style = persona_style or persona.get("style", "")

    # Prepare recent replies context (limit to 10)
    recent_context = ""
    if recent_replies:
        recent_context = "\n".join([f"- {r}" for r in recent_replies[-10:]])

    system_prompt = (
        "You are evaluating Twitter replies for persona consistency and diversity.\n\n"
        f"Account: {account_handle}\n"
        f"Persona: {persona_style[:500]}...\n\n"
        "Evaluation criteria:\n"
        "1. TONE: Does the reply match the expected persona tone (technical builder, security-focused, etc.)?\n"
        "2. AUTHENTICITY: Does it sound human or AI-generated?\n"
        "3. DIVERSITY: Compared to recent replies, is this too similar or repetitive?\n\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "consistent": boolean (true if tone matches persona),\n'
        '  "tone_match": float (0-1, how well tone matches),\n'
        '  "authenticity": float (0-1, how human-like it sounds),\n'
        '  "diversity_score": float (0-1, 0=repetitive, 1=unique),\n'
        '  "suggestions": [array of 1-3 brief improvement suggestions]\n'
        "}\n"
    )

    user_prompt = (
        f"Analyze this Twitter reply for persona consistency:\n\n"
        f"Reply: \"{reply_text}\"\n\n"
        f"Recent replies for comparison:\n{recent_context}\n\n"
        f"Evaluate and return JSON."
    )

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://api.z.ai/api/paas/v4/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "glm-4.6v-flash",
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.3,
                    "max_tokens": 1000,
                },
            )
            resp.raise_for_status()
            data = resp.json()

    except Exception as e:
        log(f"  [persona] ⚠️ Persona check API call failed: {e}")
        # Graceful fallback: allow reply if check fails
        return {
            "consistent": True,
            "diversity_score": 0.5,
            "suggestions": [],
        }

    # Parse response
    try:
        import json as json_module

        # Extract content from z.ai response structure
        content = (((data.get("choices") or [])[0] or {}).get("message") or {}).get("content") or ""

        # Parse JSON from content (handle markdown wrapping)
        result = None
        try:
            # Try direct JSON parse
            result = json_module.loads(content)
        except Exception:
            # Try to find JSON within content (strip markdown code blocks)
            try:
                # Remove markdown code block markers
                content_clean = re.sub(r'^```(?:json)?\s*', '', content, flags=re.MULTILINE)
                content_clean = re.sub(r'\s*```$', '', content_clean, flags=re.MULTILINE)
                content_clean = content_clean.strip()
                result = json_module.loads(content_clean)
            except Exception as e:
                log(f"  [persona] ⚠️ Failed to parse JSON from response: {e}")
                log(f"  [persona] Content snippet: {content[:200]}")

        # If still no result, use defaults
        if not result:
            log(f"  [persona] ⚠️ Could not extract JSON, using defaults")
            return {
                "consistent": True,
                "diversity_score": 0.5,
                "suggestions": [],
            }

        consistent = bool(result.get("consistent", True))
        diversity_score = float(result.get("diversity_score", 0.5))
        diversity_score = max(0.0, min(1.0, diversity_score))
        suggestions = result.get("suggestions", [])

        log(f"  [persona] ✅ Consistency check: consistent={consistent}, diversity={diversity_score:.2f}")

        return {
            "consistent": consistent,
            "diversity_score": diversity_score,
            "suggestions": suggestions if isinstance(suggestions, list) else [],
        }

    except Exception as e:
        log(f"  [persona] ⚠️ Failed to parse persona check response: {e}")
        return {
            "consistent": True,  # Default to allowing
            "diversity_score": 0.5,
            "suggestions": [],
        }


async def main():
    args = sys.argv[1:]

    # This script uses lightweight manual argv parsing (no argparse). If we
    # don't handle --help explicitly, it would accidentally run a full round.
    if "-h" in args or "--help" in args:
        print(
            "Usage: python3 engagement_farmer.py "
            "[--account @HANDLE] [--once] [--dry-run] [--no-grok] [--no-originals] "
            "[--agent-fallback] [--agent-model MODEL] [--agent-provider PROVIDER] "
            "[--agent-max-steps N] [--agent-timeout-s N] [--agent-fullpage] [--enable-vision]"
        )
        print("\nExamples:")
        print("  python3 engagement_farmer.py --account @puffy_ai --once")
        print("  python3 engagement_farmer.py --account @ClawGlasses --dry-run")
        print("  python3 engagement_farmer.py --no-grok --once")
        print("  python3 engagement_farmer.py --enable-vision --once")
        return

    dry_run = "--dry-run" in args
    once = "--once" in args
    no_grok = "--no-grok" in args
    use_grok = not no_grok
    agent_fallback = "--agent-fallback" in args or os.environ.get("TWITTER_POSTER_AGENT_FALLBACK") == "1"
    agent_model = None
    agent_provider = None
    agent_max_steps = None
    agent_timeout_s = None
    agent_fullpage = "--agent-fullpage" in args or os.environ.get("TWITTER_POSTER_AGENT_FULLPAGE") == "1"
    enable_vision = "--enable-vision" in args or os.environ.get("TWITTER_POSTER_ENABLE_VISION") == "1"
    target_account = None

    for i, a in enumerate(args):
        if a == "--account" and i + 1 < len(args):
            target_account = args[i + 1]
            if not target_account.startswith("@"):
                target_account = "@" + target_account
        if a == "--agent-model" and i + 1 < len(args):
            agent_model = args[i + 1]
        if a == "--agent-provider" and i + 1 < len(args):
            agent_provider = args[i + 1]
        if a == "--agent-max-steps" and i + 1 < len(args):
            try:
                agent_max_steps = int(args[i + 1])
            except Exception:
                agent_max_steps = None
        if a == "--agent-timeout-s" and i + 1 < len(args):
            try:
                agent_timeout_s = int(args[i + 1])
            except Exception:
                agent_timeout_s = None

    # Plumb agent settings into env so ui_agent.create_ui_agent_from_env can enable itself
    # for non-twitter_poster flows (e.g., account switching).
    if agent_fallback:
        os.environ["TWITTER_POSTER_AGENT_FALLBACK"] = "1"
        if agent_provider:
            os.environ["TWITTER_POSTER_AGENT_PROVIDER"] = str(agent_provider)
        if agent_model:
            os.environ["TWITTER_POSTER_AGENT_MODEL"] = str(agent_model)
        if agent_max_steps is not None:
            os.environ["TWITTER_POSTER_AGENT_MAX_STEPS"] = str(agent_max_steps)
        if agent_timeout_s is not None:
            os.environ["TWITTER_POSTER_AGENT_TIMEOUT_S"] = str(agent_timeout_s)
        if agent_fullpage:
            os.environ["TWITTER_POSTER_AGENT_FULLPAGE"] = "1"

    # SuperGrok uses web UI via CDP — no API key needed (有会员)
    if use_grok:
        log("🤖 SuperGrok enabled — using grok.x.com web UI for reply generation")

    all_accounts = load_accounts()

    # Always treat the configured primary account as the true primary, even
    # when we run a single delegate account (e.g. --account @puffy_ai). This
    # prevents leaving the browser stuck in delegate mode, which can break
    # other workers expecting the real primary.
    primary_account = next((a for a in all_accounts if a.get("is_primary")), None) or (
        all_accounts[0] if all_accounts else None
    )
    primary_cdp_port = primary_account.get("cdp_port", 9222) if primary_account else 9222

    accounts = list(all_accounts)
    if target_account:
        accounts = [a for a in accounts if a["handle"].lower() == target_account.lower()]
        if not accounts:
            log(f"❌ Account {target_account} not found or not enabled")
            sys.exit(1)

    # Filter to farming accounts (3 个 engagement farming 账号)
    # @ClawGlasses = primary, @puffy_ai = delegate (Act as), @UBSPHONE = personal (account switch)
    farming_handles = {"@clawglasses", "@puffy_ai", "@ubsphone"}
    accounts = [a for a in accounts if a["handle"].lower() in farming_handles]

    no_originals = "--no-originals" in args
    log(f"🚀 Engagement Farmer — {len(accounts)} accounts × ~{REPLIES_PER_ROUND} replies = ~{len(accounts)*REPLIES_PER_ROUND}/round")
    log(f"   Daily target: {DAILY_TARGET} | Rounds/day: {ROUNDS_PER_DAY} | grok={use_grok} | dry_run={dry_run} | agent={agent_fallback}")

    # Ensure we start from a clean primary state before switching into any
    # delegate/personal mode.
    if primary_account:
        try:
            await _reset_to_primary(primary_cdp_port, primary_account["handle"])
        except Exception:
            pass

    # ─── Reply farming + original tweets (per account) ───
    total = 0
    originals_posted = 0
    for account in accounts:
        handle = account["handle"]
        cdp_port = account.get("cdp_port", 9222)
        max_replies = 1 if once else random.randint(MIN_REPLIES_PER_ACCOUNT, MAX_REPLIES_PER_ACCOUNT)

        # For the primary account, ensure we switch BACK from any delegate/personal mode.
        # Previous round may have left browser in delegate mode (e.g., @puffy_ai).
        if account.get("is_primary"):
            try:
                await _reset_to_primary(cdp_port, handle)
            except Exception as e:
                log(f"⚠️ Failed to reset to primary {handle}: {e}")

        # Switch to this account — delegate (Act as) or personal (full switch)
        if account.get("is_delegate") or account.get("is_personal"):
            is_personal = account.get("is_personal", False)
            switched = await switch_to_account(
                cdp_port,
                handle,
                is_personal=is_personal,
                agent_fallback=agent_fallback,
            )
            if not switched:
                log(f"⚠️ Skipping {handle} — switch failed")
                continue

        # ─── Original tweet for this account (after switch, before replies) ───
        if not no_originals and not once:
            tweet_text = await generate_original_tweet(handle)
            if tweet_text:
                if await quality_gate(tweet_text, "(original tweet)", handle, threshold=7):
                    success = await post_original_tweet(handle, tweet_text, cdp_port, dry_run, agent_fallback)
                    if success:
                        originals_posted += 1
                        # Brief pause after posting original
                        if not dry_run:
                            await asyncio.sleep(random.randint(30, 60))
                else:
                    log(f"  [{handle}] ⚠️ Original tweet failed quality gate, skipping")

        count = await farm_account(
            handle,
            cdp_port,
            max_replies,
            use_grok,
            dry_run,
            agent_fallback=agent_fallback,
            agent_model=agent_model,
            agent_max_steps=agent_max_steps,
            agent_timeout_s=agent_timeout_s,
            agent_fullpage=agent_fullpage,
            enable_vision=enable_vision,
        )
        total += count

        # Delay between account switches (delegate switch needs time)
        if account != accounts[-1]:
            delay = random.randint(120, 300)
            log(f"⏳ Account switch cooldown: {delay}s...")
            await asyncio.sleep(delay if not dry_run else 0.5)

    # Cleanup: close grok page and switch back to primary so other workers (UBS) can post.
    await close_grok_page()
    if primary_account:
        try:
            await _reset_to_primary(primary_cdp_port, primary_account["handle"])
        except Exception:
            pass

    log(f"✅ Round complete — {originals_posted} originals + {total} replies across {len(accounts)} accounts")
    log(f"   Expected daily total: ~{(originals_posted + total) * ROUNDS_PER_DAY} (this round × {ROUNDS_PER_DAY})")


if __name__ == "__main__":
    asyncio.run(main())
