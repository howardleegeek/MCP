"""
UI Agent (Hybrid Automation)

Goal: make Playwright automation resilient by mixing:
1) Deterministic selectors (fast/cheap)
2) LLM-based visual+DOM agent fallback (only on failure)

This module is intentionally standalone so scripts like twitter_poster.py and
engagement_farmer.py can share the same agent.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


_OVERLAY_ID = "__codex_ui_agent_overlay__"


def _now_ts() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _safe_name(s: str, max_len: int = 80) -> str:
    s = (s or "").strip()
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", s)[:max_len]
    return s or "trace"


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
class LabeledElement:
    idx: int
    role: str
    name: str
    tag: str
    testid: str
    x: float
    y: float
    w: float
    h: float

    def center(self) -> Tuple[float, float]:
        return (self.x + self.w / 2.0, self.y + self.h / 2.0)


class UIAgentError(RuntimeError):
    pass


class OpenAIUIAgent:
    """LLM-driven visual agent that outputs bounded actions.

    Enabled only when:
      - OPENAI_API_KEY is present
      - TWITTER_POSTER_AGENT_FALLBACK=1 (or pass enabled=True)
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        model: Optional[str] = None,
        trace_dir: Optional[Path] = None,
        max_steps: int = 6,
        timeout_s: int = 45,
        full_page: bool = False,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.model = (model or os.environ.get("TWITTER_POSTER_AGENT_MODEL") or "gpt-4o-mini").strip()
        self.max_steps = int(max_steps)
        self.timeout_s = int(timeout_s)
        self.full_page = bool(full_page)
        self.log_fn = log_fn
        self.trace_dir = Path(trace_dir) if trace_dir else None

    def _log(self, msg: str) -> None:
        try:
            if self.log_fn:
                self.log_fn(msg)
        except Exception:
            pass

    @staticmethod
    def _openai_enabled() -> bool:
        return bool((os.environ.get("OPENAI_API_KEY") or "").strip())

    @classmethod
    def from_env(
        cls,
        *,
        log_fn: Optional[Callable[[str], None]] = None,
        default_trace_root: Optional[Path] = None,
    ) -> "OpenAIUIAgent":
        enabled = _env_bool("TWITTER_POSTER_AGENT_FALLBACK", False) and cls._openai_enabled()
        model = os.environ.get("TWITTER_POSTER_AGENT_MODEL") or "gpt-4o-mini"
        max_steps = _env_int("TWITTER_POSTER_AGENT_MAX_STEPS", 6)
        timeout_s = _env_int("TWITTER_POSTER_AGENT_TIMEOUT_S", 45)
        full_page = _env_bool("TWITTER_POSTER_AGENT_FULLPAGE", False)

        trace_root = Path(default_trace_root) if default_trace_root else Path.home() / ".twitter-poster" / "traces"
        trace_dir = trace_root / datetime.now().strftime("%Y%m%d")
        try:
            trace_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            trace_dir = None

        return cls(
            enabled=enabled,
            model=str(model).strip(),
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
        )

    async def _label_elements(self, page, limit: int = 60) -> List[LabeledElement]:
        """Inject an overlay to label interactive elements, return descriptors.

        The overlay is purely visual (pointer-events: none), and is removed explicitly.
        """
        js = r"""
        (params) => {
          const overlayId = (params && params.overlayId) ? params.overlayId : "__codex_ui_agent_overlay__";
          const limit = (params && params.limit) ? params.limit : 60;
          const prev = document.getElementById(overlayId);
          if (prev) prev.remove();

          const overlay = document.createElement('div');
          overlay.id = overlayId;
          overlay.style.position = 'fixed';
          overlay.style.left = '0';
          overlay.style.top = '0';
          overlay.style.width = '100%';
          overlay.style.height = '100%';
          overlay.style.zIndex = '2147483647';
          overlay.style.pointerEvents = 'none';
          overlay.style.fontFamily = 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, \"Liberation Mono\", \"Courier New\", monospace';
          document.documentElement.appendChild(overlay);

          const isVisible = (el) => {
            try {
              const r = el.getBoundingClientRect();
              if (r.width < 16 || r.height < 16) return false;
              if (r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) return false;
              const s = getComputedStyle(el);
              if (s.display === 'none' || s.visibility === 'hidden') return false;
              const op = parseFloat(s.opacity || '1');
              if (op < 0.05) return false;
              return true;
            } catch (e) {
              return false;
            }
          };

          const pickName = (el) => {
            const a = (el.getAttribute('aria-label') || '').trim();
            if (a) return a;
            const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
            if (t) return t;
            const v = (el.value || '').replace(/\s+/g, ' ').trim();
            if (v) return v;
            const p = (el.getAttribute('placeholder') || '').trim();
            if (p) return p;
            const tt = (el.getAttribute('title') || '').trim();
            if (tt) return tt;
            return '';
          };

          const roles = new Set(['button','link','menuitem','tab','textbox','combobox','checkbox','radio']);
          const sel = [
            'button',
            'a[href]',
            '[role]',
            'input',
            'textarea',
            '[contenteditable=\"true\"]',
            '[data-testid]'
          ].join(',');

          const nodes = Array.from(document.querySelectorAll(sel)).filter(isVisible);

          // De-dupe by rect + name, keep stable-ish order (top-to-bottom).
          const seen = new Set();
          const items = [];
          for (const el of nodes) {
            const r = el.getBoundingClientRect();
            const role = (el.getAttribute('role') || '').trim().toLowerCase();
            const tag = (el.tagName || '').toLowerCase();
            const name = pickName(el).slice(0, 80);
            const testid = (el.getAttribute('data-testid') || '').trim();

            const key = [
              Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height),
              role || tag, name, testid
            ].join('|');
            if (seen.has(key)) continue;
            seen.add(key);

            // Filter: role-less div/span with no name are noisy.
            if (!name && !testid && !(role && roles.has(role))) continue;

            items.push({ role, name, tag, testid, x: r.left, y: r.top, w: r.width, h: r.height });
            if (items.length >= limit) break;
          }

          items.sort((a,b) => (a.y - b.y) || (a.x - b.x));

          const colors = [
            'rgba(255, 64, 64, 0.90)',
            'rgba(64, 160, 255, 0.90)',
            'rgba(64, 220, 128, 0.90)',
            'rgba(255, 200, 64, 0.90)',
          ];

          const out = [];
          for (let i = 0; i < items.length; i++) {
            const it = items[i];
            const idx = i + 1;
            const box = document.createElement('div');
            box.style.position = 'fixed';
            box.style.left = Math.max(0, it.x) + 'px';
            box.style.top = Math.max(0, it.y) + 'px';
            box.style.width = Math.max(0, it.w) + 'px';
            box.style.height = Math.max(0, it.h) + 'px';
            box.style.border = '2px solid ' + colors[i % colors.length];
            box.style.background = 'rgba(255,255,255,0.02)';
            box.style.boxSizing = 'border-box';
            box.style.pointerEvents = 'none';

            const label = document.createElement('div');
            label.textContent = String(idx);
            label.style.position = 'absolute';
            label.style.left = '0';
            label.style.top = '0';
            label.style.padding = '2px 4px';
            label.style.fontSize = '12px';
            label.style.fontWeight = '700';
            label.style.color = '#fff';
            label.style.background = colors[i % colors.length];
            label.style.borderRadius = '0 0 6px 0';
            label.style.pointerEvents = 'none';
            box.appendChild(label);

            overlay.appendChild(box);
            out.push({ idx, ...it });
          }
          return out;
        }
        """
        raw = await page.evaluate(js, {"overlayId": _OVERLAY_ID, "limit": int(limit)})
        out: List[LabeledElement] = []
        if isinstance(raw, list):
            for it in raw:
                try:
                    out.append(
                        LabeledElement(
                            idx=int(it.get("idx")),
                            role=str(it.get("role") or ""),
                            name=str(it.get("name") or ""),
                            tag=str(it.get("tag") or ""),
                            testid=str(it.get("testid") or ""),
                            x=float(it.get("x") or 0.0),
                            y=float(it.get("y") or 0.0),
                            w=float(it.get("w") or 0.0),
                            h=float(it.get("h") or 0.0),
                        )
                    )
                except Exception:
                    continue
        return out

    async def _remove_overlay(self, page) -> None:
        try:
            await page.evaluate(
                "(overlayId) => { const el = document.getElementById(overlayId); if (el) el.remove(); }",
                _OVERLAY_ID,
            )
        except Exception:
            pass

    async def _observe(self, page, *, trace_prefix: str, limit: int = 60) -> Dict[str, Any]:
        elements = []
        shot_path = None
        b64 = None
        try:
            elements = await self._label_elements(page, limit=limit)
            png = await page.screenshot(full_page=bool(self.full_page))
            b64 = base64.b64encode(png).decode("ascii")
            if self.trace_dir:
                shot_path = str(self.trace_dir / f"{_safe_name(trace_prefix)}_{_now_ts()}.png")
                try:
                    Path(shot_path).write_bytes(png)
                except Exception:
                    shot_path = None
        finally:
            await self._remove_overlay(page)

        # Light-weight page facts
        try:
            url = page.url
        except Exception:
            url = ""
        try:
            title = await page.title()
        except Exception:
            title = ""
        return {
            "url": url,
            "title": title,
            "elements": [e.__dict__ for e in elements],
            "screenshot_b64": b64,
            "screenshot_path": shot_path,
        }

    async def _call_openai(self, *, system: str, user: str, image_b64: str = "") -> str:
        """Call OpenAI via the OpenAI-compatible Chat Completions endpoint.

        We intentionally use raw HTTP here to avoid a hard dependency on the `openai` package
        inside the repo virtualenv (twitter-poster/venv).
        """
        import httpx

        key = (os.environ.get("OPENAI_API_KEY") or "").strip()
        if not key:
            raise UIAgentError("OPENAI_API_KEY missing")

        base_url = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        url = f"{base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

        user_content: List[Dict[str, Any]] = [{"type": "text", "text": user}]
        if image_b64:
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                }
            )

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "max_tokens": 256,
        }

        timeout = httpx.Timeout(timeout=max(10.0, float(self.timeout_s)))
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
        try:
            content = (((data.get("choices") or [])[0] or {}).get("message") or {}).get("content") or ""
        except Exception:
            content = ""
        return str(content).strip()

    @staticmethod
    def _extract_json(text: str) -> Dict[str, Any]:
        t = (text or "").strip()
        if not t:
            return {}
        # Accept raw JSON or a fenced code block.
        if "```" in t:
            m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", t, re.IGNORECASE)
            if m:
                t = m.group(1)
        # Try exact JSON first.
        try:
            obj = json.loads(t)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            pass
        # Otherwise, try to locate the first {...} object.
        m2 = re.search(r"(\{[\s\S]*\})", t)
        if not m2:
            return {}
        try:
            obj = json.loads(m2.group(1))
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    async def _act(
        self,
        page,
        action: Dict[str, Any],
        *,
        elements_by_idx: Dict[int, LabeledElement],
        click_allow_regex: Optional[re.Pattern] = None,
    ) -> bool:
        a = (action.get("action") or "").strip().lower()
        if not a:
            return False

        if a == "wait":
            ms = int(action.get("ms") or 800)
            await page.wait_for_timeout(max(50, min(ms, 5000)))
            return True

        if a == "press":
            key = str(action.get("key") or "")
            if not key:
                return False
            try:
                await page.keyboard.press(key)
                return True
            except Exception:
                return False

        if a == "scroll":
            dy = float(action.get("dy") or 0.0)
            dx = float(action.get("dx") or 0.0)
            try:
                await page.mouse.wheel(dx, dy)
                return True
            except Exception:
                return False

        if a == "click":
            try:
                idx = int(action.get("target"))
            except Exception:
                return False
            el = elements_by_idx.get(idx)
            if not el:
                return False
            if click_allow_regex is not None:
                hay = " ".join([el.name, el.role, el.tag, el.testid]).strip()
                if not click_allow_regex.search(hay):
                    return False
            x, y = el.center()
            try:
                await page.mouse.click(x, y)
                return True
            except Exception:
                # Retry with a tiny jitter.
                try:
                    await page.mouse.click(x + 2, y + 2)
                    return True
                except Exception:
                    return False

        if a == "type":
            try:
                idx = int(action.get("target"))
            except Exception:
                idx = 0
            text = str(action.get("text") or "")
            if not text:
                return False
            if idx:
                el = elements_by_idx.get(idx)
                if el:
                    x, y = el.center()
                    try:
                        await page.mouse.click(x, y)
                    except Exception:
                        pass
            try:
                await page.keyboard.type(text)
                return True
            except Exception:
                return False

        if a == "done":
            return True

        return False

    async def run(
        self,
        page,
        *,
        goal: str,
        success_check: Callable[[], Any],
        trace_tag: str,
        max_steps: Optional[int] = None,
        click_allow_regex: Optional[re.Pattern] = None,
    ) -> bool:
        """Run an autonomous loop until success_check() is true or we hit step limit.

        success_check can be sync bool or async bool.
        """
        if not self.enabled:
            return False

        max_steps = int(max_steps or self.max_steps)
        trace_id = f"{_safe_name(trace_tag)}_{_now_ts()}_{uuid.uuid4().hex[:8]}"
        trace_path = None
        if self.trace_dir:
            trace_path = str(self.trace_dir / f"{trace_id}.json")

        async def _check() -> bool:
            try:
                v = success_check()
                if asyncio.iscoroutine(v):
                    v = await v
                return bool(v)
            except Exception:
                return False

        system = (
            "You are a careful, autonomous web UI agent operating inside a Playwright-controlled browser.\n"
            "You MUST output exactly one JSON object per step.\n"
            "Only use the allowed actions and never include extra commentary.\n"
            "If the goal is already satisfied, output {\"action\":\"done\"}.\n"
        )
        schema = (
            "Allowed JSON actions:\n"
            "- {\"action\":\"click\",\"target\":N}\n"
            "- {\"action\":\"type\",\"target\":N,\"text\":\"...\"}\n"
            "- {\"action\":\"press\",\"key\":\"Escape\"|\"Enter\"|\"Tab\"|\"n\"|\"j\"|\"k\"|\"ArrowDown\"|\"ArrowUp\"}\n"
            "- {\"action\":\"scroll\",\"dx\":0,\"dy\":500}\n"
            "- {\"action\":\"wait\",\"ms\":800}\n"
            "- {\"action\":\"done\"}\n"
        )

        started = time.time()
        steps: List[Dict[str, Any]] = []

        for i in range(max_steps):
            if time.time() - started > self.timeout_s:
                break
            if await _check():
                break

            obs = await self._observe(page, trace_prefix=f"{trace_id}_step{i+1:02d}")
            img = obs.get("screenshot_b64") or ""
            els = obs.get("elements") or []
            elements_by_idx: Dict[int, LabeledElement] = {}
            for e in els:
                try:
                    le = LabeledElement(**e)
                except Exception:
                    try:
                        le = LabeledElement(
                            idx=int(e.get("idx")),
                            role=str(e.get("role") or ""),
                            name=str(e.get("name") or ""),
                            tag=str(e.get("tag") or ""),
                            testid=str(e.get("testid") or ""),
                            x=float(e.get("x") or 0.0),
                            y=float(e.get("y") or 0.0),
                            w=float(e.get("w") or 0.0),
                            h=float(e.get("h") or 0.0),
                        )
                    except Exception:
                        continue
                elements_by_idx[le.idx] = le

            # Keep element list short in the prompt; screenshot has labels anyway.
            prompt_elements = [
                {
                    "idx": e.get("idx"),
                    "role": e.get("role", ""),
                    "name": e.get("name", "")[:80],
                    "tag": e.get("tag", ""),
                    "testid": e.get("testid", ""),
                }
                for e in els[:60]
            ]

            user = (
                f"Goal: {goal}\n\n"
                f"Current URL: {obs.get('url','')}\n"
                f"Page title: {obs.get('title','')}\n\n"
                f"{schema}\n"
                f"Visible labeled elements (idx, role, name, tag, testid):\n"
                f"{json.dumps(prompt_elements, ensure_ascii=False)}\n\n"
                "Return ONLY the JSON action object."
            )

            raw = ""
            action_obj: Dict[str, Any] = {}
            for attempt in range(3):
                try:
                    raw = await self._call_openai(system=system, user=user, image_b64=img)
                    action_obj = self._extract_json(raw)
                    if action_obj.get("action"):
                        break
                except Exception as e:
                    raw = f"{e}"
                    action_obj = {}
                    await page.wait_for_timeout(250)

            ok = False
            try:
                ok = await self._act(
                    page,
                    action_obj,
                    elements_by_idx=elements_by_idx,
                    click_allow_regex=click_allow_regex,
                )
            except Exception:
                ok = False

            step_rec = {
                "i": i + 1,
                "goal": goal,
                "observation": {
                    "url": obs.get("url"),
                    "title": obs.get("title"),
                    "screenshot_path": obs.get("screenshot_path"),
                    "elements_n": len(els),
                },
                "model": self.model,
                "raw": raw,
                "action": action_obj,
                "acted": bool(ok),
            }
            steps.append(step_rec)

            # Small delay to allow UI to settle.
            try:
                await page.wait_for_timeout(500)
            except Exception:
                pass

        success = await _check()
        trace = {
            "trace_id": trace_id,
            "goal": goal,
            "success": bool(success),
            "steps": steps,
        }
        if trace_path:
            try:
                Path(trace_path).write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

        if not success:
            self._log(f"🤖 UIAgent failed goal={trace_tag} steps={len(steps)} trace={trace_path or ''}")
        return bool(success)


class MoonshotUIAgent(OpenAIUIAgent):
    """Moonshot(Kimi) UI agent via OpenAI-compatible Chat Completions (vision).

    Notes:
      - Moonshot currently does NOT implement the OpenAI Responses API endpoint, so we use
        /v1/chat/completions.
      - Moonshot vision preview models accept data URLs for JPEG images; PNG data URLs are flaky.
        We therefore capture screenshots as JPEG when using this agent.
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        model: Optional[str] = None,
        trace_dir: Optional[Path] = None,
        max_steps: int = 6,
        timeout_s: int = 45,
        full_page: bool = False,
        log_fn: Optional[Callable[[str], None]] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        jpeg_quality: int = 70,
    ) -> None:
        super().__init__(
            enabled=enabled,
            model=(model or "").strip() or "moonshot-v1-8k-vision-preview",
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
        )
        self.base_url = (base_url or os.environ.get("KIMI_BASE_URL") or "https://api.moonshot.ai/v1").rstrip("/")
        self.api_key = (api_key or os.environ.get("KIMI_API_KEY") or os.environ.get("MOONSHOT_API_KEY") or "").strip()
        self.jpeg_quality = int(jpeg_quality)

    @staticmethod
    def _moonshot_enabled() -> bool:
        return bool((os.environ.get("KIMI_API_KEY") or os.environ.get("MOONSHOT_API_KEY") or "").strip())

    @classmethod
    def from_env(
        cls,
        *,
        log_fn: Optional[Callable[[str], None]] = None,
        default_trace_root: Optional[Path] = None,
    ) -> "MoonshotUIAgent":
        enabled = _env_bool("TWITTER_POSTER_AGENT_FALLBACK", False) and cls._moonshot_enabled()
        # Prefer provider-specific env var; fall back to shared agent model.
        model = (
            os.environ.get("KIMI_MODEL")
            or os.environ.get("TWITTER_POSTER_AGENT_MODEL")
            or "moonshot-v1-8k-vision-preview"
        )
        max_steps = _env_int("TWITTER_POSTER_AGENT_MAX_STEPS", 6)
        timeout_s = _env_int("TWITTER_POSTER_AGENT_TIMEOUT_S", 45)
        full_page = _env_bool("TWITTER_POSTER_AGENT_FULLPAGE", False)
        jpeg_quality = _env_int("TWITTER_POSTER_AGENT_JPEG_QUALITY", 70)

        trace_root = Path(default_trace_root) if default_trace_root else Path.home() / ".twitter-poster" / "traces"
        trace_dir = trace_root / datetime.now().strftime("%Y%m%d")
        try:
            trace_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            trace_dir = None

        return cls(
            enabled=enabled,
            model=str(model).strip(),
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
            base_url=os.environ.get("KIMI_BASE_URL") or "https://api.moonshot.ai/v1",
            api_key=os.environ.get("KIMI_API_KEY") or os.environ.get("MOONSHOT_API_KEY"),
            jpeg_quality=jpeg_quality,
        )

    async def _observe(self, page, *, trace_prefix: str, limit: int = 60) -> Dict[str, Any]:
        """Override observation to capture JPEG screenshots (Moonshot vision prefers JPEG)."""
        elements = []
        shot_path = None
        b64 = None
        try:
            elements = await self._label_elements(page, limit=limit)
            img = await page.screenshot(
                full_page=bool(self.full_page),
                type="jpeg",
                quality=max(30, min(int(self.jpeg_quality), 95)),
            )
            b64 = base64.b64encode(img).decode("ascii")
            if self.trace_dir:
                shot_path = str(self.trace_dir / f"{_safe_name(trace_prefix)}_{_now_ts()}.jpg")
                try:
                    Path(shot_path).write_bytes(img)
                except Exception:
                    shot_path = None
        finally:
            await self._remove_overlay(page)

        try:
            url = page.url
        except Exception:
            url = ""
        try:
            title = await page.title()
        except Exception:
            title = ""
        return {
            "url": url,
            "title": title,
            "elements": [e.__dict__ for e in elements],
            "screenshot_b64": b64,
            "screenshot_path": shot_path,
        }

    async def _call_openai(self, *, system: str, user: str, image_b64: str = "") -> str:
        """Call Moonshot OpenAI-compatible chat completions."""
        import httpx

        key = (self.api_key or "").strip()
        if not key:
            raise UIAgentError("KIMI_API_KEY missing")

        url = f"{self.base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

        user_content: List[Dict[str, Any]] = [{"type": "text", "text": user}]
        if image_b64:
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                }
            )

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "max_tokens": 256,
        }

        timeout = httpx.Timeout(timeout=max(10.0, float(self.timeout_s)))
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
        try:
            content = (((data.get("choices") or [])[0] or {}).get("message") or {}).get("content") or ""
        except Exception:
            content = ""
        return str(content).strip()


class OllamaUIAgent(OpenAIUIAgent):
    """Local Ollama UI agent (no cloud API key; runs a local multimodal model).

    Requirements:
      - `ollama` installed and server running (default http://127.0.0.1:11434)
      - A vision-capable model pulled (e.g. llava)
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        model: Optional[str] = None,
        trace_dir: Optional[Path] = None,
        max_steps: int = 6,
        timeout_s: int = 60,
        full_page: bool = False,
        log_fn: Optional[Callable[[str], None]] = None,
        base_url: Optional[str] = None,
        jpeg_quality: int = 70,
    ) -> None:
        super().__init__(
            enabled=enabled,
            model=(model or "").strip() or "llava",
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
        )
        # Respect standard Ollama env var when set (e.g. http://127.0.0.1:11434)
        env_host = (os.environ.get("OLLAMA_HOST") or "").strip()
        self.base_url = (base_url or env_host or "http://127.0.0.1:11434").rstrip("/")
        self.jpeg_quality = int(jpeg_quality)

    @staticmethod
    def _ollama_available() -> bool:
        if (os.environ.get("OLLAMA_HOST") or os.environ.get("OLLAMA_BASE_URL") or "").strip():
            return True
        try:
            import shutil

            return bool(shutil.which("ollama"))
        except Exception:
            return False

    @classmethod
    def from_env(
        cls,
        *,
        log_fn: Optional[Callable[[str], None]] = None,
        default_trace_root: Optional[Path] = None,
    ) -> "OllamaUIAgent":
        enabled = _env_bool("TWITTER_POSTER_AGENT_FALLBACK", False) and cls._ollama_available()
        model = os.environ.get("OLLAMA_MODEL") or os.environ.get("TWITTER_POSTER_AGENT_MODEL") or "llava"
        max_steps = _env_int("TWITTER_POSTER_AGENT_MAX_STEPS", 6)
        timeout_s = _env_int("TWITTER_POSTER_AGENT_TIMEOUT_S", 60)
        full_page = _env_bool("TWITTER_POSTER_AGENT_FULLPAGE", False)
        jpeg_quality = _env_int("TWITTER_POSTER_AGENT_JPEG_QUALITY", 70)

        trace_root = Path(default_trace_root) if default_trace_root else Path.home() / ".twitter-poster" / "traces"
        trace_dir = trace_root / datetime.now().strftime("%Y%m%d")
        try:
            trace_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            trace_dir = None

        return cls(
            enabled=enabled,
            model=str(model).strip(),
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
            base_url=os.environ.get("OLLAMA_BASE_URL") or os.environ.get("OLLAMA_HOST"),
            jpeg_quality=jpeg_quality,
        )

    async def _observe(self, page, *, trace_prefix: str, limit: int = 60) -> Dict[str, Any]:
        """Capture JPEG screenshots to keep local inference smaller/faster."""
        elements = []
        shot_path = None
        b64 = None
        try:
            elements = await self._label_elements(page, limit=limit)
            img = await page.screenshot(
                full_page=bool(self.full_page),
                type="jpeg",
                quality=max(30, min(int(self.jpeg_quality), 95)),
            )
            b64 = base64.b64encode(img).decode("ascii")
            if self.trace_dir:
                shot_path = str(self.trace_dir / f"{_safe_name(trace_prefix)}_{_now_ts()}.jpg")
                try:
                    Path(shot_path).write_bytes(img)
                except Exception:
                    shot_path = None
        finally:
            await self._remove_overlay(page)

        try:
            url = page.url
        except Exception:
            url = ""
        try:
            title = await page.title()
        except Exception:
            title = ""
        return {
            "url": url,
            "title": title,
            "elements": [e.__dict__ for e in elements],
            "screenshot_b64": b64,
            "screenshot_path": shot_path,
        }

    async def _call_openai(self, *, system: str, user: str, image_b64: str = "") -> str:
        """Call local Ollama /api/chat. `image_b64` is raw JPEG base64 (no data URL)."""
        import httpx

        url = f"{self.base_url}/api/chat"
        payload: Dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": user,
                    **({"images": [image_b64]} if image_b64 else {}),
                },
            ],
        }

        timeout = httpx.Timeout(timeout=max(10.0, float(self.timeout_s)))
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json() if resp.content else {}

        try:
            msg = data.get("message") or {}
            content = msg.get("content") or ""
        except Exception:
            content = ""
        if not content:
            try:
                content = data.get("response") or ""
            except Exception:
                content = ""
        return str(content).strip()


class GLMVisionUIAgent(OpenAIUIAgent):
    """GLM-4.6V vision agent via z.ai OpenAI-compatible PaaS endpoint.

    Uses GLM-4.6V-Flash (9B) by default for fast browser automation.
    Covered by z.ai Max Plan subscription — zero extra API cost.

    Notes:
      - z.ai PaaS endpoint is OpenAI-compatible: /api/paas/v4/chat/completions
      - Separate from the Anthropic-compatible endpoint used for GLM-5 text.
      - GLM-4.6V-Flash returns reasoning_content + content; we extract both.
      - JPEG screenshots preferred (smaller payload, faster).
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        model: Optional[str] = None,
        trace_dir: Optional[Path] = None,
        max_steps: int = 6,
        timeout_s: int = 45,
        full_page: bool = False,
        log_fn: Optional[Callable[[str], None]] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        jpeg_quality: int = 70,
    ) -> None:
        super().__init__(
            enabled=enabled,
            model=(model or "").strip() or "glm-4.6v-flash",
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
        )
        self.base_url = (
            base_url
            or os.environ.get("ZAI_VISION_BASE_URL")
            or os.environ.get("ZAI_BASE_URL_PAAS")
            or "https://api.z.ai/api/paas/v4"
        ).rstrip("/")
        self.api_key = (
            api_key
            or os.environ.get("ZAI_API_KEY")
            or os.environ.get("ANTHROPIC_AUTH_TOKEN")
            or ""
        ).strip()
        self.jpeg_quality = int(jpeg_quality)

    @staticmethod
    def _glm_enabled() -> bool:
        return bool(
            (os.environ.get("ZAI_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or "").strip()
        )

    @classmethod
    def from_env(
        cls,
        *,
        log_fn: Optional[Callable[[str], None]] = None,
        default_trace_root: Optional[Path] = None,
    ) -> "GLMVisionUIAgent":
        enabled = _env_bool("TWITTER_POSTER_AGENT_FALLBACK", False) and cls._glm_enabled()
        model = (
            os.environ.get("GLM_VISION_MODEL")
            or os.environ.get("TWITTER_POSTER_AGENT_MODEL")
            or "glm-4.6v-flash"
        )
        max_steps = _env_int("TWITTER_POSTER_AGENT_MAX_STEPS", 6)
        timeout_s = _env_int("TWITTER_POSTER_AGENT_TIMEOUT_S", 45)
        full_page = _env_bool("TWITTER_POSTER_AGENT_FULLPAGE", False)
        jpeg_quality = _env_int("TWITTER_POSTER_AGENT_JPEG_QUALITY", 70)

        trace_root = Path(default_trace_root) if default_trace_root else Path.home() / ".twitter-poster" / "traces"
        trace_dir = trace_root / datetime.now().strftime("%Y%m%d")
        try:
            trace_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            trace_dir = None

        return cls(
            enabled=enabled,
            model=str(model).strip(),
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
            base_url=os.environ.get("ZAI_VISION_BASE_URL") or os.environ.get("ZAI_BASE_URL_PAAS"),
            api_key=os.environ.get("ZAI_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"),
            jpeg_quality=jpeg_quality,
        )

    async def _observe(self, page, *, trace_prefix: str, limit: int = 60) -> Dict[str, Any]:
        """JPEG screenshots for smaller payloads (GLM-4.6V accepts JPEG fine)."""
        elements = []
        shot_path = None
        b64 = None
        try:
            elements = await self._label_elements(page, limit=limit)
            img = await page.screenshot(
                full_page=bool(self.full_page),
                type="jpeg",
                quality=max(30, min(int(self.jpeg_quality), 95)),
            )
            b64 = base64.b64encode(img).decode("ascii")
            if self.trace_dir:
                shot_path = str(self.trace_dir / f"{_safe_name(trace_prefix)}_{_now_ts()}.jpg")
                try:
                    Path(shot_path).write_bytes(img)
                except Exception:
                    shot_path = None
        finally:
            await self._remove_overlay(page)

        try:
            url = page.url
        except Exception:
            url = ""
        try:
            title = await page.title()
        except Exception:
            title = ""
        return {
            "url": url,
            "title": title,
            "elements": [e.__dict__ for e in elements],
            "screenshot_b64": b64,
            "screenshot_path": shot_path,
        }

    async def _call_openai(self, *, system: str, user: str, image_b64: str = "") -> str:
        """Call z.ai GLM-4.6V via OpenAI-compatible chat completions."""
        import httpx

        key = (self.api_key or "").strip()
        if not key:
            raise UIAgentError("ZAI_API_KEY missing")

        url = f"{self.base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

        user_content: List[Dict[str, Any]] = [{"type": "text", "text": user}]
        if image_b64:
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                }
            )

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "max_tokens": 512,
        }

        timeout = httpx.Timeout(timeout=max(10.0, float(self.timeout_s)))
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json() if resp.content else {}

        # GLM-4.6V-Flash returns reasoning_content (chain-of-thought) + content (final answer).
        # We need the content field; fall back to reasoning_content if content is empty.
        try:
            msg = ((data.get("choices") or [])[0] or {}).get("message") or {}
            content = (msg.get("content") or "").strip()
            if not content:
                content = (msg.get("reasoning_content") or "").strip()
        except Exception:
            content = ""
        return str(content).strip()


class CodexCLIUIAgent(OpenAIUIAgent):
    """Use the local `codex` CLI (ChatGPT login) as the planner model.

    This avoids OpenAI API keys/billing, but is slower and heavier than calling an API directly.
    It should be used as a last-resort fallback.
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        model: Optional[str] = None,
        trace_dir: Optional[Path] = None,
        max_steps: int = 6,
        timeout_s: int = 60,
        full_page: bool = False,
        log_fn: Optional[Callable[[str], None]] = None,
        codex_bin: Optional[str] = None,
    ) -> None:
        super().__init__(
            enabled=enabled,
            model=(model or "").strip() or "gpt-5.3-codex",
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
        )
        self.codex_bin = (codex_bin or "codex").strip()

    @staticmethod
    def _codex_available() -> bool:
        try:
            import shutil

            return bool(shutil.which("codex"))
        except Exception:
            return False

    @classmethod
    def from_env(
        cls,
        *,
        log_fn: Optional[Callable[[str], None]] = None,
        default_trace_root: Optional[Path] = None,
    ) -> "CodexCLIUIAgent":
        enabled = _env_bool("TWITTER_POSTER_AGENT_FALLBACK", False) and cls._codex_available()
        model = os.environ.get("TWITTER_POSTER_AGENT_MODEL") or "gpt-5.3-codex"
        max_steps = _env_int("TWITTER_POSTER_AGENT_MAX_STEPS", 6)
        timeout_s = _env_int("TWITTER_POSTER_AGENT_TIMEOUT_S", 60)
        full_page = _env_bool("TWITTER_POSTER_AGENT_FULLPAGE", False)

        trace_root = Path(default_trace_root) if default_trace_root else Path.home() / ".twitter-poster" / "traces"
        trace_dir = trace_root / datetime.now().strftime("%Y%m%d")
        try:
            trace_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            trace_dir = None

        return cls(
            enabled=enabled,
            model=str(model).strip(),
            trace_dir=trace_dir,
            max_steps=max_steps,
            timeout_s=timeout_s,
            full_page=full_page,
            log_fn=log_fn,
        )

    async def _call_openai(self, *, system: str, user: str, image_b64: str = "") -> str:
        """Invoke `codex exec` and return its last message."""
        import subprocess
        import tempfile

        # Build a single prompt. Codex doesn't have a strict system/user separation here.
        prompt = (system or "").strip() + "\n\n" + (user or "").strip()
        prompt = prompt.strip()

        img_path = None
        out_path = None
        try:
            # Write the (labeled) screenshot to a temporary file and attach via -i.
            if image_b64:
                try:
                    img_bytes = base64.b64decode(image_b64)
                except Exception:
                    img_bytes = b""
                if img_bytes:
                    # Prefer trace_dir so cleanup-artifacts can remove traces in bulk.
                    if self.trace_dir:
                        img_path = str(self.trace_dir / f"codex_obs_{_now_ts()}_{uuid.uuid4().hex[:6]}.png")
                        try:
                            Path(img_path).write_bytes(img_bytes)
                        except Exception:
                            img_path = None
                    if not img_path:
                        tf = tempfile.NamedTemporaryFile(prefix="codex_ui_agent_", suffix=".png", delete=False)
                        tf.write(img_bytes)
                        tf.flush()
                        tf.close()
                        img_path = tf.name

            out_file = tempfile.NamedTemporaryFile(prefix="codex_ui_agent_out_", suffix=".txt", delete=False)
            out_file.close()
            out_path = out_file.name

            cmd = [
                self.codex_bin,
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
                self.model,
            ]
            if img_path:
                cmd += ["-i", img_path]
            # Read prompt from stdin to avoid quoting issues.
            cmd += ["-"]

            proc = subprocess.run(
                cmd,
                input=prompt.encode("utf-8"),
                capture_output=True,
                timeout=max(10, int(self.timeout_s)),
                cwd=str(Path.cwd()),
                env=os.environ.copy(),
            )

            # Prefer the last-message file when present.
            try:
                txt = Path(out_path).read_text(encoding="utf-8", errors="ignore").strip()
            except Exception:
                txt = ""

            if txt:
                return txt

            # Fallback: stderr/stdout.
            parts = []
            try:
                if proc.stdout:
                    parts.append(proc.stdout.decode("utf-8", errors="ignore"))
            except Exception:
                pass
            try:
                if proc.stderr:
                    parts.append(proc.stderr.decode("utf-8", errors="ignore"))
            except Exception:
                pass
            return "\n".join([p for p in parts if p]).strip()
        finally:
            # Only remove temp files we created in /tmp; keep trace_dir artifacts for debugging.
            try:
                if img_path and ("/tmp/" in img_path or "/var/" in img_path) and Path(img_path).exists():
                    Path(img_path).unlink(missing_ok=True)
            except Exception:
                pass
            try:
                if out_path and Path(out_path).exists():
                    Path(out_path).unlink(missing_ok=True)
            except Exception:
                pass


def create_ui_agent_from_env(
    *,
    log_fn: Optional[Callable[[str], None]] = None,
    default_trace_root: Optional[Path] = None,
) -> OpenAIUIAgent:
    """Create a UI agent from env vars.

    Provider selection:
      - TWITTER_POSTER_AGENT_PROVIDER=openai|moonshot|codex-cli|ollama (optional)
      - Auto: prefer OPENAI_API_KEY if present, else KIMI_API_KEY, else codex-cli (if installed),
        else ollama (if installed).
    """
    provider = (os.environ.get("TWITTER_POSTER_AGENT_PROVIDER") or "").strip().lower()
    have_glm = GLMVisionUIAgent._glm_enabled()
    have_openai = bool((os.environ.get("OPENAI_API_KEY") or "").strip())
    have_kimi = bool((os.environ.get("KIMI_API_KEY") or os.environ.get("MOONSHOT_API_KEY") or "").strip())
    have_codex = CodexCLIUIAgent._codex_available()
    have_ollama = OllamaUIAgent._ollama_available()

    if provider in {"glm", "zhipu", "zai", "glm-vision"}:
        return GLMVisionUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)
    if provider in {"moonshot", "kimi", "k2"}:
        return MoonshotUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)
    if provider in {"codex", "codex-cli", "codex_cli"}:
        return CodexCLIUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)
    if provider in {"ollama"}:
        return OllamaUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)
    if provider in {"openai", "oai", "gpt"}:
        return OpenAIUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)

    # Auto-detection: GLM first (cheapest — covered by z.ai Max Plan)
    if have_glm:
        return GLMVisionUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)
    if have_openai:
        return OpenAIUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)
    if have_kimi:
        return MoonshotUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)
    if have_codex:
        return CodexCLIUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)
    if have_ollama:
        return OllamaUIAgent.from_env(log_fn=log_fn, default_trace_root=default_trace_root)

    # No credentials: return a disabled agent (cached by callers to avoid repeated imports).
    return OpenAIUIAgent(
        enabled=False,
        model=os.environ.get("TWITTER_POSTER_AGENT_MODEL") or "gpt-4o-mini",
        trace_dir=None,
        max_steps=_env_int("TWITTER_POSTER_AGENT_MAX_STEPS", 6),
        timeout_s=_env_int("TWITTER_POSTER_AGENT_TIMEOUT_S", 45),
        full_page=_env_bool("TWITTER_POSTER_AGENT_FULLPAGE", False),
        log_fn=log_fn,
    )
