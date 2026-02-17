#!/usr/bin/env python3
"""Fetch recent OpenClaw-adjacent tweets via RapidAPI and write a candidates JSON.

This avoids CDP/Playwright for discovery (less flaky) and produces the same schema
as output/x-engagement/openclaw_hot_candidates*.json:
  {"items": [{"id","handle","text","score","url"} ...]}
"""

import argparse
import json
import os
import time
from typing import Dict, List

import httpx


def _load_rapidapi_config() -> Dict[str, str]:
    cfg_path = os.path.expanduser("~/.twitter-poster/config.json")
    try:
        with open(cfg_path, "r") as f:
            cfg = json.load(f)
        return {
            "key": cfg.get("rapidapi_key", ""),
            "host": cfg.get("rapidapi_host", "twitter241.p.rapidapi.com"),
        }
    except Exception:
        return {"key": "", "host": "twitter241.p.rapidapi.com"}


def _extract_entries(data: dict) -> List[dict]:
    # Same parsing logic as engagement_farmer.py (RapidAPI provider varies a bit).
    out = []
    instructions = data.get("result", {}).get("timeline", {}).get("instructions", [])
    for inst in instructions:
        for entry in inst.get("entries", []) or []:
            content = entry.get("content", {}) or {}
            tweet_result = (
                content.get("itemContent", {})
                .get("tweet_results", {})
                .get("result", {})
            )
            legacy = tweet_result.get("legacy", {}) or {}
            if not legacy:
                continue

            tweet_id = legacy.get("id_str") or ""
            text = legacy.get("full_text") or ""
            likes = int(legacy.get("favorite_count") or 0)
            rts = int(legacy.get("retweet_count") or 0)
            replies = int(legacy.get("reply_count") or 0)

            user_result = (
                tweet_result.get("core", {})
                .get("user_results", {})
                .get("result", {})
            ) or {}
            # Provider variance: sometimes screen_name is under user_result.core.screen_name
            # (not legacy). Fall back across known shapes.
            author = (
                (user_result.get("core") or {}).get("screen_name")
                or user_result.get("screen_name")
                or (user_result.get("legacy") or {}).get("screen_name")
                or ""
            )
            handle = f"@{author}" if author else ""

            if not tweet_id or not text or not handle:
                continue

            score = likes + (2 * rts) + (1 * replies)
            out.append(
                {
                    "id": tweet_id,
                    "handle": handle,
                    "text": text,
                    "score": float(score),
                    "url": f"https://x.com/{author}/status/{tweet_id}",
                    "likes": likes,
                    "retweets": rts,
                    "replies": replies,
                }
            )
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--out",
        default="/Users/howardli/Downloads/output/x-engagement/openclaw_rapidapi_candidates.json",
    )
    ap.add_argument("--count", type=int, default=50, help="count per query (provider-dependent)")
    ap.add_argument("--type", default="Latest", help="RapidAPI search type (Latest/Top)")
    ap.add_argument("--sleep-s", type=float, default=0.35, help="jitter between requests")
    ap.add_argument(
        "--query",
        action="append",
        default=[],
        help="repeatable; if omitted, uses a strong default OpenClaw query set",
    )
    args = ap.parse_args()

    cfg = _load_rapidapi_config()
    if not cfg["key"]:
        raise SystemExit("RapidAPI key missing in ~/.twitter-poster/config.json (rapidapi_key).")

    queries = args.query or [
        "OpenClaw",
        "@openclaw",
        "clawdbot",
        "\"clawd bot\"",
        "moltbook",
        "steipete openclaw",
        "nickvasiles clawd",
        "visionclaw",
    ]

    items_by_id: Dict[str, dict] = {}
    headers = {"X-RapidAPI-Key": cfg["key"], "X-RapidAPI-Host": cfg["host"]}
    with httpx.Client(timeout=20.0) as client:
        for q in queries:
            resp = client.get(
                f"https://{cfg['host']}/search-v2",
                params={"type": args.type, "count": str(args.count), "query": q},
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()
            for it in _extract_entries(data):
                tid = str(it["id"])
                # Keep the max score version if duplicates appear across queries.
                if tid not in items_by_id or float(it.get("score", 0)) > float(items_by_id[tid].get("score", 0)):
                    items_by_id[tid] = it
            time.sleep(args.sleep_s)

    items = sorted(items_by_id.values(), key=lambda x: float(x.get("score", 0)), reverse=True)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump({"items": items, "queries": queries}, f, indent=2)
    print(json.dumps({"out": args.out, "items": len(items), "queries": len(queries)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
