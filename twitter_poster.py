#!/usr/bin/env python3
"""
Twitter Poster - 专业发推工具
支持: RapidAPI / Browser模拟 / 定时发布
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
import random
import re
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional, List, Dict
import argparse
import fcntl
from zoneinfo import ZoneInfo

from cdp_utils import assert_cdp_endpoint_safe, normalize_cdp_endpoint
from fingerprint_browser import maybe_stop_profile_for_account, resolve_cdp_endpoint_from_account

# 配置路径
CONFIG_DIR = Path.home() / ".twitter-poster"
CONFIG_FILE = CONFIG_DIR / "config.json"
SCHEDULE_FILE = CONFIG_DIR / "schedule.json"
LOG_FILE = CONFIG_DIR / "posts.log"
VISION_CHECKS_LOG = CONFIG_DIR / "vision_checks.log"

EXPECTED_HANDLE_DEFAULT = "@ClawGlasses"
CDP_ENDPOINT_DEFAULT = "http://127.0.0.1:9222"
QUEUE_DB_FILE = Path(os.environ.get("TWITTER_POSTER_QUEUE_DB", str(CONFIG_DIR / "queue.sqlite3"))).expanduser()
ACCOUNTS_FILE = CONFIG_DIR / "accounts.json"

# ── Rate-limiting & safety defaults ──
# Keep post volume low and timing natural to avoid triggering X rate limits.
# These can be overridden per process via env vars (useful when running multiple workers).
def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)).strip())
    except Exception:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)).strip())
    except Exception:
        return default


DAILY_POST_CAP = _env_int("TWITTER_POSTER_DAILY_POST_CAP", 400)  # Max posts per day (0 = unlimited)
# Faster but still human: randomized cadence + lightweight warmup.
MIN_DELAY_BETWEEN_POSTS_S = _env_float("TWITTER_POSTER_MIN_DELAY_S", 20.0)
MAX_DELAY_BETWEEN_POSTS_S = _env_float("TWITTER_POSTER_MAX_DELAY_S", 75.0)
WARMUP_SCROLL_MIN = _env_int("TWITTER_POSTER_WARMUP_SCROLL_MIN", 1)
WARMUP_SCROLL_MAX = _env_int("TWITTER_POSTER_WARMUP_SCROLL_MAX", 2)
WARMUP_DWELL_MIN_S = _env_float("TWITTER_POSTER_WARMUP_DWELL_MIN_S", 1.0)
WARMUP_DWELL_MAX_S = _env_float("TWITTER_POSTER_WARMUP_DWELL_MAX_S", 4.0)
# Hard timeout for a single queue job. This prevents "in_progress" jobs from
# getting stuck indefinitely if Playwright/CDP hangs. (Poster backends also have
# internal timeouts, but this is the last line of defense.)
JOB_TIMEOUT_S = _env_float("TWITTER_POSTER_JOB_TIMEOUT_S", 240.0)

# ── Peak hours (Beijing time, UTC+8) ──
# Posts scheduled during peak hours get higher engagement.
# Format: list of (start_hour, end_hour) tuples in Beijing time.
PEAK_HOURS = [(8, 10), (12, 14), (18, 23)]  # 早高峰 / 午休 / 晚高峰


def is_peak_hour() -> bool:
    """Check if current time (Beijing) falls within peak engagement hours."""
    h = datetime.now(tz=ZoneInfo("Asia/Shanghai")).hour
    return any(s <= h < e for s, e in PEAK_HOURS)


def next_peak_start() -> datetime:
    """Return the next upcoming peak hour start as a datetime (Beijing time)."""
    now = datetime.now(tz=ZoneInfo("Asia/Shanghai"))
    h = now.hour
    for s, _e in PEAK_HOURS:
        if h < s:
            return now.replace(hour=s, minute=random.randint(0, 15), second=0, microsecond=0)
    # All today's peaks passed → first peak tomorrow
    tomorrow = now + timedelta(days=1)
    s0 = PEAK_HOURS[0][0]
    return tomorrow.replace(hour=s0, minute=random.randint(0, 15), second=0, microsecond=0)


class AccountManager:
    """Manage multiple X accounts, each with its own CDP port and tier.

    accounts.json example:
    [
      {
        "handle": "@ClawGlasses",
        "cdp_port": 9222,
        "cdp_endpoint": "http://127.0.0.1:9222",
        "fp_provider": "morelogin",
        "fp_profile_id": "1993240903193203",
        "fp_base_url": "http://127.0.0.1:40000",
        "fp_headless": true,
        "fp_cdp_evasion": true,
        "fp_auto_stop": false,
        "tier": "free",
        "daily_cap": 40,
        "method": "cdp",
        "enabled": true
      },
      {
        "handle": "@Oysterecosystem",
        "tier": "premium",
        "daily_cap": 100,
        "method": "api",
        "enabled": false
      },
      {
        "handle": "@SmallAccount1",
        "cdp_port": 9223,
        "tier": "free",
        "daily_cap": 30,
        "method": "cdp",
        "enabled": true
      }
    ]
    """

    def __init__(self, path: Path = ACCOUNTS_FILE):
        self.path = Path(path)
        self.accounts: List[Dict] = self._load()

    def _load(self) -> List[Dict]:
        if self.path.exists():
            with open(self.path) as f:
                return json.load(f)
        return []

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(self.accounts, f, indent=2, ensure_ascii=False)

    def get_enabled(self) -> List[Dict]:
        return [a for a in self.accounts if a.get("enabled", True)]

    def get_by_handle(self, handle: str) -> Optional[Dict]:
        handle = handle.strip().lower()
        for a in self.accounts:
            if a.get("handle", "").strip().lower() == handle:
                return a
        return None

    def cdp_endpoint_for(self, account: Dict) -> str:
        direct = normalize_cdp_endpoint(account.get("cdp_endpoint"))
        if direct:
            # Validation is strict by default (loopback-only), but this is just
            # a getter; callers may intentionally override with remote CDP.
            try:
                assert_cdp_endpoint_safe(direct)
            except Exception:
                pass
            return direct
        port = account.get("cdp_port", 9222)
        return str(normalize_cdp_endpoint(str(port)) or f"http://127.0.0.1:{port}")

    def resolve_cdp_endpoint(self, handle: str, fallback: Optional[str] = None, log_fn=None) -> Optional[str]:
        """Resolve CDP endpoint for a handle.

        Priority:
          - account.cdp_endpoint
          - account.fp_provider -> start profile, return its CDP endpoint
          - account.cdp_port
          - fallback
        """
        acc = self.get_by_handle(handle) if handle else None
        if acc:
            ep = resolve_cdp_endpoint_from_account(acc, log_fn=log_fn)
            if ep:
                return ep
        fb = normalize_cdp_endpoint(fallback)
        if fb:
            try:
                assert_cdp_endpoint_safe(fb)
            except Exception:
                pass
        return fb

    def daily_cap_for(self, account: Dict) -> int:
        return int(account.get("daily_cap", DAILY_POST_CAP))

    def add(
        self,
        handle: str,
        cdp_port: int = 9222,
        *,
        cdp_endpoint: Optional[str] = None,
        fp_provider: Optional[str] = None,
        fp_profile_id: Optional[str] = None,
        fp_base_url: Optional[str] = None,
        fp_headless: Optional[bool] = None,
        fp_cdp_evasion: Optional[bool] = None,
        fp_auto_stop: Optional[bool] = None,
        tier: str = "free",
        daily_cap: int = 40,
        method: str = "cdp",
    ) -> Dict:
        acc = {
            "handle": handle,
            "cdp_port": cdp_port,
            **({"cdp_endpoint": str(cdp_endpoint).strip()} if cdp_endpoint else {}),
            **({"fp_provider": str(fp_provider).strip()} if fp_provider else {}),
            **({"fp_profile_id": str(fp_profile_id).strip()} if fp_profile_id else {}),
            **({"fp_base_url": str(fp_base_url).strip()} if fp_base_url else {}),
            **({"fp_headless": bool(fp_headless)} if fp_headless is not None else {}),
            **({"fp_cdp_evasion": bool(fp_cdp_evasion)} if fp_cdp_evasion is not None else {}),
            **({"fp_auto_stop": bool(fp_auto_stop)} if fp_auto_stop is not None else {}),
            "tier": tier,
            "daily_cap": daily_cap,
            "method": method,
            "enabled": True,
        }
        self.accounts.append(acc)
        self.save()
        return acc

class TwitterPoster:
    """Twitter 发帖工具"""
    
    def __init__(self):
        self.config_data = self._load_config()
        self.rapidapi_key = self.config_data.get("rapidapi_key", "")
        self.rapidapi_host = self.config_data.get("rapidapi_host", "twitter-api45.p.rapidapi.com")
        # 目标发帖身份：默认主账号，避免 delegate/act-as 跑偏。
        self.expected_handle = self.config_data.get("expected_handle", EXPECTED_HANDLE_DEFAULT)
        self.cdp_endpoint = self.config_data.get("cdp_endpoint", CDP_ENDPOINT_DEFAULT)
        self._step_counter = 0
        self._ui_agent = None  # lazy init (OpenAI vision fallback)
        self._account_mgr = None  # lazy init
    
    def _load_config(self) -> Dict:
        """加载配置"""
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE) as f:
                return json.load(f)
        return {}
    
    def _save_config(self):
        """保存配置"""
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, 'w') as f:
            json.dump(self.config_data, f, indent=2)
    
    def _log(self, message: str):
        """记录日志"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = f"[{timestamp}] {message}\n"
        print(log_entry, end='')

        # Logging must never crash the worker loop.
        try:
            with open(LOG_FILE, 'a') as f:
                f.write(log_entry)
        except Exception:
            pass

    def _get_account_mgr(self) -> AccountManager:
        if self._account_mgr is None:
            self._account_mgr = AccountManager()
        return self._account_mgr

    def _resolve_cdp_endpoint_for_handle(self, expected_handle: Optional[str], cdp_endpoint: Optional[str]) -> str:
        """Resolve the CDP endpoint for this run.

        Default policy:
          - loopback only (127.0.0.1/localhost/::1)
          - reject non-loopback unless TWITTER_POSTER_ALLOW_REMOTE_CDP=1
        """
        # Explicit override wins.
        ep = normalize_cdp_endpoint(cdp_endpoint)
        if ep:
            assert_cdp_endpoint_safe(ep)
            return ep

        handle = (expected_handle or "").strip()
        mgr = self._get_account_mgr()
        if handle:
            resolved = mgr.resolve_cdp_endpoint(handle, fallback=None, log_fn=self._log)
            if resolved:
                return resolved

        fb = normalize_cdp_endpoint(self.cdp_endpoint or CDP_ENDPOINT_DEFAULT) or CDP_ENDPOINT_DEFAULT
        assert_cdp_endpoint_safe(fb)
        return fb

    @staticmethod
    def _normalize_cli_text(text: str) -> str:
        """Normalize text coming from CLI/env where escape sequences are often passed literally.

        In shells, users frequently pass `\\n` intending newlines. Treat common sequences
        conservatively without doing full unicode-escape decoding.
        """
        if text is None:
            return ""
        # Only handle the common cases that show up in tweet copy.
        text = text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
        return text
    
    # ========== RapidAPI 后端 ==========
    
    async def post_rapidapi(self, text: str, reply_to: str = None) -> Dict:
        """使用 RapidAPI 发推"""
        if not self.rapidapi_key:
            return {"error": "RapidAPI key not configured. Run: twitter-poster config"}
        
        import httpx
        
        url = f"https://{self.rapidapi_host}/tweet.php"
        
        payload = {"text": text}
        if reply_to:
            payload["reply_to"] = reply_to
        
        headers = {
            "X-RapidAPI-Key": self.rapidapi_key,
            "X-RapidAPI-Host": self.rapidapi_host,
            "Content-Type": "application/json"
        }
        
        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(url, json=payload, headers=headers, timeout=30)
                
                if response.status_code == 200:
                    result = response.json()
                    self._log(f"✅ Posted via RapidAPI: {text[:50]}...")
                    return result
                else:
                    error = f"HTTP {response.status_code}: {response.text}"
                    self._log(f"❌ RapidAPI error: {error}")
                    return {"error": error}
                    
            except Exception as e:
                self._log(f"❌ Exception: {str(e)}")
                return {"error": str(e)}

    # ========== Official X API 后端 ==========

    def _x_api_base_url(self) -> str:
        # Prefer env for CI/agents; fall back to config; default to api.x.com.
        base = (
            os.environ.get("X_API_BASE_URL")
            or self.config_data.get("x_api_base_url")
            or "https://api.x.com"
        )
        return str(base).rstrip("/")

    def _x_user_bearer_token(self) -> Optional[str]:
        return (
            os.environ.get("X_USER_BEARER_TOKEN")
            or self.config_data.get("x_user_bearer_token")
            or None
        )

    def _x_oauth1_credentials(self) -> Dict[str, Optional[str]]:
        return {
            "consumer_key": os.environ.get("X_CONSUMER_KEY") or self.config_data.get("x_consumer_key") or None,
            "consumer_secret": os.environ.get("X_CONSUMER_SECRET") or self.config_data.get("x_consumer_secret") or None,
            "access_token": os.environ.get("X_ACCESS_TOKEN") or self.config_data.get("x_access_token") or None,
            "access_token_secret": os.environ.get("X_ACCESS_TOKEN_SECRET") or self.config_data.get("x_access_token_secret") or None,
        }

    @staticmethod
    def _oauth1_auth_header(
        method: str,
        url: str,
        consumer_key: str,
        consumer_secret: str,
        access_token: str,
        access_token_secret: str,
    ) -> str:
        """Build an OAuth 1.0a HMAC-SHA1 Authorization header for a JSON request."""
        import base64
        import hashlib
        import hmac
        import time
        from urllib.parse import quote, urlparse

        def _pct(s: str) -> str:
            return quote(str(s), safe="~")

        parsed = urlparse(url)
        base_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"

        oauth_params = {
            "oauth_consumer_key": consumer_key,
            "oauth_nonce": uuid.uuid4().hex,
            "oauth_signature_method": "HMAC-SHA1",
            "oauth_timestamp": str(int(time.time())),
            "oauth_token": access_token,
            "oauth_version": "1.0",
        }

        # For JSON requests, do not include body params in signature base string.
        items = [(k, oauth_params[k]) for k in sorted(oauth_params.keys())]
        param_str = "&".join(f"{_pct(k)}={_pct(v)}" for k, v in items)

        base_elems = [_pct(method.upper()), _pct(base_url), _pct(param_str)]
        base_str = "&".join(base_elems)

        signing_key = f"{_pct(consumer_secret)}&{_pct(access_token_secret)}"
        digest = hmac.new(signing_key.encode("utf-8"), base_str.encode("utf-8"), hashlib.sha1).digest()
        signature = base64.b64encode(digest).decode("utf-8")

        oauth_params["oauth_signature"] = signature
        header_params = ", ".join(f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(oauth_params.items()))
        return f"OAuth {header_params}"

    async def post_api(
        self,
        text: str,
        reply_to: str = None,
        expected_handle: Optional[str] = None,
        timeout_s: int = 30,
    ) -> Dict:
        """Use official X API v2 to post (requires user auth with tweet.write)."""
        try:
            import httpx
        except ImportError:
            return {"error": "httpx not installed. Run: pip install httpx"}

        base = self._x_api_base_url()
        bases = [base]
        # Backward-compatible fallback (some environments still use api.twitter.com).
        if base.rstrip("/") == "https://api.x.com":
            bases.append("https://api.twitter.com")
        elif base.rstrip("/") == "https://api.twitter.com":
            bases.append("https://api.x.com")
        expected_handle = (expected_handle or self.expected_handle or EXPECTED_HANDLE_DEFAULT).strip()
        expected_username = expected_handle.lstrip("@")

        bearer = self._x_user_bearer_token()
        oauth1 = self._x_oauth1_credentials()
        use_oauth1 = not bearer and all(oauth1.values())
        if not bearer and not use_oauth1:
            return {
                "error": "X API credentials not configured. Set X_USER_BEARER_TOKEN (OAuth2 user token), "
                         "or X_CONSUMER_KEY/X_CONSUMER_SECRET/X_ACCESS_TOKEN/X_ACCESS_TOKEN_SECRET (OAuth1.0a)."
            }

        def _headers(method: str, url: str) -> Dict[str, str]:
            h = {"Content-Type": "application/json"}
            if bearer:
                h["Authorization"] = f"Bearer {bearer}"
            else:
                h["Authorization"] = self._oauth1_auth_header(
                    method,
                    url,
                    oauth1["consumer_key"],
                    oauth1["consumer_secret"],
                    oauth1["access_token"],
                    oauth1["access_token_secret"],
                )
            return h

        payload: Dict = {"text": text}
        if reply_to:
            payload["reply"] = {"in_reply_to_tweet_id": reply_to}

        async with httpx.AsyncClient(timeout=timeout_s) as client:
            last_err = None
            for b in bases:
                me_url = f"{b.rstrip('/')}/2/users/me"
                post_url = f"{b.rstrip('/')}/2/tweets"

                # Hard identity check to avoid posting from the wrong account.
                try:
                    me_resp = await client.get(me_url, headers=_headers("GET", me_url))
                except Exception as e:
                    last_err = f"X API identity check failed: {e}"
                    continue

                if me_resp.status_code == 404 and b != bases[-1]:
                    last_err = f"X API identity endpoint not found on {b}"
                    continue
                if me_resp.status_code not in (200,):
                    return {"error": f"X API identity check failed: HTTP {me_resp.status_code}: {me_resp.text}"}

                try:
                    me = me_resp.json().get("data") or {}
                    me_username = (me.get("username") or "").strip()
                except Exception:
                    me_username = ""

                if me_username and me_username.lower() != expected_username.lower():
                    return {"error": f"X API identity mismatch: token is @{me_username}, expected {expected_handle}"}

                try:
                    resp = await client.post(post_url, json=payload, headers=_headers("POST", post_url))
                except Exception as e:
                    last_err = f"X API request failed: {e}"
                    continue

                # Success or a real API error; return immediately.
                break
            else:
                return {"error": last_err or "X API request failed"}

        if resp.status_code in (200, 201):
            try:
                data = resp.json().get("data") or {}
                tweet_id = data.get("id")
            except Exception:
                tweet_id = None
            out = {"success": True, "method": "api"}
            if tweet_id:
                out["tweet_id"] = tweet_id
                out["url"] = f"https://x.com/{expected_username}/status/{tweet_id}"
            return out

        # Normalize error payload
        try:
            j = resp.json()
        except Exception:
            j = None
        if isinstance(j, dict) and j.get("errors"):
            msg = j["errors"][0].get("message") or resp.text
        else:
            msg = resp.text
        return {"error": f"X API error HTTP {resp.status_code}: {msg}"}
    
    # ========== Browser 模拟后端 ==========
    
    async def post_browser(
        self,
        text: str,
        cookies_file: str = None,
        auth_state_file: str = None,
        reply_to: str = None,
        expected_handle: Optional[str] = None,
        dry_run: bool = False,
        timeout_s: int = 180,
    ) -> Dict:
        """使用浏览器模拟发推/回复（需要 cookies 或 storage state）。

        注意：此模式会启动一个新的 Chromium（默认 headless，不会弹窗）。
        如需复用已登录 Chrome，可用 `method=cdp`。
        """
        # Respect no-popup environments: we only run this backend in headless mode.
        headless = True
        if os.environ.get("CODEX_NO_POPUP", "1") == "1" and not headless:
            return {"error": "Browser method disabled (CODEX_NO_POPUP=1). Use --method cdp/api to avoid pop-up windows."}
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return {"error": "Playwright not installed. Run: pip install playwright"}

        cookies_path = cookies_file or CONFIG_DIR / "twitter_cookies.json"
        auth_state_path = auth_state_file
        expected_handle = (expected_handle or self.expected_handle or EXPECTED_HANDLE_DEFAULT).strip()
        expected_username = expected_handle.lstrip("@")

        # Optional viewport tuning for clearer screenshots (headless only).
        viewport = {"width": 1280, "height": 720}
        vp = (os.environ.get("TWITTER_POSTER_VIEWPORT", "") or "").strip().lower()
        m = re.match(r"^(\\d{3,5})x(\\d{3,5})$", vp)
        if m:
            try:
                viewport = {"width": int(m.group(1)), "height": int(m.group(2))}
            except Exception:
                viewport = {"width": 1280, "height": 720}

        device_scale_factor = None
        dsf = (os.environ.get("TWITTER_POSTER_DEVICE_SCALE_FACTOR", "") or "").strip()
        if dsf:
            try:
                device_scale_factor = float(dsf)
                if device_scale_factor <= 0:
                    device_scale_factor = None
            except Exception:
                device_scale_factor = None

        async def _run() -> Dict:
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    headless=headless,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                    ],
                )
                try:
                    ctx_opts = {
                        "viewport": viewport,
                        "user_agent": (
                            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/121.0.0.0 Safari/537.36"
                        ),
                        "locale": "en-US",
                    }
                    if device_scale_factor is not None:
                        ctx_opts["device_scale_factor"] = device_scale_factor

                    # Prefer storage state when provided (it preserves active account selection),
                    # otherwise fall back to raw cookie injection.
                    if auth_state_path and Path(auth_state_path).exists():
                        context = await browser.new_context(
                            storage_state=str(auth_state_path),
                            **ctx_opts,
                        )
                    else:
                        context = await browser.new_context(**ctx_opts)
                        if Path(cookies_path).exists():
                            with open(cookies_path) as f:
                                cookies = json.load(f)
                            await context.add_cookies(cookies)
                        else:
                            return {"error": f"Cookies file not found: {cookies_path}"}

                    page = await context.new_page()
                    page.set_default_timeout(30000)
                    return await self._post_via_page(
                        page=page,
                        text=text,
                        reply_to=reply_to,
                        expected_handle=expected_handle,
                        expected_username=expected_username,
                        dry_run=dry_run,
                        skip_vision_check=skip_vision_check,
                    )
                finally:
                    try:
                        await browser.close()
                    except Exception:
                        pass

        try:
            return await asyncio.wait_for(_run(), timeout=timeout_s)
        except asyncio.TimeoutError:
            return {"error": f"Timeout after {timeout_s}s"}
        except Exception as e:
            return {"error": str(e)}

    async def post_cdp(
        self,
        text: str,
        reply_to: str = None,
        expected_handle: Optional[str] = None,
        cdp_endpoint: Optional[str] = None,
        dry_run: bool = False,
        timeout_s: int = 180,
        skip_vision_check: bool = False,
    ) -> Dict:
        """通过 CDP 直连复用已登录 Chrome（推荐，避免 MCP 扩展断连）。"""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return {"error": "Playwright not installed. Run: pip install playwright"}

        expected_handle = (expected_handle or self.expected_handle or EXPECTED_HANDLE_DEFAULT).strip()
        expected_username = expected_handle.lstrip("@")
        cdp_endpoint = (cdp_endpoint or self.cdp_endpoint or CDP_ENDPOINT_DEFAULT).strip()

        async def _run() -> Dict:
            async with async_playwright() as p:
                browser = await p.chromium.connect_over_cdp(cdp_endpoint)
                try:
                    context = browser.contexts[0] if browser.contexts else await browser.new_context()
                    page = await self._get_or_create_singleton_page(context)
                    page.set_default_timeout(30000)
                    return await self._post_via_page(
                        page=page,
                        text=text,
                        reply_to=reply_to,
                        expected_handle=expected_handle,
                        expected_username=expected_username,
                        dry_run=dry_run,
                        skip_vision_check=skip_vision_check,
                    )
                finally:
                    # Important: do NOT close the remote Chrome instance when connected via CDP.
                    # Closing here would kill the listening port and disrupt subsequent runs.
                    pass

        try:
            return await asyncio.wait_for(_run(), timeout=timeout_s)
        except asyncio.TimeoutError:
            return {"error": f"Timeout after {timeout_s}s"}
        except Exception as e:
            return {"error": str(e)}

    async def _get_or_create_singleton_page(self, context):
        """在同一个浏览器上下文里复用单一 automation tab，避免 tab 失控。"""
        pages = []
        try:
            pages = list(context.pages)
        except Exception:
            pages = []

        for pg in pages:
            try:
                if pg.is_closed():
                    continue
            except Exception:
                pass
            try:
                # Skip internal Chrome pages which can hang on script evaluation.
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

        pg = await context.new_page()
        try:
            await pg.goto("about:blank")
            await pg.evaluate("() => { window.name = '__twitter_poster__'; }")
        except Exception:
            pass
        return pg

    async def _install_x_routes(self, page) -> None:
        try:
            async def _stub_settings(route):
                await route.fulfill(status=200, content_type="application/json", body="{}")

            await page.route(re.compile(r".*/1\\.1/account/settings\\.json.*"), _stub_settings)
        except Exception:
            pass

    async def _dismiss_cookie_consent(self, page, where: str) -> bool:
        """Dismiss Twitter/X cookie consent overlays if present.

        Only attempts legitimate "accept/agree" clicks. If the mask remains and blocks clicks,
        we fail closed so the job can be retried later (instead of bypassing consent via DOM hacks).
        """
        try:
            # Observed blockers: twc consent mask + occasional consent dialogs/iframes.
            mask = page.locator("#twc-cc-mask, .twc-cc-mask, [id*='cc-mask'], [class*='cc-mask']")
            try:
                if await mask.count() == 0:
                    return True
            except Exception:
                return True

            rx = re.compile(r"(accept|agree|allow all|ok|got it|i agree|同意|接受|允许|好的)", re.IGNORECASE)

            async def _try_scope(scope) -> bool:
                # 1) Prefer explicit button role matches.
                try:
                    btn = scope.get_by_role("button", name=rx).first
                    if await btn.count() > 0:
                        await btn.click(timeout=8000)
                        await asyncio.sleep(0.8)
                        return True
                except Exception:
                    pass
                # 2) Visible buttons whose text matches.
                try:
                    btn2 = scope.locator("button:visible").filter(has_text=rx).first
                    if await btn2.count() > 0:
                        await btn2.click(timeout=8000)
                        await asyncio.sleep(0.8)
                        return True
                except Exception:
                    pass
                # 3) Fallback: click common clickable elements with matching text.
                try:
                    # Avoid strictness: consent UIs sometimes render div[role=button] or <a>.
                    cand = scope.locator(":visible").filter(has_text=rx).locator("button, [role='button'], a").first
                    if await cand.count() > 0:
                        await cand.click(timeout=8000)
                        await asyncio.sleep(0.8)
                        return True
                except Exception:
                    pass
                return False

            dismissed = await _try_scope(page)
            if not dismissed:
                for fr in page.frames:
                    if fr == page.main_frame:
                        continue
                    try:
                        dismissed = await _try_scope(fr)
                        if dismissed:
                            break
                    except Exception:
                        continue

            try:
                if await mask.count() > 0:
                    # Give the UI a moment to animate out after clicking Accept.
                    try:
                        await mask.first.wait_for(state="hidden", timeout=5000)
                    except Exception:
                        pass
            except Exception:
                pass

            try:
                if await mask.count() > 0:
                    await self._debug_dump(page, f"cookie_mask_blocking_{where}")
                    return False
            except Exception:
                pass
            return True
        except Exception:
            return True

    async def _wait_x_ready(self, page, where: str) -> bool:
        try:
            await page.wait_for_selector(
                'nav[aria-label="Primary"], [data-testid="primaryColumn"], '
                'button[aria-label="Account menu"], [data-testid="SideNav_AccountSwitcher_Button"]',
                timeout=45000,
            )
            return True
        except Exception:
            await self._debug_dump(page, f"not_ready_{where}")
            return False

    async def _is_x_blank_or_splash(self, page) -> bool:
        try:
            title = await page.title()
        except Exception:
            title = ""
        try:
            body_len = await page.evaluate("() => (document.body && document.body.innerText || '').trim().length")
        except Exception:
            body_len = 0
        if (title or "").strip() == "" and body_len < 20:
            return True
        try:
            nav = page.locator('nav[aria-label="Primary"], [data-testid="primaryColumn"]')
            if await nav.count() == 0 and body_len < 80:
                return True
        except Exception:
            return True
        return False

    async def _recover_x(self, page, where: str) -> bool:
        for i in range(3):
            try:
                if not await self._is_x_blank_or_splash(page):
                    if await self._wait_x_ready(page, f"{where}_try{i+1}"):
                        return True
                try:
                    await page.reload(wait_until="domcontentloaded")
                except Exception:
                    pass
                await asyncio.sleep(2)
                try:
                    await page.goto("https://x.com/home", wait_until="domcontentloaded")
                except Exception:
                    pass
                await asyncio.sleep(2)
            except Exception:
                pass
        await self._debug_dump(page, f"recover_failed_{where}")
        return False

    async def _debug_dump(self, page, tag: str, *, full_page: bool = False, prefix: str = "debug") -> None:
        try:
            dbg_dir = Path(CONFIG_DIR)
            dbg_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            return
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        safe_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", (tag or "").strip())[:120] or "dump"
        safe_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", (prefix or "").strip())[:30] or "debug"
        try:
            await page.screenshot(
                path=str(Path(CONFIG_DIR) / f"{safe_prefix}_{safe_tag}_{ts}.png"),
                full_page=bool(full_page),
            )
        except Exception:
            pass
        try:
            html = await page.content()
            (Path(CONFIG_DIR) / f"{safe_prefix}_{safe_tag}_{ts}.html").write_text(
                html[:200_000], encoding="utf-8"
            )
        except Exception:
            pass

    def _step_dumps_enabled(self) -> bool:
        v = (os.environ.get("TWITTER_POSTER_STEP_DUMPS", "") or "").strip().lower()
        return v in {"1", "true", "yes", "on"}

    def _step_dumps_full_page(self) -> bool:
        v = (os.environ.get("TWITTER_POSTER_STEP_DUMPS_FULLPAGE", "") or "").strip().lower()
        return v in {"1", "true", "yes", "on"}

    async def _step_dump(self, page, tag: str) -> None:
        """Optional step-by-step screenshots/HTML dumps for human-in-the-loop debugging.

        Enable with:
          TWITTER_POSTER_STEP_DUMPS=1
          TWITTER_POSTER_STEP_DUMPS_FULLPAGE=1  (optional)
        """
        if not self._step_dumps_enabled():
            return
        try:
            self._step_counter += 1
            step_tag = f"{self._step_counter:03d}_{tag}"
        except Exception:
            step_tag = tag
        await self._debug_dump(page, step_tag, full_page=self._step_dumps_full_page(), prefix="step")

    def _get_ui_agent(self):
        """Return a lazily initialized UI agent (OpenAI or Moonshot/Kimi) if enabled by env."""
        if self._ui_agent is not None:
            return self._ui_agent
        try:
            # Local module in this repo; optional dependency (OPENAI_API_KEY/KIMI_API_KEY).
            from ui_agent import create_ui_agent_from_env
            agent = create_ui_agent_from_env(log_fn=self._log, default_trace_root=Path(CONFIG_DIR) / "traces")
        except Exception:
            agent = None
        # Cache even when disabled to avoid repeated imports.
        self._ui_agent = agent
        return agent

    async def _active_handle_from_account_menu(self, page, where: str) -> Optional[str]:
        """Try to infer the active handle by opening the SideNav account menu and parsing its text."""
        try:
            switcher = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]').first
            if await switcher.count() == 0:
                return None
            try:
                await switcher.click(timeout=8000)
            except Exception:
                await switcher.click()
            await asyncio.sleep(0.8)

            # The menu typically contains a "Log out @handle" item which is a strong signal.
            box = page.locator('#layers div[role="dialog"]:visible, #layers div[role="menu"]:visible').first
            try:
                await box.wait_for(state="visible", timeout=4000)
            except Exception:
                return None
            txt = ""
            try:
                if await box.count() > 0:
                    # inner_text() can be slow on large DOMs; keep it bounded.
                    txt = await asyncio.wait_for(box.inner_text(), timeout=2.0)
            except Exception:
                txt = ""

            patterns = [
                re.compile(r"Log\\s*out\\s*@([A-Za-z0-9_]{1,20})", re.IGNORECASE),
                re.compile(r"退出\\s*@([A-Za-z0-9_]{1,20})", re.IGNORECASE),
            ]
            for rx in patterns:
                m = rx.search(txt or "")
                if m:
                    return "@" + (m.group(1) or "").strip()
        except Exception:
            pass
        finally:
            try:
                await page.keyboard.press("Escape")
            except Exception:
                pass
        return None

    def _is_delegate_handle(self, handle: str) -> bool:
        """Whether a handle is expected to be used via X delegate/"Act as" mode.

        This is derived from ~/.twitter-poster/accounts.json so we can apply
        different identity checks for delegate accounts (profile link often stays
        on the primary account).
        """
        try:
            mgr = self._get_account_mgr()
            acc = mgr.get_by_handle((handle or "").strip()) if handle else None
            return bool(acc and acc.get("is_delegate"))
        except Exception:
            return False

    async def _confirm_switch_accounts_modal(self, page, where: str) -> None:
        """Click X's "Switch accounts" confirmation modal if it appears.

        When switching into a delegate account, X often shows a blocking modal
        that must be accepted, otherwise the UI stays on the primary account.
        """
        rx_btn = re.compile(r"^(switch\s+accounts?|切换账号)$", re.IGNORECASE)

        async def _try_click(scope) -> bool:
            # Prefer role=button, but fall back to any visible clickable element.
            locs = [
                scope.get_by_role("button", name=rx_btn).locator(":visible").first,
                scope.locator("button:visible").filter(has_text=rx_btn).first,
                scope.locator("[role='button']:visible").filter(has_text=rx_btn).first,
                scope.locator(":visible").filter(has_text=rx_btn).locator("button, [role='button'], a").first,
            ]
            for loc in locs:
                try:
                    if await loc.count() > 0:
                        try:
                            await loc.click(timeout=8000)
                        except Exception:
                            await loc.click(timeout=8000, force=True)
                        await asyncio.sleep(0.6)
                        return True
                except Exception:
                    continue
            return False

        try:
            # Wait a moment for the modal to render.
            await asyncio.sleep(0.3)
            dlg = page.locator('div[role="dialog"]:visible').first
            if await dlg.count() > 0:
                if await _try_click(dlg):
                    return
            # Fallback: search the whole page.
            await _try_click(page)
        except Exception:
            pass

        # Best-effort: ensure any blocking mask is gone.
        try:
            mask = page.locator('#layers [data-testid="mask"]:visible').first
            if await mask.count() > 0:
                try:
                    await mask.wait_for(state="hidden", timeout=6000)
                except Exception:
                    await self._debug_dump(page, f"switch_modal_mask_blocking_{where}")
        except Exception:
            pass

    async def _verify_delegate_via_composer(self, page, expected_handle: str, where: str) -> bool:
        """Fail-closed delegate identity check.

        In X delegate mode, the sidebar profile link and switcher label often
        remain on the primary account. The most reliable signal is inside the
        composer dialog (banner or avatar testid).
        """
        expected_handle = (expected_handle or "").strip()
        if not expected_handle.startswith("@"): 
            expected_handle = "@" + expected_handle.lstrip("@")

        # First: look for global banner/toast without opening dialogs.
        try:
            rx_banner = re.compile(
                rf"you'?re\s+(posting|replying)\s+(for|as)\s+{re.escape(expected_handle)}",
                re.IGNORECASE,
            )
            rx_toast = re.compile(rf"acting\s+as\s+{re.escape(expected_handle)}", re.IGNORECASE)
            for _ in range(8):
                try:
                    if await page.get_by_text(rx_banner).locator(":visible").first.count() > 0:
                        return True
                except Exception:
                    pass
                try:
                    if await page.get_by_text(rx_toast).locator(":visible").first.count() > 0:
                        return True
                except Exception:
                    pass
                await page.wait_for_timeout(250)
        except Exception:
            pass

        # Close any dialogs first, then open the composer. Always close the composer
        # before returning so caller can interact with the underlying page (e.g. switcher).
        try:
            for _ in range(2):
                try:
                    await page.keyboard.press("Escape")
                except Exception:
                    pass
                await page.wait_for_timeout(120)
        except Exception:
            pass

        opened_dialog = False
        try:
            # Open composer: prefer clicking the SideNav "Post" button (more reliable than keybindings).
            try:
                btn = page.locator('[data-testid="SideNav_NewTweet_Button"]:visible').first
                if await btn.count() > 0:
                    await btn.click(timeout=8000)
                else:
                    # Fallback: keyboard shortcut
                    await page.keyboard.press("n")
            except Exception:
                pass
            await page.wait_for_timeout(900)

            # Prefer a dialog that contains the composer textbox.
            dialog = (
                page.locator('div[role="dialog"]:visible')
                .filter(has=page.locator('[data-testid="tweetTextarea_0"]'))
                .first
            )
            if await dialog.count() == 0:
                dialog = page.locator('div[role="dialog"]:visible').first
            if await dialog.count() == 0:
                await self._debug_dump(page, f"delegate_verify_no_dialog_{where}")
                return False
            opened_dialog = True

            # 1) Banner: "You're posting for/as @handle"
            try:
                banner = dialog.get_by_text(
                    re.compile(r"you'?re\s+(replying|posting)\s+(for|as)\s+@", re.IGNORECASE)
                ).first
                if await banner.count() > 0:
                    t = ((await banner.text_content()) or "").strip()
                    m = re.search(
                        r"you'?re\s+(?:replying|posting)\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})",
                        t,
                        re.IGNORECASE,
                    )
                    if m:
                        got = "@" + m.group(1)
                        if got.lower() == expected_handle.lower():
                            return True
                        await self._debug_dump(page, f"delegate_verify_banner_mismatch_{where}")
                        return False
            except Exception:
                pass

            # 2) Avatar container near textarea.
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
                        for (let i = 0; i < 15 && node; i++) {
                          const av = node.querySelector && node.querySelector('[data-testid^="UserAvatar-Container-"]');
                          if (av) return av.getAttribute('data-testid');
                          node = node.parentElement;
                        }
                        // Fallback: any avatar container inside the dialog (pick the last one).
                        const all = root.querySelectorAll('[data-testid^="UserAvatar-Container-"]');
                        return all.length ? all[all.length - 1].getAttribute('data-testid') : null;
                    }"""
                )
                if dt:
                    m2 = re.search(r"UserAvatar-Container-([A-Za-z0-9_]{1,20})", dt)
                    if m2:
                        got = "@" + m2.group(1)
                        if got.lower() == expected_handle.lower():
                            return True
                        await self._debug_dump(page, f"delegate_verify_avatar_mismatch_{where}")
                        return False
            except Exception:
                pass

            await self._debug_dump(page, f"delegate_verify_no_cues_{where}")
            return False
        finally:
            if opened_dialog:
                try:
                    # Close composer so the rest of the page is interactive.
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(200)
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(200)
                except Exception:
                    pass
        
        

    async def _switch_account(self, page, target_handle: str, where: str) -> Optional[str]:
        """Best-effort switch active account via SideNav account switcher menu."""
        target_handle = (target_handle or "").strip()
        if not target_handle.startswith("@"): 
            target_handle = "@" + target_handle.lstrip("@")

        is_delegate_target = self._is_delegate_handle(target_handle)

        agent = self._get_ui_agent()

        async def _agent_switch(tag: str) -> bool:
            if not agent or not getattr(agent, "enabled", False):
                return False

            async def _ok() -> bool:
                if is_delegate_target:
                    return await self._verify_delegate_via_composer(page, target_handle, f"{where}_agent_verify")
                active = await self._active_handle_from_account_menu(page, f"{where}_agent_verify")
                return bool(active and active.lower() == target_handle.lower())

            allow = re.compile(rf"({re.escape(target_handle)}|switch|account)", re.IGNORECASE)
            return await agent.run(
                page,
                goal=(
                    f"Switch the active X account to {target_handle} using the account switcher menu. "
                    f"If a confirmation modal appears, click the Switch button. "
                    f"Do NOT log out. Do NOT post/reply/like/follow."
                ),
                success_check=_ok,
                trace_tag=f"switch_account_{target_handle.lstrip('@')}_{tag}",
                click_allow_regex=allow,
            )

        try:
            switcher = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]').first
            if await switcher.count() == 0:
                await self._debug_dump(page, f"switch_no_switcher_{where}")
                try:
                    if await _agent_switch("no_switcher"):
                        return None
                except Exception:
                    pass
                return "Account switcher button not found"
            try:
                await switcher.click(timeout=8000)
            except Exception:
                await switcher.click()
            await asyncio.sleep(0.8)

            # Delegate accounts: prefer clicking the explicit "Act as" row.
            if is_delegate_target:
                try:
                    rx = re.compile(rf"@{re.escape(target_handle.lstrip('@'))}\\b", re.IGNORECASE)
                    act_btn = page.locator('#layers button[aria-label="Act as"]').filter(has_text=rx).first
                    if await act_btn.count() > 0:
                        try:
                            await act_btn.click(timeout=8000)
                        except Exception:
                            await act_btn.click(timeout=8000, force=True)
                        await asyncio.sleep(0.8)
                        await self._confirm_switch_accounts_modal(page, f"{where}_delegate")
                        await asyncio.sleep(1.0)
                        if await self._verify_delegate_via_composer(page, target_handle, f"{where}_delegate_verify"):
                            return None
                        await self._debug_dump(page, f"switch_delegate_verify_failed_{where}")
                        try:
                            if await _agent_switch("delegate_verify_failed"):
                                return None
                        except Exception:
                            pass
                        return f"Delegate switch didn't stick (want {target_handle})"
                except Exception:
                    pass

            # Personal accounts: click the first clickable element in the menu that contains the target handle.
            # X sometimes uses buttons or menuitems; avoid strict word boundaries.
            rx = re.compile(re.escape(target_handle), re.IGNORECASE)
            row = page.locator('#layers [role="menuitem"]:visible').filter(has_text=rx).first
            if await row.count() == 0:
                row = page.locator('#layers button:visible').filter(has_text=rx).first
            if await row.count() == 0:
                row = page.locator('#layers a:visible').filter(has_text=rx).first
            if await row.count() == 0:
                row = page.locator("#layers").get_by_text(rx).first
            if await row.count() == 0:
                await self._debug_dump(page, f"switch_target_missing_{where}")
                try:
                    if await _agent_switch("target_missing"):
                        return None
                except Exception:
                    pass
                return f"Target handle not found in switcher menu: {target_handle}"

            await row.click()
            await asyncio.sleep(0.8)
            await self._confirm_switch_accounts_modal(page, where)
            await asyncio.sleep(1.2)

            # Verify switch (re-open menu and parse "Log out @...").
            active = await self._active_handle_from_account_menu(page, f"{where}_verify")
            if active and active.lower() != target_handle.lower():
                await self._debug_dump(page, f"switch_verify_mismatch_{where}")
                try:
                    if await _agent_switch("verify_mismatch"):
                        return None
                except Exception:
                    pass
                return f"Switch didn't stick: active {active} (want {target_handle})"
            return None
        except Exception as e:
            await self._debug_dump(page, f"switch_exception_{where}")
            try:
                if await _agent_switch("exception"):
                    return None
            except Exception:
                pass
            return f"Switch account failed: {e}"

    async def _assert_identity(self, page, expected_handle: str, where: str, scope=None) -> Optional[str]:
        expected_handle = (expected_handle or EXPECTED_HANDLE_DEFAULT).strip()
        scope = scope or page

        is_delegate_expected = self._is_delegate_handle(expected_handle)

        # Delegate/act-as accounts have different UI invariants:
        # - profile link often stays on the primary account
        # - account switcher label often stays on the primary account
        # So we must verify inside composer (banner/avatar) instead.
        if is_delegate_expected:
            # For preflight checks, open a composer and verify we are acting as expected.
            if "preflight" in (where or ""):
                ok = await self._verify_delegate_via_composer(page, expected_handle, where)
                if ok:
                    return None
                await self._debug_dump(page, f"identity_delegate_preflight_failed_{where}")
                return f"Delegate act-as mismatch (want {expected_handle})"

            # For composer/reply dialogs, try to verify using banner text or avatar testid.
            try:
                patterns = [
                    re.compile(
                        r"you(?:'|\\u2019)?re\s+replying\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})",
                        re.IGNORECASE,
                    ),
                    re.compile(
                        r"you(?:'|\\u2019)?re\s+posting\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})",
                        re.IGNORECASE,
                    ),
                    re.compile(r"replying\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})", re.IGNORECASE),
                    re.compile(r"posting\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})", re.IGNORECASE),
                    re.compile(r"以\s*@([A-Za-z0-9_]{1,20})\s*.*(身份|名义).*(回复|评论|发布|发帖)", re.IGNORECASE),
                ]
                # Banner-based check
                candidates = [
                    scope.get_by_text(
                        re.compile(r"you(?:'|\\u2019)?re\s+(replying|posting)\s+(for|as)\s+@", re.IGNORECASE)
                    ),
                    scope.get_by_text(re.compile(r"(replying|posting)\s+(for|as)\s+@", re.IGNORECASE)),
                ]
                for cand in candidates:
                    try:
                        n = await cand.count()
                    except Exception:
                        n = 0
                    for i in range(min(5, n)):
                        try:
                            t = ((await cand.nth(i).text_content()) or "").strip()
                        except Exception:
                            t = ""
                        for rx in patterns:
                            m = rx.search(t)
                            if m:
                                got = "@" + (m.group(1) or "").strip()
                                if got.lower() == expected_handle.lower():
                                    return None
                                await self._debug_dump(page, f"identity_delegate_banner_mismatch_{where}")
                                return f"Delegate banner mismatch: {got} (want {expected_handle})"

                # Avatar testid check
                try:
                    # Choose the avatar container closest to the composer textbox.
                    dt = await page.evaluate(
                        """() => {
                            const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
                            const isVisible = (el) => {
                              if (!el) return false;
                              const r = el.getBoundingClientRect();
                              return r.width > 10 && r.height > 10 && r.bottom > 0 && r.right > 0;
                            };
                            const visible = dialogs.filter(isVisible);
                            const dlg =
                              visible.find((d) => d.querySelector('[data-testid="tweetTextarea_0"]')) ||
                              visible[0] ||
                              dialogs[0];
                            const root = dlg || document;
                            const ta =
                              root.querySelector('[data-testid="tweetTextarea_0"]') ||
                              document.querySelector('[data-testid="tweetTextarea_0"]');
                            if (!ta) return null;
                            const tr = ta.getBoundingClientRect();
                            const tx = tr.left + tr.width / 2;
                            const ty = tr.top + tr.height / 2;
                            const avatars = Array.from(root.querySelectorAll('[data-testid^="UserAvatar-Container-"]'));
                            if (!avatars.length) return null;
                            let best = null;
                            let bestDist = 1e18;
                            for (const av of avatars) {
                              const r = av.getBoundingClientRect();
                              if (r.width < 5 || r.height < 5) continue;
                              const cx = r.left + r.width / 2;
                              const cy = r.top + r.height / 2;
                              const d = Math.hypot(cx - tx, cy - ty);
                              if (d < bestDist) {
                                bestDist = d;
                                best = av.getAttribute('data-testid');
                              }
                            }
                            return best;
                        }"""
                    )
                    m = re.search(r"UserAvatar-Container-([A-Za-z0-9_]{1,20})", dt or "")
                    if m:
                        got = "@" + m.group(1)
                        if got.lower() == expected_handle.lower():
                            return None
                        await self._debug_dump(page, f"identity_delegate_avatar_mismatch_{where}")
                        return f"Delegate author mismatch: {got} (want {expected_handle})"
                except Exception:
                    pass

                await self._debug_dump(page, f"identity_delegate_no_cues_{where}")
                return f"Delegate identity not detectable (want {expected_handle})"
            except Exception:
                await self._debug_dump(page, f"identity_delegate_exception_{where}")
                return f"Delegate identity check failed (want {expected_handle})"

        # Weak signal: switcher button text sometimes includes @handle.
        try:
            switcher = page.locator('[data-testid="SideNav_AccountSwitcher_Button"]').first
            if await switcher.count() > 0:
                txt = ""
                try:
                    txt = (await switcher.inner_text()) or ""
                except Exception:
                    try:
                        txt = (await switcher.text_content()) or ""
                    except Exception:
                        txt = ""
                handles = re.findall(r"@[A-Za-z0-9_]{1,20}", txt or "")
                if handles and expected_handle.lower() not in [h.lower() for h in handles]:
                    await self._debug_dump(page, f"identity_switcher_mismatch_{where}")
                    return f"SideNav account switcher mismatch (want {expected_handle})"
        except Exception:
            pass

        # Strong preflight: open the account menu and parse the "Log out @..." row.
        if "preflight" in (where or ""):
            active = await self._active_handle_from_account_menu(page, where)
            if active and active.lower() != expected_handle.lower():
                await self._debug_dump(page, f"identity_active_menu_mismatch_{where}")
                return f"Active account mismatch: {active} (want {expected_handle})"

        # Strong signal: the sidebar Profile link should point at the active username.
        try:
            expected_username = expected_handle.lstrip("@")
            prof = page.locator('[data-testid="AppTabBar_Profile_Link"]').first
            try:
                await prof.wait_for(state="attached", timeout=8000)
            except Exception:
                pass
            if await prof.count() > 0:
                href = await prof.get_attribute("href")
                if href:
                    actual = href.strip().split("?", 1)[0].strip("/").split("/", 1)[0]
                    if actual and actual.lower() != expected_username.lower():
                        await self._debug_dump(page, f"identity_profile_link_mismatch_{where}")
                        return f"Profile link mismatch: active @{actual} (want {expected_handle})"
        except Exception:
            pass

        # Delegate/act-as banners in composer (fail-closed).
        patterns = [
            re.compile(
                r"you(?:'|\\u2019)?re\s+replying\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})",
                re.IGNORECASE,
            ),
            re.compile(
                r"you(?:'|\\u2019)?re\s+posting\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})",
                re.IGNORECASE,
            ),
            re.compile(r"replying\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})", re.IGNORECASE),
            re.compile(r"posting\s+(?:for|as)\s+@([A-Za-z0-9_]{1,20})", re.IGNORECASE),
            re.compile(r"以\s*@([A-Za-z0-9_]{1,20})\s*.*(身份|名义).*(回复|评论|发布|发帖)", re.IGNORECASE),
        ]
        try:
            candidates = [
                scope.get_by_text(
                    re.compile(r"you(?:'|\\u2019)?re\s+(replying|posting)\s+(for|as)\s+@", re.IGNORECASE)
                ),
                scope.get_by_text(re.compile(r"(replying|posting)\s+(for|as)\s+@", re.IGNORECASE)),
            ]
            for cand in candidates:
                try:
                    n = await cand.count()
                except Exception:
                    n = 0
                for i in range(min(5, n)):
                    try:
                        t = (await cand.nth(i).text_content()) or ""
                        h = ""
                        for rx in patterns:
                            m = rx.search(t)
                            if m:
                                h = (m.group(1) or "").strip()
                                break
                        if h and ("@" + h).lower() != expected_handle.lower():
                            await self._debug_dump(page, f"identity_delegate_mismatch_{where}")
                            return f"Delegate/act-as active: posting for @{h} (want {expected_handle})"
                    except Exception:
                        continue
        except Exception:
            pass
        return None

    async def _get_toast_permalink(self, page, expected_username: str) -> Optional[str]:
        try:
            toast = page.locator('[data-testid="toast"]').first
            if await toast.count() == 0:
                return None
            link = toast.locator(f'a[href^="/{expected_username}/status/"]').first
            if await link.count() > 0:
                href = await link.get_attribute("href")
                if href and "/status/" in href:
                    return "https://x.com" + href
            link2 = toast.locator('a[href*="/status/"]').first
            if await link2.count() > 0:
                href = await link2.get_attribute("href")
                if href and "/status/" in href:
                    return "https://x.com" + href
        except Exception:
            return None
        return None

    async def _find_permalink_in_current_thread(self, page, expected_username: str, needle: str) -> Optional[str]:
        needle = (needle or "").strip()
        if not needle:
            return None
        key = " ".join(needle.split())[:120]
        try:
            articles = page.locator("article").filter(has_text=key)
            try:
                await articles.first.wait_for(state="visible", timeout=15000)
            except Exception:
                pass
            n = await articles.count()
            for i in range(min(10, n)):
                a = articles.nth(i)
                link = a.locator(f'a[href^="/{expected_username}/status/"]').first
                if await link.count() > 0:
                    href = await link.get_attribute("href")
                    if href and "/status/" in href:
                        return "https://x.com" + href
        except Exception:
            return None
        return None

    async def _fallback_search_permalink(self, page, expected_username: str, needle: str) -> Optional[str]:
        try:
            from urllib.parse import quote
        except Exception:
            return None
        needle = (needle or "").strip()
        if not needle:
            return None
        key = " ".join(needle.split())[:80]
        q = quote(f'from:{expected_username} "{key}"')
        url = f"https://x.com/search?q={q}&f=live"
        try:
            await page.goto(url, wait_until="domcontentloaded")
            await asyncio.sleep(2)
            if not await self._recover_x(page, "search"):
                return None
            link = page.locator(f'a[href^="/{expected_username}/status/"]').first
            try:
                await link.wait_for(state="visible", timeout=15000)
            except Exception:
                pass
            if await link.count() > 0:
                href = await link.get_attribute("href")
                if href and "/status/" in href:
                    return "https://x.com" + href
        except Exception:
            return None
        return None

    # ── Permalink via network ──

    @staticmethod
    def _is_tweet_rest_id(v: object) -> bool:
        try:
            s = str(v)
        except Exception:
            return False
        return s.isdigit() and 10 <= len(s) <= 30

    @classmethod
    def _find_tweet_rest_id(cls, obj: object) -> Optional[str]:
        """Best-effort recursive search for a Tweet rest_id in a GraphQL response."""
        try:
            if isinstance(obj, dict):
                # Prefer tweet_results subtree (CreateTweet response).
                if "tweet_results" in obj:
                    got = cls._find_tweet_rest_id(obj.get("tweet_results"))
                    if got:
                        return got
                # Strong signal: a dict that declares itself as a Tweet.
                if obj.get("__typename") == "Tweet" and cls._is_tweet_rest_id(obj.get("rest_id")):
                    return str(obj.get("rest_id"))
                # Otherwise scan keys.
                if cls._is_tweet_rest_id(obj.get("rest_id")):
                    return str(obj.get("rest_id"))
                for v in obj.values():
                    got = cls._find_tweet_rest_id(v)
                    if got:
                        return got
            elif isinstance(obj, list):
                for it in obj:
                    got = cls._find_tweet_rest_id(it)
                    if got:
                        return got
        except Exception:
            return None
        return None

    @classmethod
    def _extract_create_tweet_rest_id(cls, payload: object) -> Optional[str]:
        """Extract the created tweet ID from CreateTweet GraphQL response payload."""
        try:
            if isinstance(payload, dict):
                rid = (
                    payload.get("data", {})
                    .get("create_tweet", {})
                    .get("tweet_results", {})
                    .get("result", {})
                    .get("rest_id")
                )
                if cls._is_tweet_rest_id(rid):
                    return str(rid)
        except Exception:
            pass
        return cls._find_tweet_rest_id(payload)

    async def _wait_create_tweet_permalink(
        self, page, expected_username: str, timeout_ms: int = 15000
    ) -> Optional[str]:
        """Wait for the CreateTweet network response and derive the posted tweet URL.

        This is substantially more reliable than toasts/search-based permalink discovery.
        """
        rx = re.compile(r"/CreateTweet(?:\\?|$)", re.IGNORECASE)
        try:
            resp = await page.wait_for_response(
                lambda r: bool(rx.search(r.url)) and (r.request.method == "POST"),
                timeout=timeout_ms,
            )
        except Exception:
            return None
        try:
            if getattr(resp, "status", 200) >= 400:
                return None
        except Exception:
            pass
        try:
            payload = await resp.json()
        except Exception:
            return None
        rid = self._extract_create_tweet_rest_id(payload)
        if not rid:
            return None
        return f"https://x.com/{expected_username}/status/{rid}"

    # ── Daily cap ──

    def _posts_today(self, handle: str) -> int:
        """Count how many posts were made today for a given handle (from queue DB).

        Note: LOG_FILE does not reliably include which handle posted, and counting it would
        mix multiple accounts and double-count queued jobs. Treat the queue DB as the
        source of truth for cap enforcement.
        """
        h = (handle or "").strip()
        if not h:
            return 0

        today = datetime.now().strftime("%Y-%m-%d")
        try:
            q = TwitterJobQueue()
            with q._connect() as conn:
                row = conn.execute(
                    """
                    SELECT COUNT(1) AS n
                    FROM jobs
                    WHERE status='posted'
                      AND lower(expected_handle) = lower(?)
                      AND posted_at >= ?
                    """,
                    (h, today),
                ).fetchone()
                return int(row["n"] if row and row["n"] is not None else 0)
        except Exception:
            return 0

    # ── Warm-up: browse /home naturally before posting ──

    async def _warmup_browse(self, page) -> None:
        """Scroll through /home timeline briefly before posting.

        This makes the session look more like a normal browsing pattern:
        open home → scroll a few times → pause → then go do the actual task.
        """
        try:
            scrolls = random.randint(WARMUP_SCROLL_MIN, WARMUP_SCROLL_MAX)
            for _ in range(scrolls):
                px = random.randint(300, 1200)
                await page.evaluate(f"window.scrollBy(0, {px})")
                dwell = random.uniform(WARMUP_DWELL_MIN_S, WARMUP_DWELL_MAX_S)
                await asyncio.sleep(dwell)
        except Exception:
            pass

    # ── GLM Vision Enhancements (Module A) ──

    async def _log_vision_check(self, check_type: str, result: Dict, *, message: str = "") -> None:
        """Log vision check results to VISION_CHECKS_LOG file.

        Args:
            check_type: Type of check (pre_check, image_quality, post_verify)
            result: Result dict from vision check
            message: Optional additional message
        """
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = (
            f"[{timestamp}] {check_type.upper()}: "
            f"ok={result.get('ok', False)}, "
            f"issues={result.get('issues', [])}, "
            f"quality_score={result.get('quality_score', 'N/A')}"
        )
        if message:
            log_entry += f" | {message}"
        log_entry += "\n"

        try:
            VISION_CHECKS_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(VISION_CHECKS_LOG, "a") as f:
                f.write(log_entry)
        except Exception:
            pass

    async def _vision_analyze(
        self, image_bytes: bytes, prompt: str, agent
    ) -> Optional[str]:
        """Helper: Analyze an image using GLM Vision agent.

        Args:
            image_bytes: Raw image bytes
            prompt: Analysis prompt
            agent: UIAgent instance

        Returns:
            Analysis text response or None on failure
        """
        import base64
        import json

        try:
            # Convert to base64 for vision API
            image_b64 = base64.b64encode(image_bytes).decode("ascii")
        except Exception:
            return None

        # Use the agent's internal _call_openai method directly
        # This avoids the autonomous loop and just does a one-shot analysis
        system_prompt = (
            "You are a visual analysis assistant for Twitter/X automation. "
            "Analyze the provided screenshot and return results as JSON. "
            "Keep responses concise and focused on the requested analysis."
        )

        try:
            response = await asyncio.wait_for(
                agent._call_openai(
                    system=system_prompt,
                    user=prompt,
                    image_b64=image_b64,
                ),
                timeout=30.0,
            )
            return response
        except asyncio.TimeoutError:
            return None
        except Exception:
            return None

    @staticmethod
    def _extract_json_from_vision(text: str) -> Dict[str, Any]:
        """Extract JSON from vision API response, handling markdown code blocks.

        Args:
            text: Raw response text from vision API

        Returns:
            Parsed JSON dict (empty if parsing fails)
        """
        import json
        import re

        t = (text or "").strip()
        if not t:
            return {}

        # Accept raw JSON or a fenced code block
        if "```" in t:
            m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", t, re.IGNORECASE)
            if m:
                t = m.group(1)

        # Try exact JSON first
        try:
            obj = json.loads(t)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            # Fallback: try to extract JSON from text if there are multiple objects
            try:
                m = re.search(r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}', t)
                if m:
                    obj = json.loads(m.group(0))
                    return obj if isinstance(obj, dict) else {}
            except Exception:
                pass
            return {}

    async def _vision_pre_check(
        self, page, text: str, expected_handle: str, agent, skip: bool = False
    ) -> Dict:
        """发帖前预览检查 (A1): 截图分析 compose 框状态.

        检查:
        - 内容是否正确渲染（换行、emoji、链接预览）
        - 图片/视频预览是否正常加载
        - compose 框是否还有残留草稿

        Args:
            page: Playwright page
            text: Expected tweet text
            expected_handle: Target account handle
            agent: UIAgent instance
            skip: If True, skip the vision check

        Returns:
            {"ok": bool, "issues": [str], "severity": str}
        """
        result = {"ok": True, "issues": [], "severity": "none"}

        if skip or not (agent and getattr(agent, "enabled", False)):
            await self._log_vision_check("pre_check", result, message="Skipped")
            return result

        try:
            # Take screenshot of composer dialog
            dialog = page.locator('div[role="dialog"]:visible').first
            if await dialog.count() == 0:
                dialog = page.locator('div[role="dialog"]').first

            if await dialog.count() == 0:
                result["ok"] = False
                result["issues"].append("Compose dialog not visible")
                result["severity"] = "critical"
                await self._log_vision_check("pre_check", result, message="Dialog not found")
                return result

            # Capture JPEG screenshot with quality 70 for smaller size
            screenshot_bytes = None
            try:
                screenshot_bytes = await page.screenshot(type="jpeg", quality=70)
            except Exception as e:
                result["ok"] = False
                result["issues"].append(f"Screenshot failed: {e}")
                result["severity"] = "warning"
                await self._log_vision_check("pre_check", result, message="Screenshot failed")
                return result

            # Build prompt for GLM Vision
            expected_text_preview = (text[:100] + "...") if len(text) > 100 else text
            prompt = (
                "Analyze this Twitter/X compose dialog screenshot. "
                "Report findings as JSON with keys: "
                "\"ok\" (bool - composer looks ready), "
                "\"issues\" (array of strings), "
                "\"has_text\" (bool), "
                "\"has_image_preview\" (bool), "
                "\"text_preview\" (string - first 50 chars of visible text), "
                "\"empty_compose\" (bool - textarea appears empty), "
                "\"identity_handle\" (string - visible @handle if any). "
                f"Expected handle: {expected_handle}, "
                f"Expected text preview: {repr(expected_text_preview)}."
            )

            # Call GLM Vision
            analysis_text = await self._vision_analyze(screenshot_bytes, prompt, agent)
            if analysis_text is None:
                result["issues"].append("Vision analysis failed or timed out (30s)")
                result["severity"] = "warning"
                await self._log_vision_check("pre_check", result, message="Analysis failed")
                return result

            # Parse JSON response
            vision_result = self._extract_json_from_vision(analysis_text)

            # Check critical issues
            issues = vision_result.get("issues", [])
            if vision_result.get("empty_compose"):
                result["ok"] = False
                result["issues"].append("Composer appears empty")
                result["severity"] = "critical"
            if vision_result.get("identity_handle") and vision_result["identity_handle"].lower() != expected_handle.lower():
                result["ok"] = False
                result["issues"].append(f"Identity mismatch: @{vision_result['identity_handle']} vs {expected_handle}")
                result["severity"] = "critical"
            result["issues"].extend(issues)

            # Log result
            await self._log_vision_check("pre_check", result, message=f"analysis={vision_result}")

        except Exception as e:
            result["ok"] = False
            result["issues"].append(f"Pre-check exception: {e}")
            result["severity"] = "warning"
            await self._log_vision_check("pre_check", result, message="Exception")

        return result

    async def _check_image_quality(self, image_path: str, agent, skip: bool = False) -> Dict:
        """图片质量分析 (A2): 分析图片质量，预测 Twitter 裁剪安全区域.

        检查:
        - 分辨率是否够 (≥600px 宽)
        - 是否模糊/过暗/过亮
        - 文字是否可读 (如果有文字)
        - 是否包含敏感内容标志
        - Twitter 裁剪后关键内容是否被切掉 (16:9 和 1:1 预览)

        Args:
            image_path: Path to image file
            agent: UIAgent instance
            skip: If True, skip the vision check

        Returns:
            {"quality_score": float (0-1), "issues": [str], "recommendation": str}
        """
        result = {
            "quality_score": 0.5,
            "issues": [],
            "recommendation": "Image looks acceptable for posting",
        }

        if skip or not (agent and getattr(agent, "enabled", False)):
            await self._log_vision_check("image_quality", result, message=f"path={image_path}, Skipped")
            return result

        try:
            # Check if image file exists
            img_path_obj = Path(image_path).expanduser()
            if not img_path_obj.exists():
                result["quality_score"] = 0.0
                result["issues"].append("Image file not found")
                result["recommendation"] = "Check image file path"
                return result

            # Analyze with PIL if available
            width, height = 0, 0
            screenshot_bytes = None
            try:
                from PIL import Image as PILImage
                from io import BytesIO
                with PILImage.open(img_path_obj) as img:
                    width, height = img.size
                    # Resize to reasonable size for vision analysis
                    max_dim = 1200
                    if max(width, height) > max_dim:
                        ratio = max_dim / max(width, height)
                        img = img.resize((int(width * ratio), int(height * ratio)))
                    # Convert to JPEG with quality 70
                    buffer = BytesIO()
                    img.convert("RGB").save(buffer, format="JPEG", quality=70)
                    screenshot_bytes = buffer.getvalue()
            except ImportError:
                # PIL not available, read raw bytes for vision
                with open(img_path_obj, "rb") as f:
                    screenshot_bytes = f.read()
            except Exception:
                result["issues"].append("Image preprocessing failed")
                result["quality_score"] = max(0.1, result["quality_score"])

            # Check resolution
            if width > 0 and width < 600:
                result["quality_score"] = max(0.2, result["quality_score"] - 0.2)
                result["issues"].append(f"Image width {width}px < 600px recommended")

            # Skip vision analysis if we don't have image bytes
            if not screenshot_bytes:
                await self._log_vision_check("image_quality", result, message=f"path={image_path}, No vision analysis")
                return result

            # Vision analysis prompt
            prompt = (
                "Analyze this image quality for Twitter posting. "
                "Report as JSON with: "
                "\"quality_score\" (float 0-1), "
                "\"issues\" (array of strings), "
                "\"recommendation\" (string), "
                "\"blurred\" (bool), "
                "\"too_dark\" (bool), "
                "\"too_bright\" (bool), "
                "\"text_readable\" (bool), "
                "\"safe_area_16_9\" (bool - key content safe in 16:9 crop), "
                "\"safe_area_1_1\" (bool - key content safe in 1:1 crop). "
                "Focus on: sharpness, brightness, text readability, "
                "and whether important content would be cropped in Twitter previews."
            )

            analysis_text = await self._vision_analyze(screenshot_bytes, prompt, agent)
            if analysis_text is None:
                result["issues"].append("Vision analysis failed or timed out (30s)")
                result["quality_score"] = max(0.3, result["quality_score"])
                await self._log_vision_check("image_quality", result, message="Analysis failed")
                return result

            # Parse vision result
            vision_result = self._extract_json_from_vision(analysis_text)

            # Merge vision results
            if "quality_score" in vision_result:
                result["quality_score"] = float(vision_result["quality_score"])
            if "issues" in vision_result:
                result["issues"].extend(vision_result["issues"])
            if "recommendation" in vision_result:
                result["recommendation"] = vision_result["recommendation"]

            # Update score based on flags
            if vision_result.get("blurred"):
                result["quality_score"] = max(0.1, result["quality_score"] - 0.3)
            if vision_result.get("too_dark") or vision_result.get("too_bright"):
                result["quality_score"] = max(0.2, result["quality_score"] - 0.2)

            # Log result
            await self._log_vision_check("image_quality", result, message=f"path={image_path}")

        except Exception as e:
            result["quality_score"] = max(0.1, result["quality_score"])
            result["issues"].append(f"Quality check exception: {e}")
            result["recommendation"] = "Manual review recommended"

        return result

    async def _vision_post_verify(
        self, page, expected_text: str, expected_handle: str, agent, skip: bool = False
    ) -> Dict:
        """发帖后验证增强 (A3): 截图验证发帖后的推文外观.

        检查:
        - 推文是否真的出现在 timeline
        - 内容是否与预期一致
        - 是否被 Twitter 折叠/限流 ("This post may violate...")
        - 互动按钮是否正常 (reply/retweet/like 可点击)

        Args:
            page: Playwright page
            expected_text: Expected tweet text
            expected_handle: Target account handle
            agent: UIAgent instance
            skip: If True, skip the vision check

        Returns:
            {"verified": bool, "visible": bool, "flagged": bool, "folded": bool}
        """
        result = {
            "verified": False,
            "visible": False,
            "flagged": False,
            "folded": False,
        }

        if skip or not (agent and getattr(agent, "enabled", False)):
            await self._log_vision_check("post_verify", result, message="Skipped")
            return result

        try:
            # Wait a moment for tweet to render
            await asyncio.sleep(1.5)

            # Capture screenshot of timeline
            screenshot_bytes = None
            try:
                screenshot_bytes = await page.screenshot(type="jpeg", quality=70)
            except Exception as e:
                await self._log_vision_check("post_verify", result, message=f"Screenshot failed: {e}")
                return result

            if not screenshot_bytes:
                await self._log_vision_check("post_verify", result, message="Screenshot failed")
                return result

            # Expected text preview
            expected_preview = (expected_text[:80] + "...") if len(expected_text) > 80 else expected_text

            # Vision analysis prompt
            prompt = (
                "Analyze this Twitter timeline screenshot to verify the posted tweet. "
                "Report as JSON with: "
                "\"verified\" (bool - tweet appears visible), "
                "\"visible\" (bool - tweet content is visible/not hidden), "
                "\"flagged\" (bool - violation warning visible), "
                "\"folded\" (bool - tweet is collapsed/show more), "
                "\"handles_visible\" (array of strings - all @handles seen), "
                "\"text_preview\" (string - first 50 chars of our tweet). "
                f"Expected handle: {expected_handle}, "
                f"Expected text preview: {repr(expected_preview)}."
            )

            analysis_text = await self._vision_analyze(screenshot_bytes, prompt, agent)
            if analysis_text is None:
                await self._log_vision_check("post_verify", result, message="Analysis failed")
                return result

            # Parse vision result
            vision_result = self._extract_json_from_vision(analysis_text)

            # Extract results
            result["verified"] = bool(vision_result.get("verified", False))
            result["visible"] = bool(vision_result.get("visible", False))
            result["flagged"] = bool(vision_result.get("flagged", False))
            result["folded"] = bool(vision_result.get("folded", False))

            # Log result
            await self._log_vision_check(
                "post_verify",
                result,
                message=f"handles={vision_result.get('handles_visible', [])}",
            )

        except Exception as e:
            await self._log_vision_check("post_verify", result, message=f"Exception: {e}")

        return result

    async def _post_via_page(
        self,
        page,
        text: str,
        reply_to: Optional[str],
        expected_handle: str,
        expected_username: str,
        dry_run: bool = False,
        skip_vision_check: bool = False,
    ) -> Dict:
        # ── Daily cap check ──
        if DAILY_POST_CAP > 0 and not dry_run:
            today_count = self._posts_today(expected_handle)
            if today_count >= DAILY_POST_CAP:
                return {"error": f"Daily post cap reached ({today_count}/{DAILY_POST_CAP}). Try again tomorrow."}

        await self._install_x_routes(page)

        await page.goto("https://x.com/home", wait_until="domcontentloaded")
        await asyncio.sleep(2)
        if not await self._recover_x(page, "home"):
            return {"error": "X UI not ready (stuck loading). Try again."}
        if not await self._dismiss_cookie_consent(page, "home"):
            return {"error": "Cookie/consent overlay blocking UI (try again later)"}

        # ── Warm-up browse before posting ──
        if not dry_run:
            await self._warmup_browse(page)

        if "login" in page.url or "flow" in page.url:
            return {"error": "Not logged in. Please login manually first."}

        is_delegate_expected = self._is_delegate_handle(expected_handle)

        # Identity preflight on /home.
        #
        # For personal accounts, we can rely on sidebar/profile link checks and reloading /home is fine.
        # For delegate accounts ("Act as"), reloading can sometimes clear the act-as state, so we:
        # - verify via composer
        # - switch if needed
        # - verify again (without reloading)
        if is_delegate_expected:
            ok = await self._verify_delegate_via_composer(page, expected_handle, "home_preflight_delegate")
            if not ok:
                sw_err = await self._switch_account(page, expected_handle, "home_preflight_delegate")
                if sw_err:
                    return {"error": sw_err}
                ok2 = await self._verify_delegate_via_composer(
                    page, expected_handle, "home_preflight_delegate_after_switch"
                )
                if not ok2:
                    return {"error": f"Delegate act-as mismatch (want {expected_handle})"}
        else:
            # This prevents silently posting from the wrong account when the composer view
            # hides some of the identity cues.
            pre_err = await self._assert_identity(page, expected_handle, "home_preflight", scope=page)
            if pre_err:
                # If the target exists in the account switcher menu, auto-switch once.
                sw_err = await self._switch_account(page, expected_handle, "home_preflight")
                if sw_err:
                    return {"error": pre_err}
                await page.goto("https://x.com/home", wait_until="domcontentloaded")
                await asyncio.sleep(2)
                pre_err2 = await self._assert_identity(page, expected_handle, "home_preflight_after_switch", scope=page)
                if pre_err2:
                    return {"error": pre_err2}

        await self._step_dump(page, "home_preflight_ok")

        net_url = None
        if reply_to:
            await page.goto(f"https://x.com/i/web/status/{reply_to}", wait_until="domcontentloaded")
            await asyncio.sleep(2)
            if not await self._recover_x(page, f"tweet_{reply_to}"):
                return {"error": "X tweet page not ready"}
            if not await self._dismiss_cookie_consent(page, f"tweet_{reply_to}"):
                return {"error": "Cookie/consent overlay blocking UI (try again later)"}

            # X Premium allows edited posts; when viewing an older version, the UI shows
            # "There's a new version of this post" with a link to the latest. Replying on the
            # older version can fail to open the composer, so click through first when present.
            try:
                latest_link = page.get_by_role("link", name=re.compile(r"latest post", re.IGNORECASE)).locator(":visible").first
                if await latest_link.count() > 0:
                    await latest_link.click()
                    await asyncio.sleep(2)
                    if not await self._recover_x(page, f"tweet_latest_{reply_to}"):
                        return {"error": "X tweet page not ready (latest)"}
                    if not await self._dismiss_cookie_consent(page, f"tweet_latest_{reply_to}"):
                        return {"error": "Cookie/consent overlay blocking UI (try again later)"}
            except Exception:
                pass

            try:
                # Prefer clicking reply within the primary tweet article (avoids picking a reply icon
                # from another tweet in the thread).
                primary = page.locator('div[role="main"] article').first
                reply_action = primary.locator('[data-testid="reply"]:visible').first
                if await reply_action.count() == 0:
                    reply_action = page.locator('[data-testid="reply"]:visible').first
                if await reply_action.count() > 0:
                    await reply_action.click()
                else:
                    reply_btn = page.get_by_role("button", name="Reply").locator(":visible")
                    if await reply_btn.count() > 0:
                        await reply_btn.first.click()
                # The reply composer is sometimes slow to mount; wait briefly for the textarea.
                try:
                    await page.wait_for_selector('[data-testid="tweetTextarea_0"]', timeout=8000)
                except Exception:
                    await asyncio.sleep(1.2)
            except Exception:
                await self._debug_dump(page, f"reply_click_failed_{reply_to}")
                # LLM fallback: try to open the reply composer via visual actions.
                agent = self._get_ui_agent()
                if agent and getattr(agent, "enabled", False):
                    async def _reply_ready() -> bool:
                        try:
                            return await page.locator('div[role="dialog"]:visible [data-testid="tweetTextarea_0"]:visible').count() > 0
                        except Exception:
                            return False
                    ok = await agent.run(
                        page,
                        goal=(
                            f"Open the Reply composer for the current tweet (id={reply_to}). "
                            f"Do NOT send. Do NOT log out. Ensure we're acting as {expected_handle}."
                        ),
                        success_check=_reply_ready,
                        trace_tag=f"reply_open_{reply_to}",
                    )
                    if not ok:
                        return {"error": "Failed to open reply composer"}
                else:
                    return {"error": "Failed to open reply composer"}

            dialog = page.locator('div[role="dialog"]:visible').first
            if await dialog.count() == 0:
                dialog = page.locator('div[role="dialog"]').first
            scope = dialog if await dialog.count() > 0 else page

            err = await self._assert_identity(page, expected_handle, f"before_reply_send_{reply_to}", scope=scope)
            if err:
                return {"error": err}

            await self._step_dump(page, f"reply_dialog_ready_{reply_to}")

            if dry_run:
                await self._debug_dump(page, f"dry_run_reply_ready_{reply_to}")
                return {"success": True, "dry_run": True, "stage": "reply_ready"}

            editor = scope.locator('[data-testid="tweetTextarea_0"]:visible').first
            if await editor.count() == 0:
                # Some pages fail to open the reply composer on first click. Retry once.
                try:
                    retry_reply = page.locator('[data-testid="reply"]:visible').first
                    if await retry_reply.count() > 0:
                        await retry_reply.click()
                        await asyncio.sleep(1.2)
                        dialog2 = page.locator('div[role="dialog"]:visible').first
                        if await dialog2.count() == 0:
                            dialog2 = page.locator('div[role="dialog"]').first
                        scope2 = dialog2 if await dialog2.count() > 0 else page
                        editor = scope2.locator('[data-testid="tweetTextarea_0"]:visible').first
                        scope = scope2
                except Exception:
                    pass
            if await editor.count() == 0:
                editor = scope.locator('[data-testid="tweetTextarea_0"]').first
            if await editor.count() == 0:
                # LLM fallback: re-open composer / focus textbox.
                agent = self._get_ui_agent()
                if agent and getattr(agent, "enabled", False):
                    async def _reply_ready() -> bool:
                        try:
                            return await page.locator('div[role="dialog"]:visible [data-testid="tweetTextarea_0"]:visible').count() > 0
                        except Exception:
                            return False
                    ok = await agent.run(
                        page,
                        goal=(
                            f"Make the Reply textbox visible and focused (tweet id={reply_to}). "
                            f"Do NOT send. Do NOT log out. Ensure we're acting as {expected_handle}."
                        ),
                        success_check=_reply_ready,
                        trace_tag=f"reply_editor_{reply_to}",
                    )
                    dialog3 = page.locator('div[role="dialog"]:visible').first
                    scope = dialog3 if await dialog3.count() > 0 else page
                    editor = scope.locator('[data-testid="tweetTextarea_0"]:visible').first
                if await editor.count() == 0:
                    await self._debug_dump(page, f"reply_editor_missing_{reply_to}")
                    return {"error": "Reply editor not found"}
            try:
                await editor.click(timeout=8000)
            except Exception:
                pass
            await editor.fill(text)
            await asyncio.sleep(0.5)

            await self._step_dump(page, f"reply_text_filled_{reply_to}")

            err2 = await self._assert_identity(page, expected_handle, f"reply_send_{reply_to}", scope=scope)
            if err2:
                return {"error": err2}

            # ── Vision pre-check: analyze reply composer before sending ──
            agent = self._get_ui_agent()
            vision_pre_ok = True
            if not dry_run and not skip_vision_check:
                try:
                    pre_result = await self._vision_pre_check(
                        page, text, expected_handle, agent, skip=False
                    )
                    if not pre_result.get("ok", True):
                        vision_pre_ok = False
                        issues = pre_result.get("issues", [])
                        self._log(f"⚠️ Vision pre-check (reply) failed: {issues}")
                except Exception as e:
                    self._log(f"⚠️ Vision pre-check (reply) exception: {e}")

            sent_via_agent = False
            send_btn = scope.locator('[data-testid="tweetButtonInline"]:visible, [data-testid="tweetButton"]:visible').first
            if await send_btn.count() == 0:
                send_btn = scope.locator('[data-testid="tweetButtonInline"], [data-testid="tweetButton"]').first
            if await send_btn.count() == 0:
                # LLM fallback: click the Reply/Send button directly.
                agent = self._get_ui_agent()
                if agent and getattr(agent, "enabled", False):
                    if not await self._dismiss_cookie_consent(page, f"reply_send_{reply_to}"):
                        return {"error": "Cookie/consent overlay blocking send (try again later)"}
                    create_task = None
                    try:
                        create_task = asyncio.create_task(self._wait_create_tweet_permalink(page, expected_username))
                    except Exception:
                        create_task = None

                    async def _sent() -> bool:
                        # Prefer network-confirmed tweet id if available.
                        if create_task and create_task.done():
                            try:
                                return bool(create_task.result())
                            except Exception:
                                pass
                        try:
                            return await page.locator('[data-testid="toast"]').count() > 0
                        except Exception:
                            return False

                    ok = await agent.run(
                        page,
                        goal=(
                            "Click the visible Reply/Send/Post button to submit the reply now. "
                            "Do not click anything else."
                        ),
                        success_check=_sent,
                        trace_tag=f"reply_send_{reply_to}",
                        click_allow_regex=re.compile(r"(reply|post|tweet|tweetbutton)", re.IGNORECASE),
                    )
                    if create_task:
                        try:
                            net_url = await asyncio.wait_for(create_task, timeout=12)
                        except Exception:
                            net_url = None
                    if not ok:
                        await self._debug_dump(page, f"reply_send_missing_{reply_to}")
                        return {"error": "Reply send button not found"}
                    sent_via_agent = True
                else:
                    await self._debug_dump(page, f"reply_send_missing_{reply_to}")
                    return {"error": "Reply send button not found"}
            if not sent_via_agent:
                if not await self._dismiss_cookie_consent(page, f"reply_send_{reply_to}"):
                    return {"error": "Cookie/consent overlay blocking send (try again later)"}
                create_task = None
                if not dry_run:
                    try:
                        create_task = asyncio.create_task(self._wait_create_tweet_permalink(page, expected_username))
                    except Exception:
                        create_task = None
                await send_btn.click()
                if create_task:
                    try:
                        net_url = await create_task
                    except Exception:
                        net_url = None
            await asyncio.sleep(2.0)
            await self._step_dump(page, f"reply_sent_{reply_to}")
        else:
            try:
                if not await self._dismiss_cookie_consent(page, "compose_open"):
                    return {"error": "Cookie/consent overlay blocking UI (try again later)"}
                compose_btn = page.locator('[data-testid="SideNav_NewTweet_Button"]:visible').first
                if await compose_btn.count() > 0:
                    await compose_btn.click()
                else:
                    post_btn = page.get_by_role("button", name=re.compile(r"post|tweet", re.IGNORECASE)).locator(":visible")
                    if await post_btn.count() > 0:
                        await post_btn.first.click()
                # Composer can be slow; wait briefly for the textarea to attach.
                try:
                    await page.wait_for_selector('[data-testid="tweetTextarea_0"]', timeout=8000)
                except Exception:
                    await asyncio.sleep(1.0)
            except Exception:
                await self._debug_dump(page, "compose_open_failed")
                # LLM fallback: open composer via visual actions.
                agent = self._get_ui_agent()
                if agent and getattr(agent, "enabled", False):
                    async def _compose_ready() -> bool:
                        try:
                            return await page.locator('div[role="dialog"]:visible [data-testid="tweetTextarea_0"]:visible').count() > 0
                        except Exception:
                            try:
                                return await page.locator('[data-testid="tweetTextarea_0"]:visible').count() > 0
                            except Exception:
                                return False
                    ok = await agent.run(
                        page,
                        goal=(
                            f"Open the New Post composer dialog. Do NOT send. Do NOT log out. "
                            f"Ensure we're acting as {expected_handle}."
                        ),
                        success_check=_compose_ready,
                        trace_tag="compose_open",
                    )
                    if not ok:
                        return {"error": "Failed to open composer"}
                else:
                    return {"error": "Failed to open composer"}

            dialog = page.locator('div[role="dialog"]:visible').first
            if await dialog.count() == 0:
                dialog = page.locator('div[role="dialog"]').first
            scope = dialog if await dialog.count() > 0 else page

            err = await self._assert_identity(page, expected_handle, "before_post_send", scope=scope)
            if err:
                return {"error": err}

            await self._step_dump(page, "compose_ready")

            if dry_run:
                await self._debug_dump(page, "dry_run_post_ready")
                return {"success": True, "dry_run": True, "stage": "post_ready"}

            editor = scope.locator('[data-testid="tweetTextarea_0"]:visible').first
            if await editor.count() == 0:
                editor = scope.locator('[data-testid="tweetTextarea_0"]').first
            if await editor.count() == 0:
                agent = self._get_ui_agent()
                if agent and getattr(agent, "enabled", False):
                    async def _compose_ready() -> bool:
                        try:
                            return await page.locator('div[role="dialog"]:visible [data-testid="tweetTextarea_0"]:visible').count() > 0
                        except Exception:
                            return False
                    ok = await agent.run(
                        page,
                        goal=(
                            f"Make the New Post textbox visible and focused. Do NOT send. Do NOT log out. "
                            f"Ensure we're acting as {expected_handle}."
                        ),
                        success_check=_compose_ready,
                        trace_tag="post_editor",
                    )
                    dialog3 = page.locator('div[role="dialog"]:visible').first
                    scope = dialog3 if await dialog3.count() > 0 else page
                    editor = scope.locator('[data-testid="tweetTextarea_0"]:visible').first
                if await editor.count() == 0:
                    await self._debug_dump(page, "post_editor_missing")
                    return {"error": "Post editor not found"}
            try:
                await editor.click(timeout=8000)
            except Exception:
                pass
            await editor.fill(text)
            await asyncio.sleep(0.5)

            await self._step_dump(page, "post_text_filled")

            err2 = await self._assert_identity(page, expected_handle, "post_send", scope=scope)
            if err2:
                return {"error": err2}

            # ── Vision pre-check: analyze composer before posting ──
            agent = self._get_ui_agent()
            vision_pre_ok = True
            if not dry_run and not skip_vision_check:
                try:
                    pre_result = await self._vision_pre_check(
                        page, text, expected_handle, agent, skip=False
                    )
                    if not pre_result.get("ok", True):
                        vision_pre_ok = False
                        issues = pre_result.get("issues", [])
                        self._log(f"⚠️ Vision pre-check failed: {issues}")
                        # For now, log warning but don't block posting (graceful fallback)
                        # Can be made blocking by adding: if not vision_pre_ok: return {"error": "..."}
                except Exception as e:
                    self._log(f"⚠️ Vision pre-check exception: {e}")

            sent_via_agent = False
            post_btn = scope.locator('[data-testid="tweetButton"]:visible, [data-testid="tweetButtonInline"]:visible').first
            if await post_btn.count() == 0:
                post_btn = scope.locator('[data-testid="tweetButton"], [data-testid="tweetButtonInline"]').first
            if await post_btn.count() == 0:
                agent = self._get_ui_agent()
                if agent and getattr(agent, "enabled", False):
                    if not await self._dismiss_cookie_consent(page, "post_send"):
                        return {"error": "Cookie/consent overlay blocking send (try again later)"}
                    create_task = None
                    try:
                        create_task = asyncio.create_task(self._wait_create_tweet_permalink(page, expected_username))
                    except Exception:
                        create_task = None

                    async def _sent() -> bool:
                        if create_task and create_task.done():
                            try:
                                return bool(create_task.result())
                            except Exception:
                                pass
                        try:
                            return await page.locator('[data-testid="toast"]').count() > 0
                        except Exception:
                            return False

                    ok = await agent.run(
                        page,
                        goal="Click the visible Post/Tweet button to submit the post now. Do not click anything else.",
                        success_check=_sent,
                        trace_tag="post_send",
                        click_allow_regex=re.compile(r"(post|tweet|tweetbutton)", re.IGNORECASE),
                    )
                    if create_task:
                        try:
                            net_url = await asyncio.wait_for(create_task, timeout=12)
                        except Exception:
                            net_url = None
                    if not ok:
                        await self._debug_dump(page, "post_send_missing")
                        return {"error": "Post send button not found"}
                    sent_via_agent = True
                else:
                    await self._debug_dump(page, "post_send_missing")
                    return {"error": "Post send button not found"}
            if not sent_via_agent:
                if not await self._dismiss_cookie_consent(page, "post_send"):
                    return {"error": "Cookie/consent overlay blocking send (try again later)"}
                create_task = None
                if not dry_run:
                    try:
                        create_task = asyncio.create_task(self._wait_create_tweet_permalink(page, expected_username))
                    except Exception:
                        create_task = None
                await post_btn.click()
                if create_task:
                    try:
                        net_url = await create_task
                    except Exception:
                        net_url = None
            await asyncio.sleep(2.0)
            await self._step_dump(page, "post_sent")

        url = net_url
        if not url:
            url = await self._get_toast_permalink(page, expected_username)
        if not url:
            url = await self._find_permalink_in_current_thread(page, expected_username, text)
        if not url:
            url = await self._fallback_search_permalink(page, expected_username, text)

        success = False
        if url:
            success = True
        else:
            try:
                success = await page.locator('[data-testid="toast"]').count() > 0
            except Exception:
                success = False

        if success:
            self._log(f"✅ Posted via UI: {text[:50]}...")
            # ── Vision post-verify: check tweet appearance ──
            vision_verify_result = {}
            if not dry_run and not skip_vision_check:
                try:
                    vision_verify_result = await self._vision_post_verify(
                        page, text, expected_handle, agent, skip=False
                    )
                    if not vision_verify_result.get("verified", False):
                        self._log(f"⚠️ Vision post-verify: tweet may not be visible/flagged")
                except Exception as e:
                    self._log(f"⚠️ Vision post-verify exception: {e}")

            resp = {"success": True, "method": "browser"}
            if url:
                resp["url"] = url
            if vision_verify_result:
                resp["vision_verify"] = vision_verify_result
            return resp

        if url:
            self._log(f"✅ Posted via UI (no toast, got url): {text[:50]}...")
            # ── Vision post-verify: check tweet appearance ──
            vision_verify_result = {}
            if not dry_run and not skip_vision_check:
                try:
                    vision_verify_result = await self._vision_post_verify(
                        page, text, expected_handle, agent, skip=False
                    )
                    if not vision_verify_result.get("verified", False):
                        self._log(f"⚠️ Vision post-verify: tweet may not be visible/flagged")
                except Exception as e:
                    self._log(f"⚠️ Vision post-verify exception: {e}")
            resp = {"success": True, "method": "browser", "url": url}
            if vision_verify_result:
                resp["vision_verify"] = vision_verify_result
            return resp

        # ── Active verification: check profile for the tweet ──
        # Toast may not appear but tweet could still be posted. Verify by visiting profile.
        self._log("🔍 Verifying post on profile page...")
        try:
            profile_url = f"https://x.com/{expected_username}"
            if reply_to:
                profile_url = f"https://x.com/{expected_username}/with_replies"
            await page.goto(profile_url, wait_until="domcontentloaded")
            await asyncio.sleep(3)
            # Look for the tweet text in the first few articles
            articles = page.locator('article[data-testid="tweet"]')
            count = await articles.count()
            check_text = text[:40].lower()
            for i in range(min(count, 5)):
                try:
                    article_text = (await articles.nth(i).inner_text()).lower()
                    if check_text in article_text:
                        # Found it! Try to extract permalink
                        links = articles.nth(i).locator('a[href*="/status/"]')
                        link_url = None
                        for j in range(await links.count()):
                            href = await links.nth(j).get_attribute("href")
                            if href and "/status/" in href and expected_username.lower() in href.lower():
                                link_url = f"https://x.com{href}" if href.startswith("/") else href
                                break
                        self._log(f"✅ Verified on profile: tweet found!")
                        # ── Vision post-verify: check tweet appearance on profile ──
                        vision_verify_result = {}
                        if not dry_run and not skip_vision_check:
                            try:
                                vision_verify_result = await self._vision_post_verify(
                                    page, text, expected_handle, agent, skip=False
                                )
                                if not vision_verify_result.get("verified", False):
                                    self._log(f"⚠️ Vision post-verify: tweet may not be visible/flagged")
                            except Exception as e:
                                self._log(f"⚠️ Vision post-verify exception: {e}")
                        resp = {"success": True, "method": "browser", "verified": True}
                        if link_url:
                            resp["url"] = link_url
                        if vision_verify_result:
                            resp["vision_verify"] = vision_verify_result
                        return resp
                except Exception:
                    continue
            self._log("⚠️ Tweet not found on profile — trying search fallback...")
        except Exception as e:
            self._log(f"⚠️ Profile verification failed ({e}) — trying search fallback...")

        # Search fallback: handles both "not found on profile" and "page crash" cases
        try:
            url = await self._fallback_search_permalink(page, expected_username, text)
            if url:
                self._log(f"✅ Posted via UI (search fallback confirmed): {text[:50]}...")
                # ── Vision post-verify: check tweet appearance on profile ──
                vision_verify_result = {}
                if not dry_run and not skip_vision_check:
                    try:
                        vision_verify_result = await self._vision_post_verify(
                            page, text, expected_handle, agent, skip=False
                        )
                        if not vision_verify_result.get("verified", False):
                            self._log(f"⚠️ Vision post-verify: tweet may not be visible/flagged")
                    except Exception as e:
                        self._log(f"⚠️ Vision post-verify exception: {e}")
                resp = {"success": True, "method": "browser", "url": url, "verified": "search_fallback"}
                if vision_verify_result:
                    resp["vision_verify"] = vision_verify_result
                return resp
        except Exception:
            pass

        await self._debug_dump(page, "post_no_confirmation")
        return {"error": "Post may have failed (no confirmation, not found on profile or search)"}

    # ========== 主要接口 ==========
    
    async def post(
        self,
        text: str,
        method: str = "auto",
        reply_to: str = None,
        expected_handle: Optional[str] = None,
        cdp_endpoint: Optional[str] = None,
        auth_state: Optional[str] = None,
        dry_run: bool = False,
        skip_vision_check: bool = False,
    ) -> Dict:
        """
        发推主入口 — 带自动验证和 fallback 重试

        执行闭环: 发帖 → 验证 → 失败则换方案重试 (max 3)

        Args:
            text: 推文内容
            method: 发帖方式 (rapidapi/api/cdp/browser/auto)
            reply_to: 回复的推文ID
            expected_handle: 目标发帖身份（默认 @ClawGlasses）
            cdp_endpoint: CDP 端点（默认 http://127.0.0.1:9222）
        """
        text = self._normalize_cli_text(text)
        if len(text) > 280:
            return {"error": "Tweet exceeds 280 characters"}

        auto_mode = (method == "auto")

        # Build ordered method list for auto fallback
        if auto_mode:
            methods_to_try = []
            bearer = self._x_user_bearer_token()
            oauth1 = self._x_oauth1_credentials()
            if bearer or all(oauth1.values()):
                methods_to_try.append("api")
            methods_to_try.append("cdp")      # CDP is most reliable
            if self.rapidapi_key:
                methods_to_try.append("rapidapi")
            methods_to_try.append("browser")   # headless Playwright last resort
        else:
            methods_to_try = [method]

        # ── Execute with auto-fallback ──
        last_error = None
        for try_method in methods_to_try:
            self._log(f"📤 Trying method: {try_method}")
            try:
                if try_method == "rapidapi":
                    res = await self.post_rapidapi(text, reply_to)
                elif try_method == "api":
                    res = await self.post_api(text, reply_to=reply_to, expected_handle=expected_handle)
                elif try_method == "cdp":
                    resolved_cdp = self._resolve_cdp_endpoint_for_handle(expected_handle, cdp_endpoint)
                    res = await self.post_cdp(
                        text,
                        reply_to=reply_to,
                        expected_handle=expected_handle,
                        cdp_endpoint=resolved_cdp,
                        dry_run=dry_run,
                        skip_vision_check=skip_vision_check,
                    )
                    # Optional: stop fingerprint profile after the CDP attempt (opt-in).
                    try:
                        mgr = self._get_account_mgr()
                        acc = mgr.get_by_handle((expected_handle or "").strip()) if expected_handle else None
                        if acc:
                            maybe_stop_profile_for_account(acc, log_fn=self._log)
                    except Exception:
                        pass
                elif try_method == "browser":
                    res = await self.post_browser(
                        text,
                        reply_to=reply_to,
                        auth_state_file=auth_state,
                        expected_handle=expected_handle,
                        dry_run=dry_run,
                    )
                else:
                    res = {"error": f"Unknown method: {try_method}"}

                if res.get("success"):
                    return res

                last_error = res.get("error", "unknown")
                self._log(f"⚠️ Method {try_method} failed: {last_error}")

                # If not auto mode, don't try other methods
                if not auto_mode:
                    return res

            except Exception as e:
                last_error = str(e)
                self._log(f"⚠️ Method {try_method} exception: {last_error}")
                if not auto_mode:
                    return {"error": last_error}

        return {"error": f"All methods failed. Last error: {last_error}"}
    
    async def post_thread(self, tweets: List[str], delay_seconds: int = 5) -> List[Dict]:
        """
        发布推文串 (Thread)
        
        Args:
            tweets: 推文列表
            delay_seconds: 每条间隔秒数
        """
        results = []
        last_tweet_id = None
        
        for i, tweet in enumerate(tweets):
            print(f"\n[{i+1}/{len(tweets)}] Posting: {tweet[:50]}...")
            
            result = await self.post(tweet, reply_to=last_tweet_id)
            results.append(result)
            
            if "error" in result:
                print(f"❌ Failed: {result['error']}")
                break
            
            # 获取 tweet ID（如果是 RapidAPI）
            if "tweet_id" in result:
                last_tweet_id = result["tweet_id"]
            
            # 延迟（除了最后一条）
            if i < len(tweets) - 1:
                print(f"⏱️  Waiting {delay_seconds}s...")
                await asyncio.sleep(delay_seconds)
        
        return results
    
    # ========== 配置管理 ==========
    
    def config(
        self,
        rapidapi_key: str = None,
        rapidapi_host: str = None,
        x_api_base_url: str = None,
        x_user_bearer_token: str = None,
        x_consumer_key: str = None,
        x_consumer_secret: str = None,
        x_access_token: str = None,
        x_access_token_secret: str = None,
        expected_handle: str = None,
        cdp_endpoint: str = None,
    ):
        """配置工具"""
        if rapidapi_key:
            self.config_data["rapidapi_key"] = rapidapi_key
            print(f"✅ RapidAPI Key saved")
        
        if rapidapi_host:
            self.config_data["rapidapi_host"] = rapidapi_host
            print(f"✅ RapidAPI Host: {rapidapi_host}")

        if x_api_base_url:
            self.config_data["x_api_base_url"] = x_api_base_url
        if x_user_bearer_token:
            self.config_data["x_user_bearer_token"] = x_user_bearer_token
        if x_consumer_key:
            self.config_data["x_consumer_key"] = x_consumer_key
        if x_consumer_secret:
            self.config_data["x_consumer_secret"] = x_consumer_secret
        if x_access_token:
            self.config_data["x_access_token"] = x_access_token
        if x_access_token_secret:
            self.config_data["x_access_token_secret"] = x_access_token_secret

        if expected_handle:
            self.config_data["expected_handle"] = expected_handle
        if cdp_endpoint:
            self.config_data["cdp_endpoint"] = cdp_endpoint
        
        self._save_config()
        
        # 显示当前配置
        print("\n📋 Current config:")
        print(f"  RapidAPI Key: {'*' * 10 if self.config_data.get('rapidapi_key') else 'Not set'}")
        print(f"  RapidAPI Host: {self.config_data.get('rapidapi_host', 'Not set')}")
    
    def show_config(self):
        """显示配置"""
        print("📋 Twitter Poster Config:")
        print(f"  Config dir: {CONFIG_DIR}")
        print(f"  Queue DB: {QUEUE_DB_FILE}")
        print(f"  RapidAPI Key: {'✅ Set' if self.config_data.get('rapidapi_key') else '❌ Not set'}")
        print(f"  RapidAPI Host: {self.config_data.get('rapidapi_host', 'twitter-api45.p.rapidapi.com')}")
        x_tok = os.environ.get("X_USER_BEARER_TOKEN") or self.config_data.get("x_user_bearer_token")
        oauth1_ok = all(
            (
                os.environ.get("X_CONSUMER_KEY") or self.config_data.get("x_consumer_key"),
                os.environ.get("X_CONSUMER_SECRET") or self.config_data.get("x_consumer_secret"),
                os.environ.get("X_ACCESS_TOKEN") or self.config_data.get("x_access_token"),
                os.environ.get("X_ACCESS_TOKEN_SECRET") or self.config_data.get("x_access_token_secret"),
            )
        )
        print(f"  X API User Token: {'✅ Set' if x_tok else '❌ Not set'}")
        print(f"  X API OAuth1: {'✅ Set' if oauth1_ok else '❌ Not set'}")
        print(f"  X API Base URL: {self._x_api_base_url()}")


class TwitterJobQueue:
    """A tiny durable job queue (SQLite) for fully automated posting.

    This queue is intentionally simple and local-only. It does not attempt to
    bypass platform protections; it just schedules + retries safely.
    """

    def __init__(self, db_path: Path = QUEUE_DB_FILE):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                  id TEXT PRIMARY KEY,
                  created_at TEXT NOT NULL,
                  not_before TEXT NOT NULL,
                  text TEXT NOT NULL,
                  reply_to TEXT,
                  method TEXT NOT NULL,
                  expected_handle TEXT,
                  cdp_endpoint TEXT,
                  auth_state TEXT,
                  dry_run INTEGER NOT NULL DEFAULT 0,
                  status TEXT NOT NULL,
                  attempts INTEGER NOT NULL DEFAULT 0,
                  max_attempts INTEGER NOT NULL DEFAULT 3,
                  last_error TEXT,
                  result_url TEXT,
                  posted_at TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_status_not_before ON jobs(status, not_before, created_at)"
            )
            # Backward-compatible migration for older DBs.
            try:
                cols = [r["name"] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()]
                if "auth_state" not in cols:
                    conn.execute("ALTER TABLE jobs ADD COLUMN auth_state TEXT")
            except Exception:
                pass

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().isoformat(timespec="seconds")

    def enqueue(
        self,
        text: str,
        reply_to: Optional[str],
        method: str,
        expected_handle: Optional[str],
        cdp_endpoint: Optional[str],
        auth_state: Optional[str],
        not_before: Optional[str],
        dry_run: bool,
        max_attempts: int,
    ) -> str:
        # Normalize at the queue boundary as a final safety net, because some callers
        # may enqueue JSON-escaped text (e.g. literal "\\n") that should become newlines.
        text = TwitterPoster._normalize_cli_text(text)
        job_id = str(uuid.uuid4())
        created_at = self._now_iso()
        nb = not_before or created_at

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs(
                  id, created_at, not_before, text, reply_to, method, expected_handle, cdp_endpoint,
                  auth_state, dry_run, status, attempts, max_attempts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    created_at,
                    nb,
                    text,
                    reply_to,
                    method,
                    expected_handle,
                    cdp_endpoint,
                    auth_state,
                    1 if dry_run else 0,
                    "queued",
                    0,
                    int(max_attempts),
                ),
            )
        return job_id

    def claim_next(self) -> Optional[Dict]:
        now = self._now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status='queued' AND not_before <= ?
                ORDER BY not_before ASC, created_at ASC
                LIMIT 1
                """,
                (now,),
            ).fetchone()
            if not row:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE jobs SET status='in_progress' WHERE id=? AND status='queued'",
                (row["id"],),
            )
            conn.execute("COMMIT")
            return {k: row[k] for k in row.keys()}

    def mark_posted(self, job_id: str, url: Optional[str]) -> None:
        with self._connect() as conn:
            conn.execute(
                # Clear last_error on success (jobs may have had transient verification failures).
                "UPDATE jobs SET status='posted', result_url=?, posted_at=?, last_error=NULL WHERE id=?",
                (url, self._now_iso(), job_id),
            )

    def mark_failed(self, job_id: str, attempts: int, error: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='failed', attempts=?, last_error=? WHERE id=?",
                (attempts, error, job_id),
            )

    def mark_retry(self, job_id: str, attempts: int, error: str, not_before: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='queued', attempts=?, last_error=?, not_before=? WHERE id=?",
                (attempts, error, not_before, job_id),
            )

    def stats(self) -> Dict:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(1) AS n FROM jobs GROUP BY status"
            ).fetchall()
        return {r["status"]: r["n"] for r in rows}

    def recent(self, status: Optional[str] = "posted", limit: int = 20) -> List[Dict]:
        """Return recent jobs (for auditing/verification)."""
        st = (status or "").strip()
        lim = max(1, min(int(limit or 20), 200))
        with self._connect() as conn:
            if st:
                rows = conn.execute(
                    """
                    SELECT
                      id, status, expected_handle, reply_to, method,
                      attempts, max_attempts, created_at, not_before,
                      posted_at, result_url, last_error
                    FROM jobs
                    WHERE status=?
                    ORDER BY COALESCE(posted_at, created_at) DESC, created_at DESC
                    LIMIT ?
                    """,
                    (st, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT
                      id, status, expected_handle, reply_to, method,
                      attempts, max_attempts, created_at, not_before,
                      posted_at, result_url, last_error
                    FROM jobs
                    ORDER BY COALESCE(posted_at, created_at) DESC, created_at DESC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
        return [{k: r[k] for k in r.keys()} for r in rows]


def _is_retryable_job_error(err: str) -> bool:
    if not err:
        return True
    e = err.lower()
    # Fail-closed on identity / login / delegate issues: retrying will likely loop.
    non_retryable = [
        "not logged in",
        "account switcher mismatch",
        "delegate/act-as active",
        "x api credentials not configured",
        "x api identity mismatch",
        "x api identity check failed",
        "http 401",
        "http 403",
    ]
    if any(s in e for s in non_retryable):
        return False
    return True


def _safe_normalize_cdp_endpoint(value: Optional[str]) -> Optional[str]:
    """Best-effort normalize endpoint string for comparisons/logging."""
    try:
        ep = normalize_cdp_endpoint(value)
        return str(ep).strip() if ep else None
    except Exception:
        if value is None:
            return None
        raw = str(value).strip()
        return raw or None


def _acquire_worker_lock(db_path: Path):
    """Acquire a non-blocking, per-queue worker lock.

    Returns tuple:
      - ("ok", file_handle, lock_path): lock acquired
      - ("busy", None, lock_path): another worker already holds lock
      - ("error", None, lock_path): lock path unavailable (permission/fs)
    """
    lock_path = Path(str(db_path) + ".worker.lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(lock_path, "a+")
    except Exception:
        return ("error", None, lock_path)

    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return ("busy", None, lock_path)
    except Exception:
        fh.close()
        return ("error", None, lock_path)

    try:
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}\n")
        fh.flush()
    except Exception:
        pass
    return ("ok", fh, lock_path)


async def run_queue_worker(
    poster: TwitterPoster,
    queue: TwitterJobQueue,
    poll_s: int = 5,
    run_once: bool = False,
    stop_on_block: bool = True,
) -> None:
    """Run until interrupted. Claims queued jobs and posts them."""
    poster._log(
        f"🧭 Worker config: DAILY_POST_CAP={DAILY_POST_CAP}, "
        f"delay_s=[{MIN_DELAY_BETWEEN_POSTS_S:.0f},{MAX_DELAY_BETWEEN_POSTS_S:.0f}], "
        f"warmup_scroll=[{WARMUP_SCROLL_MIN},{WARMUP_SCROLL_MAX}], "
        f"warmup_dwell_s=[{WARMUP_DWELL_MIN_S:.0f},{WARMUP_DWELL_MAX_S:.0f}]"
    )
    consecutive_blocked = 0

    while True:
        job = queue.claim_next()
        if not job:
            if run_once:
                return
            await asyncio.sleep(max(1, int(poll_s)))
            continue

        job_id = job.get("id")
        method = job.get("method") or "cdp"
        expected_handle = job.get("expected_handle") or None
        cdp_endpoint = job.get("cdp_endpoint") or None
        worker_cdp_endpoint = cdp_endpoint
        auth_state = job.get("auth_state") or None
        dry_run = bool(job.get("dry_run") or 0)
        max_attempts = int(job.get("max_attempts") or 3)
        attempts = int(job.get("attempts") or 0)

        # Mac-2 CDP migration safety:
        # queued jobs may carry stale endpoint snapshots (e.g. old 9224). When
        # a target handle is known, prefer the current accounts.json mapping.
        if method in ("cdp", "auto") and expected_handle:
            try:
                mapped = poster._resolve_cdp_endpoint_for_handle(expected_handle, None)
                mapped_norm = _safe_normalize_cdp_endpoint(mapped)
                queued_norm = _safe_normalize_cdp_endpoint(cdp_endpoint)
                if mapped_norm:
                    worker_cdp_endpoint = mapped_norm
                    if queued_norm != mapped_norm:
                        poster._log(
                            f"🔁 Worker CDP remap {expected_handle}: "
                            f"{queued_norm or 'job-none'} -> {mapped_norm}"
                        )
            except Exception as e:
                poster._log(f"⚠️ Worker CDP remap skipped for {expected_handle}: {e}")

        try:
            # Normalize again at execution time: protects against legacy jobs that
            # were enqueued before normalization existed, or external writers.
            job_text = TwitterPoster._normalize_cli_text(job.get("text") or "")
            # Final safety net: even if a backend hangs, the worker should recover
            # and mark the job retryable/failed instead of leaving it in_progress forever.
            result = await asyncio.wait_for(
                poster.post(
                    job_text,
                    method=method,
                    reply_to=job.get("reply_to") or None,
                    expected_handle=expected_handle,
                    cdp_endpoint=worker_cdp_endpoint,
                    auth_state=auth_state,
                    dry_run=dry_run,
                ),
                timeout=max(30.0, float(JOB_TIMEOUT_S or 0)),
            )
        except asyncio.TimeoutError:
            result = {"error": f"Worker timeout after {JOB_TIMEOUT_S:.0f}s"}
        except Exception as e:
            result = {"error": f"Worker exception: {type(e).__name__}: {e}"}

        if result.get("success"):
            consecutive_blocked = 0
            queue.mark_posted(job_id, result.get("url"))
            # Random delay between consecutive posts to appear human
            delay = random.uniform(MIN_DELAY_BETWEEN_POSTS_S, MAX_DELAY_BETWEEN_POSTS_S)
            poster._log(f"⏳ Cooling down {delay:.0f}s before next job…")
            await asyncio.sleep(delay)
            continue

        err = (result.get("error") or "unknown error").strip()
        # Daily cap is not an execution failure; defer without consuming an attempt.
        if "daily post cap reached" in err.lower():
            tomorrow = datetime.now() + timedelta(days=1)
            nb_dt = tomorrow.replace(
                hour=0,
                minute=random.randint(0, 15),
                second=random.randint(0, 59),
                microsecond=0,
            )
            nb = nb_dt.isoformat(timespec="seconds")
            queue.mark_retry(job_id, attempts, err, nb)
            poster._log(
                f"⏸️ Daily cap reached for {expected_handle or ''} — "
                f"deferring job {job_id[:8]} until {nb}"
            )
            await asyncio.sleep(max(1, int(poll_s)))
            continue

        attempts += 1

        # If we look blocked (login/delegate mismatch), stop to avoid loops.
        if stop_on_block and not _is_retryable_job_error(err):
            queue.mark_failed(job_id, attempts, err)
            consecutive_blocked += 1
            if consecutive_blocked >= 1:
                return
            continue

        if attempts >= max_attempts:
            queue.mark_failed(job_id, attempts, err)
            continue

        # Exponential backoff (seconds): 30, 60, 120, 240...
        backoff_s = 30 * (2 ** max(0, attempts - 1))
        # Add jitter to avoid thundering herd
        jitter = random.uniform(0, backoff_s * 0.3)
        total_backoff = backoff_s + jitter
        nb = (datetime.now() + timedelta(seconds=total_backoff)).isoformat(timespec="seconds")
        queue.mark_retry(job_id, attempts, err, nb)
        poster._log(f"🔄 Job {job_id[:8]} retry #{attempts} in {total_backoff:.0f}s")

# ========== 命令行接口 ==========

def main():
    parser = argparse.ArgumentParser(
        description='🦞 Twitter Poster - Professional Tweet Tool',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 配置 RapidAPI Key
  twitter-poster config --rapidapi-key YOUR_KEY
  
  # 发一条推文
  twitter-poster post "Hello World! 🦞"
  
  # 使用 Browser 模式
  twitter-poster post "Hello" --method browser
  
  # 发布推文串
  twitter-poster thread tweet1.txt tweet2.txt tweet3.txt
  
  # 从文件发推
  twitter-poster file post.txt
        """
    )
    
    subparsers = parser.add_subparsers(dest='command', help='命令')
    
    # config 命令
    config_parser = subparsers.add_parser('config', help='配置')
    config_parser.add_argument('--rapidapi-key', help='RapidAPI Key')
    config_parser.add_argument('--rapidapi-host', default=None, help='RapidAPI Host (default: twitter-api45.p.rapidapi.com)')
    config_parser.add_argument('--x-api-base-url', default=None, help='Official X API base url (default: https://api.x.com)')
    config_parser.add_argument('--x-user-bearer-token', default=None, help='OAuth2 user token (scopes: tweet.write + users.read recommended)')
    config_parser.add_argument('--x-consumer-key', default=None, help='OAuth1.0a consumer key')
    config_parser.add_argument('--x-consumer-secret', default=None, help='OAuth1.0a consumer secret')
    config_parser.add_argument('--x-access-token', default=None, help='OAuth1.0a access token')
    config_parser.add_argument('--x-access-token-secret', default=None, help='OAuth1.0a access token secret')
    config_parser.add_argument('--expected-handle', default=None, help=f'默认目标身份（默认 {EXPECTED_HANDLE_DEFAULT}）')
    config_parser.add_argument('--cdp-endpoint', default=None, help=f'默认 CDP 端点（默认 {CDP_ENDPOINT_DEFAULT}）')
    
    # post 命令
    post_parser = subparsers.add_parser('post', help='发推')
    post_parser.add_argument('text', help='推文内容')
    post_parser.add_argument('--method', choices=['rapidapi', 'api', 'cdp', 'browser', 'auto'], default='auto', help='发帖方式')
    post_parser.add_argument('--reply-to', help='回复的推文ID')
    post_parser.add_argument('--image', default=None, help='图片路径（带图发帖前质量检查）')
    post_parser.add_argument('--expected-handle', default=None, help=f'目标身份（默认 {EXPECTED_HANDLE_DEFAULT}）')
    post_parser.add_argument('--cdp-endpoint', default=None, help=f'CDP 端点（默认 {CDP_ENDPOINT_DEFAULT}）')
    post_parser.add_argument('--auth-state', default=None, help='Playwright storage state JSON（用于 browser 模式，保留多账号当前激活态）')
    post_parser.add_argument('--step-dumps', action='store_true', help='关键步骤截图+HTML（写入 ~/.twitter-poster/step_*.png/html）')
    post_parser.add_argument('--step-dumps-fullpage', action='store_true', help='step dumps 使用 fullPage（更慢但更完整）')
    post_parser.add_argument('--viewport', default=None, help='browser 模式 viewport（如 1600x900）')
    post_parser.add_argument('--device-scale-factor', type=float, default=None, help='browser 模式 deviceScaleFactor（如 2.0）')
    post_parser.add_argument('--agent-fallback', action='store_true', help='启用 LLM 视觉 fallback（OPENAI_API_KEY / KIMI_API_KEY 或 codex-cli/ollama 本地；仅在关键步骤失败时调用）')
    post_parser.add_argument('--agent-provider', choices=['auto', 'openai', 'moonshot', 'codex-cli', 'ollama', 'glm'], default=None, help='agent provider（默认 auto：优先 OPENAI_API_KEY，否则 KIMI_API_KEY；都没有则尝试 codex-cli/ollama）')
    post_parser.add_argument('--agent-model', default=None, help='LLM 模型名（默认：OpenAI=gpt-4o-mini；Moonshot=moonshot-v1-8k-vision-preview）')
    post_parser.add_argument('--agent-max-steps', type=int, default=None, help='agent 单次最多步骤（默认 6）')
    post_parser.add_argument('--agent-timeout-s', type=int, default=None, help='agent 单次超时秒数（默认 45）')
    post_parser.add_argument('--agent-fullpage', action='store_true', help='agent 观测截图使用 fullPage（更慢但更完整）')
    post_parser.add_argument('--dry-run', action='store_true', help='只跑到打开 composer + 身份校验，不点击发送')
    post_parser.add_argument('--skip-vision-check', action='store_true', help='跳过 GLM Vision 预览检查（性能模式）')

    # thread 命令
    thread_parser = subparsers.add_parser('thread', help='发布推文串')
    thread_parser.add_argument('files', nargs='+', help='推文文件列表（每行一个推文）')
    thread_parser.add_argument('--delay', type=int, default=5, help='间隔秒数')
    
    # file 命令
    file_parser = subparsers.add_parser('file', help='从文件发推')
    file_parser.add_argument('filepath', help='文件路径')
    file_parser.add_argument('--method', choices=['rapidapi', 'api', 'cdp', 'browser', 'auto'], default='auto')
    file_parser.add_argument('--expected-handle', default=None, help=f'目标身份（默认 {EXPECTED_HANDLE_DEFAULT}）')
    file_parser.add_argument('--cdp-endpoint', default=None, help=f'CDP 端点（默认 {CDP_ENDPOINT_DEFAULT}）')
    file_parser.add_argument('--auth-state', default=None, help='Playwright storage state JSON（用于 browser 模式，保留多账号当前激活态）')
    file_parser.add_argument('--step-dumps', action='store_true', help='关键步骤截图+HTML（写入 ~/.twitter-poster/step_*.png/html）')
    file_parser.add_argument('--step-dumps-fullpage', action='store_true', help='step dumps 使用 fullPage（更慢但更完整）')
    file_parser.add_argument('--viewport', default=None, help='browser 模式 viewport（如 1600x900）')
    file_parser.add_argument('--device-scale-factor', type=float, default=None, help='browser 模式 deviceScaleFactor（如 2.0）')
    file_parser.add_argument('--agent-fallback', action='store_true', help='启用 LLM 视觉 fallback（OPENAI_API_KEY / KIMI_API_KEY 或 codex-cli/ollama 本地；仅在关键步骤失败时调用）')
    file_parser.add_argument('--agent-provider', choices=['auto', 'openai', 'moonshot', 'codex-cli', 'ollama', 'glm'], default=None, help='agent provider（默认 auto：优先 OPENAI_API_KEY，否则 KIMI_API_KEY；都没有则尝试 codex-cli/ollama）')
    file_parser.add_argument('--agent-model', default=None, help='LLM 模型名（默认：OpenAI=gpt-4o-mini；Moonshot=moonshot-v1-8k-vision-preview）')
    file_parser.add_argument('--agent-max-steps', type=int, default=None, help='agent 单次最多步骤（默认 6）')
    file_parser.add_argument('--agent-timeout-s', type=int, default=None, help='agent 单次超时秒数（默认 45）')
    file_parser.add_argument('--agent-fullpage', action='store_true', help='agent 观测截图使用 fullPage（更慢但更完整）')
    file_parser.add_argument('--dry-run', action='store_true', help='只跑到打开 composer + 身份校验，不点击发送')
    file_parser.add_argument('--skip-vision-check', action='store_true', help='跳过 GLM Vision 预览检查（性能模式）')

    # show-config 命令
    subparsers.add_parser('show-config', help='显示配置')
    
    # log 命令
    subparsers.add_parser('log', help='查看日志')

    # enqueue 命令（无人值守队列）
    enqueue_parser = subparsers.add_parser('enqueue', help='加入发帖队列（无人值守）')
    enqueue_parser.add_argument('text', help='推文内容')
    # Default to CDP (no pop-up, most stable). Auto is allowed for advanced fallback workflows.
    enqueue_parser.add_argument('--method', choices=['rapidapi', 'api', 'cdp', 'browser', 'auto'], default='cdp', help='发帖方式')
    enqueue_parser.add_argument('--reply-to', help='回复的推文ID')
    enqueue_parser.add_argument('--expected-handle', default=None, help=f'目标身份（默认 {EXPECTED_HANDLE_DEFAULT}）')
    enqueue_parser.add_argument('--cdp-endpoint', default=None, help=f'CDP 端点（默认 {CDP_ENDPOINT_DEFAULT}）')
    enqueue_parser.add_argument('--auth-state', default=None, help='Playwright storage state JSON（用于 browser 模式，保留多账号当前激活态）')
    enqueue_parser.add_argument('--not-before', default=None, help='不早于该时间执行（ISO，如 2026-02-08T10:00:00）')
    enqueue_parser.add_argument('--peak-only', action='store_true', help='如果当前不在高峰时段，自动推迟到下一个高峰')
    enqueue_parser.add_argument('--dry-run', action='store_true', help='只跑到打开 composer + 身份校验，不点击发送')
    enqueue_parser.add_argument('--max-attempts', type=int, default=3, help='最大重试次数')
    enqueue_parser.add_argument('--skip-vision-check', action='store_true', help='跳过 GLM Vision 预览检查（性能模式）')

    # worker 命令（队列执行器）
    worker_parser = subparsers.add_parser('worker', help='运行队列执行器（无人值守）')
    worker_parser.add_argument('--poll', type=int, default=5, help='无任务时轮询间隔（秒）')
    worker_parser.add_argument('--once', action='store_true', help='只处理一个任务（如有）就退出')
    worker_parser.add_argument('--no-stop-on-block', action='store_true', help='遇到登录/身份阻断也继续跑（不推荐）')
    worker_parser.add_argument('--peak-only', action='store_true', help='仅在高峰时段执行（非高峰自动 sleep）')
    worker_parser.add_argument('--agent-fallback', action='store_true', help='worker 启用 LLM 视觉 fallback（OPENAI_API_KEY / KIMI_API_KEY 或 codex-cli/ollama 本地）')
    worker_parser.add_argument('--agent-provider', choices=['auto', 'openai', 'moonshot', 'codex-cli', 'ollama', 'glm'], default=None, help='agent provider（默认 auto：优先 OPENAI_API_KEY，否则 KIMI_API_KEY；都没有则尝试 codex-cli/ollama）')
    worker_parser.add_argument('--agent-model', default=None, help='LLM 模型名（默认：OpenAI=gpt-4o-mini；Moonshot=moonshot-v1-8k-vision-preview）')
    worker_parser.add_argument('--agent-max-steps', type=int, default=None, help='agent 单次最多步骤（默认 6）')
    worker_parser.add_argument('--agent-timeout-s', type=int, default=None, help='agent 单次超时秒数（默认 45）')
    worker_parser.add_argument('--agent-fullpage', action='store_true', help='agent 观测截图使用 fullPage（更慢但更完整）')

    # queue-stats 命令
    subparsers.add_parser('queue-stats', help='查看队列统计')

    # recent 命令（审计用：最近已发/失败 jobs）
    recent_parser = subparsers.add_parser('recent', help='查看最近 jobs（默认 posted）')
    recent_parser.add_argument('--status', default='posted', help='状态：posted/failed/queued/in_progress/all')
    recent_parser.add_argument('--limit', type=int, default=20, help='条数（1-200）')
    recent_parser.add_argument('--json', action='store_true', help='输出 JSON')

    # cleanup-artifacts 命令（清理 debug/step/traces 截图缓存）
    cleanup_parser = subparsers.add_parser('cleanup-artifacts', help='清理 debug/step/traces 缓存（默认只预览）')
    cleanup_parser.add_argument('--days', type=int, default=7, help='清理多少天前的文件')
    cleanup_parser.add_argument('--apply', action='store_true', help='实际删除（默认只预览）')

    # ── 账号管理 ──
    acc_parser = subparsers.add_parser('accounts', help='查看/管理多账号')
    acc_sub = acc_parser.add_subparsers(dest='acc_cmd')
    acc_sub.add_parser('list', help='列出所有账号')
    acc_add = acc_sub.add_parser('add', help='添加账号')
    acc_add.add_argument('handle', help='账号 handle（如 @ClawGlasses）')
    acc_add.add_argument('--cdp-port', type=int, default=9222, help='CDP 端口')
    acc_add.add_argument('--cdp-endpoint', default=None, help='CDP 端点（可选，优先于 --cdp-port）')
    acc_add.add_argument('--fp-provider', choices=['morelogin', 'adspower'], default=None, help='指纹浏览器 provider（可选）')
    acc_add.add_argument('--fp-profile-id', default=None, help='指纹浏览器 profile/env id（可选）')
    acc_add.add_argument('--fp-base-url', default=None, help='指纹浏览器 Local API base url（可选，如 http://127.0.0.1:40000）')
    acc_add.add_argument('--fp-headless', action='store_true', help='指纹浏览器启动 headless（可选）')
    acc_add.add_argument('--fp-cdp-evasion', action='store_true', help='指纹浏览器 CDP evasion（MoreLogin 可选）')
    acc_add.add_argument('--fp-auto-stop', action='store_true', help='发帖后自动关闭 profile（可选）')
    acc_add.add_argument('--tier', choices=['free', 'premium'], default='free', help='账号等级')
    acc_add.add_argument('--daily-cap', type=int, default=40, help='每日上限')
    acc_add.add_argument('--method', choices=['cdp', 'browser', 'api'], default='cdp', help='发帖方式')

    # peak-info 命令
    subparsers.add_parser('peak-info', help='查看当前高峰时段状态')
    
    args = parser.parse_args()
    
    poster = TwitterPoster()

    # Map CLI debug knobs to env vars (used by runtime helpers).
    if getattr(args, "step_dumps", False):
        os.environ["TWITTER_POSTER_STEP_DUMPS"] = "1"
    if getattr(args, "step_dumps_fullpage", False):
        os.environ["TWITTER_POSTER_STEP_DUMPS_FULLPAGE"] = "1"
    if getattr(args, "viewport", None):
        os.environ["TWITTER_POSTER_VIEWPORT"] = str(getattr(args, "viewport"))
    if getattr(args, "device_scale_factor", None) is not None:
        os.environ["TWITTER_POSTER_DEVICE_SCALE_FACTOR"] = str(getattr(args, "device_scale_factor"))
    if getattr(args, "agent_fallback", False):
        os.environ["TWITTER_POSTER_AGENT_FALLBACK"] = "1"
    if getattr(args, "agent_provider", None):
        os.environ["TWITTER_POSTER_AGENT_PROVIDER"] = str(getattr(args, "agent_provider"))
    if getattr(args, "agent_model", None):
        os.environ["TWITTER_POSTER_AGENT_MODEL"] = str(getattr(args, "agent_model"))
    if getattr(args, "agent_max_steps", None) is not None:
        os.environ["TWITTER_POSTER_AGENT_MAX_STEPS"] = str(getattr(args, "agent_max_steps"))
    if getattr(args, "agent_timeout_s", None) is not None:
        os.environ["TWITTER_POSTER_AGENT_TIMEOUT_S"] = str(getattr(args, "agent_timeout_s"))
    if getattr(args, "agent_fullpage", False):
        os.environ["TWITTER_POSTER_AGENT_FULLPAGE"] = "1"
    
    if args.command == 'config':
        poster.config(
            rapidapi_key=getattr(args, "rapidapi_key", None),
            rapidapi_host=getattr(args, "rapidapi_host", None),
            x_api_base_url=getattr(args, "x_api_base_url", None),
            x_user_bearer_token=getattr(args, "x_user_bearer_token", None),
            x_consumer_key=getattr(args, "x_consumer_key", None),
            x_consumer_secret=getattr(args, "x_consumer_secret", None),
            x_access_token=getattr(args, "x_access_token", None),
            x_access_token_secret=getattr(args, "x_access_token_secret", None),
            expected_handle=getattr(args, "expected_handle", None),
            cdp_endpoint=getattr(args, "cdp_endpoint", None),
        )
    
    elif args.command == 'show-config':
        poster.show_config()
    
    elif args.command == 'post':
        result = asyncio.run(
            poster.post(
                TwitterPoster._normalize_cli_text(args.text),
                args.method,
                args.reply_to,
                expected_handle=getattr(args, "expected_handle", None),
                cdp_endpoint=getattr(args, "cdp_endpoint", None),
                auth_state=getattr(args, "auth_state", None),
                dry_run=getattr(args, "dry_run", False),
                skip_vision_check=getattr(args, "skip_vision_check", False),
            )
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    
    elif args.command == 'thread':
        # 读取所有推文
        tweets = []
        for filepath in args.files:
            with open(filepath) as f:
                content = f.read().strip()
                tweets.append(content)
        
        results = asyncio.run(poster.post_thread(tweets, args.delay))
        successful = len([r for r in results if 'error' not in r])
        print(f"\n✅ Posted {successful}/{len(tweets)} tweets")
    
    elif args.command == 'file':
        with open(args.filepath) as f:
            text = f.read().strip()
        
        result = asyncio.run(
            poster.post(
                text,
                args.method,
                expected_handle=getattr(args, "expected_handle", None),
                cdp_endpoint=getattr(args, "cdp_endpoint", None),
                auth_state=getattr(args, "auth_state", None),
                dry_run=getattr(args, "dry_run", False),
            )
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    
    elif args.command == 'log':
        if LOG_FILE.exists():
            with open(LOG_FILE) as f:
                print(f.read())
        else:
            print("No logs yet")

    elif args.command == 'enqueue':
        q = TwitterJobQueue()
        # Persist the effective expected handle into the job row so daily caps and de-dupe
        # can be computed per-account from the queue DB.
        effective_handle = (
            getattr(args, "expected_handle", None)
            or poster.expected_handle
            or EXPECTED_HANDLE_DEFAULT
        )
        not_before = getattr(args, "not_before", None)
        # --peak-only: 如果不在高峰期，推迟到下一个高峰
        if getattr(args, "peak_only", False) and not is_peak_hour() and not not_before:
            nps = next_peak_start()
            not_before = nps.isoformat(timespec="seconds")
            print(f"⏰ 非高峰时段，推迟到 {not_before}")
        job_id = q.enqueue(
            text=TwitterPoster._normalize_cli_text(args.text),
            reply_to=getattr(args, "reply_to", None),
            method=getattr(args, "method", "cdp"),
            expected_handle=effective_handle,
            cdp_endpoint=getattr(args, "cdp_endpoint", None),
            auth_state=getattr(args, "auth_state", None),
            not_before=not_before,
            dry_run=getattr(args, "dry_run", False),
            max_attempts=getattr(args, "max_attempts", 3),
        )
        print(json.dumps({"success": True, "job_id": job_id}, indent=2, ensure_ascii=False))

    elif args.command == 'worker':
        q = TwitterJobQueue()
        lock_status, worker_lock, lock_path = _acquire_worker_lock(q.db_path)
        if lock_status == "busy":
            poster._log(f"⛔ worker already running for queue_db={q.db_path}; lock={lock_path}")
            return
        if lock_status == "error":
            poster._log(f"⚠️ worker lock unavailable (permission/fs): {lock_path}; continue unlocked")
        poster._log(f"🐍 worker python={sys.executable}")
        # If the previous worker process was killed mid-job, the job can be left in
        # `in_progress` forever. Since we run a single worker per queue DB, it's
        # safe to reset these to `queued` on startup.
        try:
            with q._connect() as conn:
                n = conn.execute("SELECT COUNT(1) AS n FROM jobs WHERE status='in_progress'").fetchone()["n"]
                if n:
                    nb = (datetime.now() + timedelta(seconds=random.randint(60, 120))).isoformat(timespec="seconds")
                    conn.execute(
                        "UPDATE jobs SET status='queued', last_error=?, not_before=? WHERE status='in_progress'",
                        ("Reset: worker startup (stale in_progress)", nb),
                    )
                    poster._log(f"🔧 Worker startup reset stale in_progress -> queued: {n} (not_before={nb})")
        except Exception:
            pass
        stop_on_block = not getattr(args, "no_stop_on_block", False)
        peak_only = getattr(args, "peak_only", False)
        poster._log(
            f"🧵 worker start queue_db={q.db_path} cap={DAILY_POST_CAP} "
            f"env_cap={os.environ.get('TWITTER_POSTER_DAILY_POST_CAP','')}"
        )

        async def _worker_with_peak():
            while True:
                if peak_only and not is_peak_hour():
                    nps = next_peak_start()
                    wait_s = max(0, (nps - datetime.now()).total_seconds())
                    poster._log(f"😴 非高峰时段，sleep {wait_s/60:.0f}min 到 {nps.strftime('%H:%M')}")
                    await asyncio.sleep(wait_s)
                    continue
                await run_queue_worker(poster, q, poll_s=args.poll, run_once=args.once, stop_on_block=stop_on_block)
                if args.once:
                    return

        asyncio.run(_worker_with_peak())

    elif args.command == 'queue-stats':
        q = TwitterJobQueue()
        print(json.dumps({"success": True, "stats": q.stats()}, indent=2, ensure_ascii=False))

    elif args.command == 'recent':
        q = TwitterJobQueue()
        st = (getattr(args, "status", "posted") or "").strip()
        if st.lower() == "all":
            st = ""
        jobs = q.recent(status=st or None, limit=getattr(args, "limit", 20))
        if getattr(args, "json", False):
            print(json.dumps({"success": True, "jobs": jobs}, indent=2, ensure_ascii=False))
        else:
            for j in jobs:
                ts = j.get("posted_at") or j.get("created_at") or ""
                status = j.get("status") or ""
                handle = j.get("expected_handle") or ""
                reply_to = j.get("reply_to") or ""
                url = j.get("result_url") or ""
                jid = (j.get("id") or "")[:8]
                att = j.get("attempts")
                mx = j.get("max_attempts")
                err = (j.get("last_error") or "").replace("\n", " ").strip()
                if len(err) > 140:
                    err = err[:140] + "…"
                rt = f" reply_to={reply_to}" if reply_to else ""
                u = f" {url}" if url else ""
                e = f" err={err}" if err else ""
                print(f"{ts} {status} {handle}{rt}{u} id={jid} attempts={att}/{mx}{e}")

    elif args.command == 'cleanup-artifacts':
        days = int(getattr(args, "days", 7) or 7)
        cutoff = datetime.now().timestamp() - max(0, days) * 86400
        root = Path(CONFIG_DIR)
        pats = ["debug_*.png", "debug_*.html", "step_*.png", "step_*.html"]
        files = []
        for pat in pats:
            try:
                files.extend(list(root.glob(pat)))
            except Exception:
                continue
        # Also include agent traces (JSON + screenshots) under ~/.twitter-poster/traces/YYYYMMDD/
        try:
            trace_root = root / "traces"
            if trace_root.exists():
                for p in trace_root.rglob("*"):
                    try:
                        if not p.is_file():
                            continue
                        if p.suffix.lower() not in {".json", ".png", ".jpg", ".jpeg", ".html"}:
                            continue
                        files.append(p)
                    except Exception:
                        continue
        except Exception:
            pass
        old = []
        for p in files:
            try:
                if p.is_file() and p.stat().st_mtime < cutoff:
                    old.append(p)
            except Exception:
                continue
        old.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0)

        if not getattr(args, "apply", False):
            preview = [str(p) for p in old[:50]]
            resp = {
                "success": True,
                "dir": str(root),
                "would_delete": len(old),
                "preview": preview,
                "note": "Pass --apply to delete.",
            }
            print(json.dumps(resp, indent=2, ensure_ascii=False))
        else:
            deleted = 0
            for p in old:
                try:
                    p.unlink(missing_ok=True)
                    deleted += 1
                except Exception:
                    continue
            # Best-effort: prune empty trace day directories.
            try:
                trace_root = root / "traces"
                if trace_root.exists():
                    for d in sorted(trace_root.glob("*"), reverse=True):
                        try:
                            if d.is_dir() and not any(d.iterdir()):
                                d.rmdir()
                        except Exception:
                            continue
            except Exception:
                pass
            print(json.dumps({"success": True, "dir": str(root), "deleted": deleted}, indent=2, ensure_ascii=False))

    elif args.command == 'accounts':
        mgr = AccountManager()
        sub = getattr(args, "acc_cmd", None)
        if sub == "list":
            if not mgr.accounts:
                print("📋 没有配置任何账号。用 `accounts add @handle` 添加。")
            else:
                for a in mgr.accounts:
                    status = "✅" if a.get("enabled", True) else "⏸️"
                    ep = a.get("cdp_endpoint") or ""
                    port = a.get("cdp_port", "N/A")
                    fp = a.get("fp_provider") or ""
                    fp_id = a.get("fp_profile_id") or ""
                    cdp_desc = f"endpoint={ep}" if ep else f"port={port}"
                    fp_desc = f" fp={fp}:{fp_id}" if fp and fp_id else (f" fp={fp}" if fp else "")
                    print(f"  {status} {a['handle']}  {cdp_desc}{fp_desc}  "
                          f"tier={a.get('tier','free')}  cap={a.get('daily_cap', DAILY_POST_CAP)}  "
                          f"method={a.get('method','cdp')}")
        elif sub == "add":
            acc = mgr.add(
                handle=args.handle,
                cdp_port=getattr(args, "cdp_port", 9222),
                cdp_endpoint=getattr(args, "cdp_endpoint", None),
                fp_provider=getattr(args, "fp_provider", None),
                fp_profile_id=getattr(args, "fp_profile_id", None),
                fp_base_url=getattr(args, "fp_base_url", None),
                fp_headless=True if getattr(args, "fp_headless", False) else None,
                fp_cdp_evasion=True if getattr(args, "fp_cdp_evasion", False) else None,
                fp_auto_stop=True if getattr(args, "fp_auto_stop", False) else None,
                tier=getattr(args, "tier", "free"),
                daily_cap=getattr(args, "daily_cap", 40),
                method=getattr(args, "method", "cdp"),
            )
            print(f"✅ 已添加: {json.dumps(acc, ensure_ascii=False)}")
        else:
            acc_parser.print_help()

    elif args.command == 'peak-info':
        now = datetime.now()
        in_peak = is_peak_hour()
        nps = next_peak_start()
        print(f"🕐 当前时间: {now.strftime('%H:%M')}")
        print(f"📊 高峰时段: {', '.join(f'{s}:00-{e}:00' for s, e in PEAK_HOURS)}")
        if in_peak:
            print("🟢 当前处于高峰时段")
        else:
            fmt = nps.strftime("%m-%d %H:%M")
            print(f"🔴 非高峰，下一个高峰: {fmt}")

    else:
        parser.print_help()


if __name__ == '__main__':
    main()
