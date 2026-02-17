#!/usr/bin/env python3
"""
Generate high-quality replies for OpenClaw + Solana DePIN tweets using SuperGrok (grok.x.com UI)
and enqueue them into twitter_poster.py's SQLite job queue.

Why this exists:
- Discovery via RapidAPI is less flaky than CDP scraping.
- Reply generation via SuperGrok keeps replies diverse and non-templated.
- Enqueue (vs. post immediately) lets the queue worker handle pacing / peak hours.
"""

import argparse
import asyncio
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# If invoked with a non-venv python, transparently re-exec into repo venv when present.
_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
_VENV_PY = os.path.join(_REPO, "venv", "bin", "python")
try:
    if os.path.exists(_VENV_PY) and os.path.realpath(sys.executable) != os.path.realpath(_VENV_PY):
        os.execv(_VENV_PY, [_VENV_PY] + sys.argv)
except Exception:
    pass

# Ensure repo root is importable (so we can import engagement_farmer.py).
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)


TWITTER_POSTER = os.path.join(_REPO, "twitter_poster.py")
QUEUE_DB = os.path.expanduser("~/.twitter-poster/queue.sqlite3")

# Twitter snowflake epoch (ms): 2010-11-04 01:42:54.657 UTC
TWITTER_EPOCH_MS = 1288834974657


OPENCLAW_TERMS = [
    "openclaw",
    "open claw",
    "clawbot",
    "clawdbot",
    "clawd",
    "clawd bot",
    "visionclaw",
    "moltbook",
    "moltbot",
]

DEPIN_PROJECT_TERMS = [
    # Keep this list tight to avoid spammy "DePIN" keyword farming.
    "helium mobile",
    "helium",
    "hivemapper",
    "render",
    "render network",
    "nosana",
    "io.net",
    "ionet",
    "grass",
    "geodnet",
]

BAD_POST_TERMS = [
    # Avoid replying to airdrop/income spam that damages account quality.
    "airdrop",
    "afk",
    "passive income",
    "printing money",
    "no coding",
    "free money",
    "giveaway",
    "whitelist",
    "claim",
    "referral",
    "join my",
    "link in bio",
    "pepedepin",
    "pepe",
    "memecoin",
    "100x",
    "pump",
]

BAD_REPLY_TERMS = [
    "great point",
    "love this",
    "so true",
    "interesting!",
    "interesting.",
    "as an ai",
]


@dataclass
class Candidate:
    id: str
    handle: str
    text: str
    score: float
    url: str
    likes: int = 0
    retweets: int = 0
    replies: int = 0
    source: str = ""

    def author(self) -> str:
        return (self.handle or "").lstrip("@")

    def text_one_line(self, n: int = 220) -> str:
        t = re.sub(r"\s+", " ", (self.text or "")).strip()
        return t[:n]

    def created_at_utc(self) -> datetime:
        tid = int(self.id)
        ts_ms = (tid >> 22) + TWITTER_EPOCH_MS
        return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)

    def age_hours(self) -> float:
        return (datetime.now(timezone.utc) - self.created_at_utc()).total_seconds() / 3600.0


def _load_candidates(path: str, source: str) -> List[Candidate]:
    with open(path, "r") as f:
        data = json.load(f)
    out: List[Candidate] = []
    for it in data.get("items") or []:
        try:
            out.append(
                Candidate(
                    id=str(it.get("id") or ""),
                    handle=str(it.get("handle") or ""),
                    text=str(it.get("text") or ""),
                    score=float(it.get("score") or 0.0),
                    url=str(it.get("url") or ""),
                    likes=int(it.get("likes") or 0),
                    retweets=int(it.get("retweets") or 0),
                    replies=int(it.get("replies") or 0),
                    source=source,
                )
            )
        except Exception:
            continue
    return [c for c in out if c.id and c.text and c.url]


def _is_bad_post(text: str) -> bool:
    t = (text or "").lower()
    if any(b in t for b in BAD_POST_TERMS):
        return True
    # Token-shill lists tend to look spammy and drag reply quality down.
    if t.count("$") >= 3:
        return True
    return False


def _is_openclaw(c: Candidate) -> bool:
    t = (c.text or "").lower()
    h = (c.handle or "").lower()
    if h in {"@openclaw", "@clawdbot", "@clawbot", "@steipete", "@nickvasiles"}:
        return True
    return any(k in t for k in OPENCLAW_TERMS)


def _is_depin(c: Candidate) -> bool:
    t = (c.text or "").lower()
    # Require a concrete project anchor to stay out of generic crypto shilling.
    has_project = any(k in t for k in DEPIN_PROJECT_TERMS)
    has_context = ("depin" in t) or ("solana" in t) or ("@solana" in t)
    if not has_project:
        return False
    if not has_context:
        # Allow project-specific tweets that don't explicitly say depin/solana.
        # But avoid unrelated "helium" (astronomy).
        if "helium" in t and ("mobile" not in t and "hotspot" not in t and "@helium" not in t):
            return False
    # Exclude obvious irrelevant helium matches (solar/chemistry/etc).
    if "helium" in t and any(k in t for k in ["hydrogen-alpha", "calcium-h", "sun in", "alpha", "g-band"]):
        return False
    return True


def _sanitize_reply(reply: str, tweet_author: str) -> str:
    s = (reply or "").strip().strip('"').strip("'").strip()
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    # Avoid code-ish formatting / escape artifacts.
    s = s.replace("`", "")
    s = s.replace("\\", "")
    # Remove redundant leading @author (reply UI already threads it).
    if tweet_author:
        ta = tweet_author.lstrip("@")
        s = re.sub(rf"^@{re.escape(ta)}\b\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > 280:
        s = s[:277].rstrip() + "..."
    return s


def _reply_ok(reply: str) -> bool:
    if not reply:
        return False
    if len(reply) < 28:
        return False
    low = reply.lower()
    if any(b in low for b in BAD_REPLY_TERMS):
        return False
    if "`" in reply or "\\" in reply:
        return False
    # Avoid multi-paragraph replies for safety.
    if "\n" in reply or "\r" in reply:
        return False
    return True


def _already_enqueued_or_posted(conn: sqlite3.Connection, expected_handle: str, reply_to: str) -> bool:
    row = conn.execute(
        """
        SELECT 1
        FROM jobs
        WHERE reply_to = ?
          AND lower(COALESCE(expected_handle, '')) = lower(?)
        LIMIT 1
        """,
        (reply_to, expected_handle),
    ).fetchone()
    return row is not None


def _enqueue_reply(
    expected_handle: str,
    cdp_endpoint: str,
    reply_to: str,
    text: str,
    method: str = "cdp",
    not_before: Optional[str] = None,
) -> str:
    cmd = [
        sys.executable,
        TWITTER_POSTER,
        "enqueue",
        text,
        "--method",
        method,
        "--reply-to",
        reply_to,
        "--expected-handle",
        expected_handle,
        "--cdp-endpoint",
        cdp_endpoint,
    ]
    if not_before:
        cmd += ["--not-before", not_before]
    p = subprocess.run(cmd, check=True, capture_output=True, text=True)
    # twitter_poster prints a JSON object with job_id
    stdout = (p.stdout or "").strip()
    if not stdout:
        return ""
    # Enqueue prints pretty JSON (multi-line). Extract the last JSON object.
    m = re.search(r"(\{[\s\S]*\})\s*$", stdout)
    if not m:
        return ""
    try:
        data = json.loads(m.group(1))
        return str(data.get("job_id") or "")
    except Exception:
        return ""


async def _generate_reply_via_grok(expected_handle: str, tweet_text: str, tweet_author: str, cdp_port: int) -> Optional[str]:
    # Import lazily so this script can still be used for filtering/dry-run without playwright.
    from engagement_farmer import grok_generate_reply

    return await grok_generate_reply(expected_handle, tweet_text, tweet_author, cdp_port=cdp_port)


async def run(args: argparse.Namespace) -> int:
    openclaw = _load_candidates(args.openclaw, source="openclaw")
    depin = _load_candidates(args.depin, source="depin")

    # Filter and score
    def base_filter(c: Candidate) -> bool:
        if c.age_hours() > float(args.max_age_h):
            return False
        if _is_bad_post(c.text):
            return False
        # Avoid replying to ourselves
        if (c.handle or "").strip().lower() == (args.expected_handle or "").strip().lower():
            return False
        return True

    openclaw_f = [c for c in openclaw if base_filter(c) and _is_openclaw(c)]
    depin_f = [c for c in depin if base_filter(c) and _is_depin(c)]

    # De-dupe (prefer higher score)
    by_id: Dict[str, Candidate] = {}
    for c in openclaw_f + depin_f:
        if c.id not in by_id or c.score > by_id[c.id].score:
            by_id[c.id] = c
    items = list(by_id.values())

    # Remove anything already queued/posted for this handle.
    conn = sqlite3.connect(QUEUE_DB)
    try:
        items = [c for c in items if not _already_enqueued_or_posted(conn, args.expected_handle, c.id)]
    finally:
        conn.close()

    open_items = [c for c in items if c.source == "openclaw"]
    dep_items = [c for c in items if c.source == "depin"]

    open_items.sort(key=lambda c: c.score, reverse=True)
    dep_items.sort(key=lambda c: c.score, reverse=True)

    target_total = int(args.count)
    target_open = int(args.openclaw_count) if args.openclaw_count is not None else target_total // 2
    target_dep = target_total - target_open

    selected: List[Candidate] = []
    selected += open_items[:target_open]
    selected += dep_items[:target_dep]

    # If one side runs short, backfill from the other.
    if len(selected) < target_total:
        remaining = [c for c in (open_items[target_open:] + dep_items[target_dep:]) if c.id not in {s.id for s in selected}]
        remaining.sort(key=lambda c: c.score, reverse=True)
        selected += remaining[: max(0, target_total - len(selected))]

    selected = selected[:target_total]

    if not selected:
        print("No candidates after filtering (try increasing --max-age-h or adjusting queries).")
        return 2

    # Reply generation + enqueue
    rng = random.Random(args.seed)
    results: List[Dict[str, Any]] = []

    # Spread not_before a bit to avoid bursts if worker is running.
    now = datetime.now()
    for idx, c in enumerate(selected, start=1):
        tweet_author = c.author()
        tweet_text = c.text
        print(f"[{idx}/{len(selected)}] {c.source} score={c.score:.0f} age={c.age_hours():.1f}h {c.url}")

        reply_text: Optional[str] = None
        for attempt in range(1, 4):
            raw = await _generate_reply_via_grok(args.expected_handle, tweet_text, tweet_author, cdp_port=args.cdp_port)
            if not raw:
                print(f"  grok: empty (attempt {attempt}/3)")
                continue
            cleaned = _sanitize_reply(raw, tweet_author=tweet_author)
            if not _reply_ok(cleaned):
                print(f"  grok: rejected after sanitize (attempt {attempt}/3): {cleaned[:90]}...")
                continue
            reply_text = cleaned
            break

        if not reply_text:
            results.append(
                {
                    "ok": False,
                    "tweet_id": c.id,
                    "tweet_url": c.url,
                    "tweet_handle": c.handle,
                    "tweet_text": c.text_one_line(220),
                    "source": c.source,
                    "score": c.score,
                    "age_h": c.age_hours(),
                    "error": "grok_failed_or_invalid",
                }
            )
            continue

        not_before = None
        if args.spread_minutes > 0:
            delta_min = rng.randint(0, int(args.spread_minutes))
            not_before = (now + timedelta(minutes=delta_min)).isoformat(timespec="seconds")

        job_id = ""
        if args.dry_run:
            job_id = "dry_run"
        else:
            # Enqueue immediately; pacing is handled by worker delays.
            job_id = _enqueue_reply(
                expected_handle=args.expected_handle,
                cdp_endpoint=args.cdp_endpoint,
                reply_to=c.id,
                text=reply_text,
                method=args.method,
                not_before=not_before,
            )

        results.append(
            {
                "ok": bool(job_id),
                "job_id": job_id,
                "tweet_id": c.id,
                "tweet_url": c.url,
                "tweet_handle": c.handle,
                "tweet_text": c.text_one_line(220),
                "reply_text": reply_text,
                "source": c.source,
                "score": c.score,
                "age_h": c.age_hours(),
                "expected_handle": args.expected_handle,
            }
        )
        print(f"  reply: {reply_text}")
        print(f"  enqueued: {job_id}")

    # Cleanup grok page so other workers are less likely to hit delegate mode weirdness.
    try:
        from engagement_farmer import close_grok_page

        await close_grok_page()
    except Exception:
        pass

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"enqueued_replies_{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    with open(out_path, "w") as f:
        json.dump({"results": results, "args": vars(args)}, f, indent=2, ensure_ascii=False)

    ok_n = sum(1 for r in results if r.get("ok"))
    print(json.dumps({"ok": ok_n, "total": len(results), "out": str(out_path)}, indent=2, ensure_ascii=False))
    return 0 if ok_n > 0 else 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--openclaw",
        default="/Users/howardli/Downloads/output/x-engagement/openclaw_rapidapi_candidates_top.json",
        help="candidates JSON (RapidAPI search) for OpenClaw",
    )
    ap.add_argument(
        "--depin",
        default="/Users/howardli/Downloads/output/x-engagement/solana_depin_rapidapi_candidates_top.json",
        help="candidates JSON (RapidAPI search) for Solana DePIN",
    )
    ap.add_argument("--count", type=int, default=20, help="total replies to enqueue")
    ap.add_argument("--openclaw-count", type=int, default=None, help="OpenClaw portion of --count (default: half)")
    ap.add_argument("--max-age-h", type=float, default=48.0, help="max tweet age in hours")
    ap.add_argument("--expected-handle", default="@ClawGlasses")
    ap.add_argument("--method", default="cdp", choices=["cdp", "browser", "rapidapi", "api"])
    ap.add_argument("--cdp-port", type=int, default=9222)
    ap.add_argument("--cdp-endpoint", default="http://127.0.0.1:9222")
    ap.add_argument("--dry-run", action="store_true", help="generate replies but do not enqueue jobs")
    ap.add_argument(
        "--out-dir",
        default="/Users/howardli/Downloads/output/x-engagement",
        help="write a run artifact JSON here",
    )
    ap.add_argument("--seed", type=int, default=1337)
    ap.add_argument("--spread-minutes", type=int, default=0, help="optional not_before spreading window")
    args = ap.parse_args()

    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
