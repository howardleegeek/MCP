#!/usr/bin/env python3
"""Enqueue high-engagement OpenClaw-related replies with a warmer, more human tone.

Design goals:
- English only
- 1-3 sentences, grounded in the OP's post
- At least one concrete point + one question
- Avoid templated spam (X is strict in 2025-2026); high diversity is required
- Avoid backticks and literal \\n

Input is a JSON file produced by our top-search scraper:
  output/x-engagement/openclaw_hot_candidates2.json
"""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import sqlite3
from typing import Any, Dict, List


# Keep relevance strict to avoid drifting into generic "AI agent" Twitter.
RELEVANT_TERMS = [
    "openclaw",
    "open claw",
    "clawbot",
    "clawdbot",
    "visionclaw",
    "clawd",
    "clawd bot",
    "moltbook",
    "moltbot",
]

HANDLE_ALLOWLIST = {
    "@openclaw",
    "@clawdbot",
    "@clawbot",
    "@steipete",
    "@nickvasiles",
    "@andresmax",
    "@marshallrichrds",
    "@tbpn",
}

# Small, local stopword list for anchor extraction / similarity checks.
STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "your",
    "you",
    "are",
    "was",
    "were",
    "have",
    "has",
    "had",
    "will",
    "just",
    "like",
    "really",
    "very",
    "into",
    "about",
    "when",
    "what",
    "how",
    "why",
    "can",
    "could",
    "should",
    "would",
    "it",
    "its",
    "they",
    "them",
    "their",
    "our",
    "ours",
    "we",
    "i",
    "a",
    "an",
    "to",
    "of",
    "in",
    "on",
    "as",
    "at",
    "be",
    "is",
    "not",
    "no",
}

# Avoid accidentally quoting toxic/profane tokens as "anchors".
BANNED_ANCHORS = {
    "asshole",
    "idiot",
    "stupid",
    "dumb",
    "fuck",
    "fucking",
    "shit",
    "bitch",
    "bastard",
    "retard",
}


def _clip(s: str, n: int = 280) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n].rstrip()


def _is_relevant(it: Dict[str, Any]) -> bool:
    t = (it.get("text") or "").lower()
    h = (it.get("handle") or "").lower()
    if h in HANDLE_ALLOWLIST:
        return True
    return any(k in t for k in RELEVANT_TERMS)


def _norm_for_similarity(s: str) -> str:
    s = s.lower()
    s = re.sub(r"https?://\\S+", " ", s)
    s = re.sub(r"@[A-Za-z0-9_]+", " ", s)
    s = re.sub(r"#[A-Za-z0-9_]+", " ", s)
    s = re.sub(r"[^a-z0-9\\s]", " ", s)
    s = re.sub(r"\\s+", " ", s).strip()
    return s


def _token_ngrams(s: str, n: int = 3) -> set:
    toks = [t for t in _norm_for_similarity(s).split(" ") if t and t not in STOPWORDS]
    if len(toks) < n:
        return set(toks)
    return {" ".join(toks[i : i + n]) for i in range(len(toks) - n + 1)}


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _extract_anchors(text: str, handle: str) -> List[str]:
    """Extract tweet-specific anchors to reduce templating."""
    anchors: List[str] = []
    if handle and handle.startswith("@") and handle.lower() not in ("@openclaw",):
        anchors.append(handle)

    anchors += re.findall(r"#[A-Za-z0-9_]{4,}", text)[:3]
    anchors += re.findall(r"@[A-Za-z0-9_]{4,}", text)[:3]

    words = re.findall(r"[A-Za-z][A-Za-z0-9_\\-]{4,}", text)
    for w in words:
        wl = w.lower()
        if wl in STOPWORDS:
            continue
        if wl in ("openclaw", "clawbot", "clawdbot", "visionclaw"):
            anchors.append(w)
            continue
        if any(c.isupper() for c in w[1:]) or any(c.isdigit() for c in w):
            anchors.append(w)

    out: List[str] = []
    seen = set()
    for a in anchors:
        a = a.strip()
        if not a or len(a) > 22:
            continue
        if a.lower() in BANNED_ANCHORS:
            continue
        # Avoid shouting / toxic-looking ALLCAPS tokens as anchors.
        if len(a) >= 6 and a.isalpha() and a.upper() == a:
            continue
        k = a.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(a)
        if len(out) >= 3:
            break
    return out


def _topic(text_l: str) -> str:
    if any(k in text_l for k in ["setup", "install", "docker", "deploy", "one command", "one-click", "readme"]):
        return "setup"
    if any(k in text_l for k in ["memory", "checkpoint", "resume", "state", "event log"]):
        return "memory"
    if any(k in text_l for k in ["vision", "camera", "glasses", "pixels", "ocr"]):
        return "vision"
    if any(k in text_l for k in ["computer-use", "computer use", "browser", "ui", "playwright"]):
        return "computer_use"
    if any(k in text_l for k in ["sandbox", "permissions", "allowlist", "secrets", "network"]):
        return "safety"
    if any(k in text_l for k in ["cost", "routing", "provider", "models", "latency"]):
        return "routing"
    if any(k in text_l for k in ["release", "version", "upgrade", "migration", "breaking"]):
        return "release"
    return "general"


def _make_reply(it: Dict[str, Any], rng: random.Random) -> str:
    raw = (it.get("text") or "").strip()
    t = raw.lower()
    h = (it.get("handle") or "").strip()

    anchors = _extract_anchors(raw, h)
    anchor = rng.choice(anchors) if anchors else ""
    if anchor:
        # Avoid @ spam unless it's a core OpenClaw/community handle, and even then
        # keep it rare. We want "human builder" vibes, not mention farming.
        if anchor.startswith("@") and anchor.lower() not in HANDLE_ALLOWLIST:
            anchor = ""
        elif anchor.startswith("@") and rng.random() < 0.8:
            anchor = ""

    topic = _topic(t)

    # Keep openers as clauses (not full sentences) to stay within 1-3 sentences.
    openers = [
        "Right abstraction:",
        "Builder move:",
        "Love seeing this:",
        "Been there:",
        "This compounds:",
        "This is heading somewhere:",
        "The key is reliability:",
        "The hard part is ops:",
        "This is why OpenClaw is fun:",
    ]

    s1_bank = {
        "setup": [
            "Getting setup friction to near-zero is the real multiplier.",
            "A one-command path beats a perfect README every time.",
            "Defaults are the product: first run should feel inevitable.",
        ],
        "memory": [
            "The moment it works across restarts is when it stops being a demo.",
            "Inspectable state + replayable logs turns chaos into engineering.",
            "Tiny checkpoints plus an event log usually beats a giant opaque memory blob.",
        ],
        "vision": [
            "Vision unlocks a lot, but it is also where safety and privacy get real fast.",
            "The clean pattern is: scoped inputs, short-lived creds, and reversible actions.",
            "Once pixels are in the loop, you want an audit trail by default.",
        ],
        "computer_use": [
            "UI agents become debuggable the moment you log screenshots + tool args.",
            "Computer-use is great until the first flaky selector; traces save you.",
            "A replayable trace is the difference between a magic trick and a system.",
        ],
        "safety": [
            "Least privilege + explicit allowlists is the only way this scales past hackers.",
            "Safe execution is mostly about defaults and reversible operations.",
            "The best sandboxes make the safe thing the easy thing.",
        ],
        "routing": [
            "Routing cheap vs expensive models works best when it is policy-driven, not manual.",
            "Escalation rules keep it fast without turning it into a slot machine.",
            "Cost controls feel human when they are tied to risk, not tokens.",
        ],
        "release": [
            "Upgrades are where trust gets won: migrations should be boring and reversible.",
            "Versioning is underrated; compatibility bugs kill momentum quietly.",
            "Fast shipping is great, but stable interfaces are what compound adoption.",
        ],
        "general": [
            "The interesting part is how you make it reliable after the first wow moment.",
            "The loop is getting real: observe, decide, act, then explain what happened.",
            "This is heading toward an ops console, not just a bot.",
        ],
    }
    s1 = rng.choice(s1_bank[topic])
    if anchor and rng.random() < 0.35:
        # Only attach anchors that look safe/useful (avoid random tokens).
        safe_tokens = {"openclaw", "clawdbot", "clawd", "moltbook", "moltbot", "visionclaw"}
        if anchor.startswith("@") or anchor.startswith("#") or anchor.lower() in safe_tokens:
            # Remove trailing punctuation before appending an anchor so we don't
            # accidentally create an extra sentence boundary.
            s1 = s1.rstrip()
            if s1 and s1[-1] in ".!?":
                s1 = s1[:-1]
            s1 = f"{s1} ({anchor})"

    s2_bank = {
        "setup": [
            "We usually win by shipping opinionated defaults + a guided first-run checklist.",
            "The biggest unlock is making failure states obvious: logs, retries, and a single place to look.",
            "A small known-good profile (FS, network, secrets) prevents 80% of early churn.",
        ],
        "memory": [
            "We treat the timeline as an event stream, then snapshot just enough to resume quickly.",
            "A strict boundary between task state and long-term prefs keeps debugging sane.",
            "Idempotent actions + event logs make resume feel safe instead of spooky.",
        ],
        "vision": [
            "We gate side effects with a confirm step for anything that cannot be trivially undone.",
            "We keep a tight allowlist of actions, and log every tool call with enough context to replay.",
            "We scope what the model can see (ROI/blur) before it ever reaches the agent loop.",
        ],
        "computer_use": [
            "We found it helps to treat the browser as a tool with strict timeouts and a replay log.",
            "A confirm step before destructive clicks is cheap insurance.",
            "We log a short trace per run so why did it do that is answerable.",
        ],
        "safety": [
            "Hard per-step timeouts + an audit log is what keeps it usable day 30, not day 1.",
            "A default-deny sandbox with a small allowlist is way easier to reason about.",
            "If permissions are explicit, it invites contributions instead of fear.",
        ],
        "routing": [
            "We use an escalation ladder: cheap for read, expensive for uncertainty and write actions.",
            "A policy like expensive only for side effects keeps costs predictable.",
            "We also pin a model per workflow so results are reproducible.",
        ],
        "release": [
            "We try to make breaking changes loud: versioned schemas + automatic migrations + rollback.",
            "Changelog plus a compatibility test suite goes a long way for community trust.",
            "Stability is a feature: fewer surprises means people build more.",
        ],
        "general": [
            "Reliability is mostly guardrails: timeouts, idempotency, and an event log you can replay.",
            "The next step is making the system explainable: what it saw, why it acted, what changed.",
            "The human feeling comes from predictable behavior and good failure messages.",
        ],
    }
    s2 = rng.choice(s2_bank[topic])

    q_bank = {
        "setup": [
            "What is the one step that still trips new users up?",
            "Do you have a one-command deploy path, or still iterating on packaging?",
            "Are you pinning versions in the default install, or tracking latest?",
        ],
        "memory": [
            "How are you representing state today: snapshots, event log, or both?",
            "Do you separate task memory from long-term preferences?",
            "What is the biggest source of state bugs right now?",
        ],
        "vision": [
            "Do you gate irreversible actions with a confirm step?",
            "How are you scoping the feed (ROI, blur, sampling) before it hits the model?",
            "Do you log enough context to replay a bad run?",
        ],
        "computer_use": [
            "Are you aiming for deterministic replay or best-effort traces?",
            "What is the flakiest part right now: selectors, auth, or timing?",
            "Do you log screenshots per step, or only on failure?",
        ],
        "safety": [
            "What is the first action you refuse to run without a human confirm?",
            "How strict is your default allowlist (FS, network, secrets) right now?",
            "Do you treat tool calls as a permissioned API, or free-form?",
        ],
        "routing": [
            "What is your escalation trigger today: confidence, tool type, or policy?",
            "Do you route per step, or pin a model per workflow?",
            "What is your cost vs latency tradeoff target?",
        ],
        "release": [
            "Do you version schemas and skill APIs, or keep compatibility best-effort?",
            "How do you handle migrations when workflows evolve?",
            "Do you ship a compatibility test suite for community plugins?",
        ],
        "general": [
            "What has been the hardest part to make reliable so far?",
            "Where does it still break: setup, state, or safe execution?",
            "What would you want the default dashboard to show on day 1?",
        ],
    }
    q = rng.choice(q_bank[topic])

    # Format into exactly 2-3 sentences: [sentence1] [sentence2] [question].
    # Sentence1 optionally gets a short clause prefix.
    prefix = (rng.choice(openers) + " ") if rng.random() < 0.35 else ""
    s1 = (prefix + s1).strip()

    # Ensure punctuation: s1/s2 end with '.', q ends with '?'.
    if s1 and s1[-1] not in ".!?":
        s1 += "."
    if s2 and s2[-1] not in ".!?":
        s2 += "."
    if q and not q.endswith("?"):
        q = q.rstrip(".! ") + "?"

    out = f"{s1} {s2} {q}".strip()

    return _clip(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    # Prefer RapidAPI "Top" candidates (higher signal) by default.
    ap.add_argument("--input", default="/Users/howardli/Downloads/output/x-engagement/openclaw_rapidapi_candidates_top.json")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--min-score", type=float, default=2500)
    ap.add_argument("--expected-handle", default="@ClawGlasses")
    # Default to CDP: no pop-up, and uses the persistent fingerprint browser profile.
    ap.add_argument("--method", default="cdp")
    ap.add_argument("--seed", type=int, default=21)
    ap.add_argument(
        "--max-similarity",
        type=float,
        default=0.6,
        help="Skip enqueuing if the generated reply is too similar to a previously enqueued reply in this run.",
    )
    ap.add_argument(
        "--queue-db",
        default=os.path.expanduser("~/.twitter-poster/queue.sqlite3"),
        help="SQLite queue DB for de-duplication (skip reply_to already seen).",
    )
    args = ap.parse_args()

    data = json.load(open(args.input))
    items: List[Dict[str, Any]] = data.get("items", [])

    rng = random.Random(args.seed)

    existing_reply_to = set()
    if os.path.exists(args.queue_db):
        try:
            conn = sqlite3.connect(args.queue_db)
            cur = conn.cursor()
            cur.execute(
                "select reply_to from jobs where reply_to is not null and expected_handle = ? and status in ('posted','queued','in_progress')",
                (args.expected_handle,),
            )
            for (rid,) in cur.fetchall():
                if rid:
                    existing_reply_to.add(str(rid))
            conn.close()
        except Exception:
            # If de-dupe fails, continue without it (better to keep running than block).
            existing_reply_to = set()

    picked: List[Dict[str, Any]] = []
    seen = set()
    for it in items:
        sid = it.get("id")
        if not sid or sid in seen:
            continue
        seen.add(sid)

        if sid in existing_reply_to:
            continue

        if (it.get("score") or 0) < args.min_score:
            continue
        h = (it.get("handle") or "").strip()
        if h == args.expected_handle:
            continue
        txt = (it.get("text") or "").strip()
        # Many high-signal OpenClaw tweets are short (links / quick notes).
        # Still worth replying if the author is in-ecosystem and engagement is high.
        if len(txt) < 20:
            continue
        if txt.count("http") >= 2:
            continue
        if not _is_relevant(it):
            continue

        picked.append(it)
        if len(picked) >= args.limit:
            break

    ok = 0
    seen_ngrams = []
    for it in picked:
        reply_to = it["id"]
        text = _make_reply(it, rng)

        if "`" in text or "\\n" in text:
            continue
        if len(text) > 280:
            continue

        ng = _token_ngrams(text, n=3)
        if any(_jaccard(ng, prev) >= args.max_similarity for prev in seen_ngrams):
            continue
        seen_ngrams.append(ng)

        cmd = [
            sys.executable,
            "twitter_poster.py",
            "enqueue",
            text,
            "--method",
            args.method,
            "--reply-to",
            reply_to,
            "--expected-handle",
            args.expected_handle,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            # Older enqueue variants may not accept expected-handle.
            cmd2 = [sys.executable, "twitter_poster.py", "enqueue", text, "--method", args.method, "--reply-to", reply_to]
            r2 = subprocess.run(cmd2, capture_output=True, text=True)
            if r2.returncode != 0:
                continue
        ok += 1

    print(json.dumps({"picked": len(picked), "enqueued": ok}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
