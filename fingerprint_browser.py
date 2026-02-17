"""
Fingerprint browser integration (optional).

We support starting/stopping a profile via a local fingerprint browser API and
returning a CDP endpoint usable by Playwright's `connect_over_cdp`.

Design goals:
  - Safe-by-default: only allow loopback endpoints unless explicitly overridden.
  - Minimal dependencies: uses `requests` (already used in this repo).
  - Pluggable: provider is selected per-account via accounts.json.

Supported providers:
  - morelogin: http://127.0.0.1:40000 (MoreLogin Local API)
  - adspower:  http://local.adspower.net:50325 (AdsPower Local API; may require a paid plan)
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

import httpx

from cdp_utils import assert_base_url_safe, assert_cdp_endpoint_safe, normalize_cdp_endpoint


class FingerprintBrowserError(RuntimeError):
    pass


def _env_bool(name: str, default: bool = False) -> bool:
    v = (os.environ.get(name, "") or "").strip().lower()
    if not v:
        return default
    return v in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int((os.environ.get(name, "") or "").strip() or default)
    except Exception:
        return default


@dataclass(frozen=True)
class FingerprintStartResult:
    provider: str
    profile_id: str
    cdp_endpoint: str
    raw: Dict[str, Any]


class MoreLoginProvider:
    """MoreLogin Local API wrapper.

    Docs: https://support.morelogin.com/l/en/article/n72cpiq3yb-local-api
    """

    name = "morelogin"

    def __init__(
        self,
        *,
        base_url: Optional[str] = None,
        timeout_s: int = 20,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("MORELOGIN_BASE_URL") or "http://127.0.0.1:40000").rstrip("/")
        self.timeout_s = int(timeout_s)
        self.log_fn = log_fn

        # MoreLogin explicitly says Local API is localhost-only; we still enforce.
        assert_base_url_safe(self.base_url)

    def _log(self, msg: str) -> None:
        try:
            if self.log_fn:
                self.log_fn(msg)
        except Exception:
            pass

    def start(
        self,
        env_id: str,
        *,
        is_headless: Optional[bool] = None,
        cdp_evasion: Optional[bool] = None,
        extra_args: Optional[list] = None,
        encrypt_key: Optional[str] = None,
    ) -> FingerprintStartResult:
        url = f"{self.base_url}/api/env/start"
        base_payload: Dict[str, Any] = {"envId": str(env_id)}
        payload: Dict[str, Any] = dict(base_payload)
        if is_headless is not None:
            payload["isHeadless"] = bool(is_headless)
        if cdp_evasion is not None:
            payload["cdpEvasion"] = bool(cdp_evasion)
        if extra_args:
            payload["args"] = list(extra_args)
        if encrypt_key:
            payload["encryptKey"] = str(encrypt_key)

        # MoreLogin versions vary. If start fails:
        # 1) retry dropping newer knobs (cdpEvasion/args/encryptKey) while keeping headless
        # 2) do NOT fall back to headed unless explicitly allowed
        def _do(p: Dict[str, Any]) -> Dict[str, Any]:
            with httpx.Client(timeout=self.timeout_s) as client:
                resp = client.post(url, json=p)
                resp.raise_for_status()
                return resp.json() if resp.content else {}

        data: Dict[str, Any] = {}
        try:
            data = _do(payload)
        except Exception as e:
            # Retry without optional knobs, but keep headless if requested.
            retry_payload = dict(base_payload)
            if "isHeadless" in payload:
                retry_payload["isHeadless"] = payload["isHeadless"]

            allow_headed = _env_bool("TWITTER_POSTER_FP_ALLOW_HEADED", False)
            if not allow_headed and bool(payload.get("isHeadless", False)):
                # Don't silently pop a headed window and steal focus.
                raise FingerprintBrowserError(
                    f"MoreLogin start failed in headless mode ({e}). "
                    "Upgrade MoreLogin (>=2.36.0) or set TWITTER_POSTER_FP_ALLOW_HEADED=1 to allow headed fallback."
                )

            self._log(f"⚠️ MoreLogin start failed, retrying with fewer fields: {e}")
            try:
                data = _do(retry_payload)
            except Exception:
                if allow_headed:
                    self._log("⚠️ MoreLogin start failed again, retrying minimal payload (headed)...")
                    data = _do(dict(base_payload))
                else:
                    raise

        code = data.get("code")
        if code not in (0, "0", None):
            raise FingerprintBrowserError(f"MoreLogin start failed: {data.get('message') or data}")

        d = data.get("data") or {}
        debug_port = d.get("debugPort") or d.get("debug_port") or d.get("port")
        if not debug_port:
            raise FingerprintBrowserError(f"MoreLogin start: missing debugPort in response: {data}")

        endpoint = normalize_cdp_endpoint(f"http://127.0.0.1:{debug_port}")
        assert_cdp_endpoint_safe(endpoint or "")
        return FingerprintStartResult(provider=self.name, profile_id=str(env_id), cdp_endpoint=str(endpoint), raw=data)

    def close(self, env_id: str) -> Dict[str, Any]:
        url = f"{self.base_url}/api/env/close"
        payload = {"envId": str(env_id)}
        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            return resp.json() if resp.content else {}


class AdsPowerProvider:
    """AdsPower Local API wrapper.

    Docs (examples):
      - Start: /api/v1/browser/start?user_id=xxxx
      - Stop:  /api/v1/browser/stop?user_id=xxxx

    Note: AdsPower API access may require a paid subscription depending on edition.
    """

    name = "adspower"

    def __init__(
        self,
        *,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_s: int = 25,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.base_url = (
            base_url
            or os.environ.get("ADSPOWER_BASE_URL")
            or os.environ.get("ADSPPOWER_BASE_URL")
            or "http://local.adspower.net:50325"
        ).rstrip("/")
        self.api_key = (api_key or os.environ.get("ADSPOWER_API_KEY") or os.environ.get("ADSPPOWER_API_KEY") or "").strip()
        self.timeout_s = int(timeout_s)
        self.log_fn = log_fn

        # local.adspower.* resolves to loopback; validate to avoid remote endpoints.
        assert_base_url_safe(self.base_url)

    def _log(self, msg: str) -> None:
        try:
            if self.log_fn:
                self.log_fn(msg)
        except Exception:
            pass

    def _headers(self) -> Dict[str, str]:
        if not self.api_key:
            return {}
        # AdsPower uses Bearer token for API key auth.
        return {"Authorization": f"Bearer {self.api_key}"}

    def start(self, user_id: str) -> FingerprintStartResult:
        url = f"{self.base_url}/api/v1/browser/start"
        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.get(url, params={"user_id": str(user_id)}, headers=self._headers())
            resp.raise_for_status()
            data = resp.json() if resp.content else {}

        code = data.get("code")
        if code not in (0, "0", None):
            raise FingerprintBrowserError(f"AdsPower start failed: {data.get('msg') or data.get('message') or data}")

        d = data.get("data") or {}
        ws = (d.get("ws") or {}) if isinstance(d.get("ws"), dict) else {}
        endpoint = ws.get("puppeteer") or ws.get("playwright") or ""
        if not endpoint:
            selenium = ws.get("selenium") or ""
            if selenium and isinstance(selenium, str) and ":" in selenium and not selenium.startswith(("http://", "https://", "ws://", "wss://")):
                endpoint = "http://" + selenium

        if not endpoint:
            debug_port = d.get("debug_port") or d.get("debugPort") or d.get("port")
            if debug_port:
                endpoint = f"http://127.0.0.1:{debug_port}"

        endpoint = normalize_cdp_endpoint(endpoint) or ""
        if not endpoint:
            raise FingerprintBrowserError(f"AdsPower start: cannot find ws/debug_port in response: {data}")

        assert_cdp_endpoint_safe(endpoint)
        return FingerprintStartResult(provider=self.name, profile_id=str(user_id), cdp_endpoint=endpoint, raw=data)

    def stop(self, user_id: str) -> Dict[str, Any]:
        url = f"{self.base_url}/api/v1/browser/stop"
        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.get(url, params={"user_id": str(user_id)}, headers=self._headers())
            resp.raise_for_status()
            return resp.json() if resp.content else {}


def _account_fp_config(account: Dict[str, Any]) -> Tuple[str, str]:
    provider = (account.get("fp_provider") or account.get("fingerprint_provider") or "").strip().lower()
    profile_id = str(
        (account.get("fp_profile_id") or account.get("fp_env_id") or account.get("fingerprint_profile_id") or "")
    ).strip()
    return provider, profile_id


def resolve_cdp_endpoint_from_account(
    account: Dict[str, Any],
    *,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """Resolve the CDP endpoint for an account dict (accounts.json entry).

    Priority:
      1) account.cdp_endpoint
      2) account.fp_provider + account.fp_profile_id -> start profile, return its CDP endpoint
      3) account.cdp_port -> http://127.0.0.1:<port>
    """
    if not isinstance(account, dict):
        return None

    direct = normalize_cdp_endpoint(account.get("cdp_endpoint"))
    if direct:
        assert_cdp_endpoint_safe(direct)
        return direct

    provider, profile_id = _account_fp_config(account)
    if provider and profile_id:
        # Default to headless to avoid popping windows / stealing focus.
        # Providers that don't support headless will ignore or we retry.
        fp_headless = account.get("fp_headless")
        if fp_headless is None:
            fp_headless = _env_bool("TWITTER_POSTER_FP_HEADLESS", True)
        fp_evasion = account.get("fp_cdp_evasion")
        if fp_evasion is None:
            fp_evasion = _env_bool("TWITTER_POSTER_FP_CDP_EVASION", False)

        base_url = normalize_cdp_endpoint(account.get("fp_base_url") or account.get("fingerprint_base_url"))
        try:
            if provider in {"morelogin", "more"}:
                p = MoreLoginProvider(base_url=base_url, log_fn=log_fn, timeout_s=_env_int("TWITTER_POSTER_FP_TIMEOUT_S", 20))
                r = p.start(profile_id, is_headless=bool(fp_headless), cdp_evasion=bool(fp_evasion))
                return r.cdp_endpoint
            if provider in {"adspower", "ads"}:
                p = AdsPowerProvider(base_url=base_url, log_fn=log_fn, timeout_s=_env_int("TWITTER_POSTER_FP_TIMEOUT_S", 25))
                r = p.start(profile_id)
                return r.cdp_endpoint
        except Exception as e:
            if log_fn:
                try:
                    log_fn(f"⚠️ Fingerprint provider start failed ({provider}:{profile_id}): {e}")
                except Exception:
                    pass
            return None

    port = account.get("cdp_port")
    if port:
        ep = normalize_cdp_endpoint(str(port))
        if ep:
            assert_cdp_endpoint_safe(ep)
        return ep

    return None


def maybe_stop_profile_for_account(
    account: Dict[str, Any],
    *,
    log_fn: Optional[Callable[[str], None]] = None,
) -> None:
    """Best-effort stop/close for accounts configured with fingerprint providers.

    Controlled by:
      - account.fp_auto_stop=true
      - or env TWITTER_POSTER_FP_AUTO_STOP=1
    """
    if not isinstance(account, dict):
        return
    auto_stop = account.get("fp_auto_stop")
    if auto_stop is None:
        auto_stop = _env_bool("TWITTER_POSTER_FP_AUTO_STOP", False)
    if not auto_stop:
        return

    provider, profile_id = _account_fp_config(account)
    if not provider or not profile_id:
        return

    base_url = normalize_cdp_endpoint(account.get("fp_base_url") or account.get("fingerprint_base_url"))
    try:
        if provider in {"morelogin", "more"}:
            p = MoreLoginProvider(base_url=base_url, log_fn=log_fn, timeout_s=_env_int("TWITTER_POSTER_FP_TIMEOUT_S", 20))
            p.close(profile_id)
        elif provider in {"adspower", "ads"}:
            p = AdsPowerProvider(base_url=base_url, log_fn=log_fn, timeout_s=_env_int("TWITTER_POSTER_FP_TIMEOUT_S", 25))
            p.stop(profile_id)
    except Exception as e:
        if log_fn:
            try:
                log_fn(f"⚠️ Fingerprint provider stop failed ({provider}:{profile_id}): {e}")
            except Exception:
                pass
