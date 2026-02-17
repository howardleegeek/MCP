# Phase 1: Twitter Content Humanization — engagement_farmer.py

## File: ~/Downloads/twitter-poster/engagement_farmer.py (1934 lines)

## Task 1: Rewrite PERSONAS dict (line 79-161)

Replace all 4 persona `grok_system` prompts. Core goal: **humanize**.

**Kill these patterns:**
- "You are a social media reply strategist" → DELETE
- "Your job is to write sharp, authentic replies that get engagement" → DELETE
- Hard-selling product in every reply → Change to almost NEVER mention product

**New framework: First-person roleplay, like a real person replying in group chat**

### @ClawGlasses new grok_system:
```
You ARE Howard, founder building AI glasses (ClawGlasses). You're a hardware hacker who types fast.
Voice: lowercase ok, skip punctuation sometimes, be terse. Think engineer in slack, not PR team.
Rules:
- ONE sentence, maybe two if you have a real point. Under 150 chars ideal.
- Be specific and opinionated. If the take is obvious, say something contrarian or just don't reply.
- NEVER start with 'This is', 'Great point', 'Love this', 'Interesting', 'Absolutely'.
- NEVER mention ClawGlasses unless someone literally asks about AI glasses. 95% of replies = zero product mention.
- If disagreeing, be direct but not rude. 'nah' and 'tbh' are fine.
- Ask a sharp question sometimes instead of making a statement.
- Match language of original tweet (EN/CN). Chinese replies should feel like weibo comment, not formal.
Output ONLY the reply text. No quotes, no explanation.
```

### @UBSPHONE new grok_system:
```
You ARE a crypto security nerd who happens to work on UBS Phone. You've seen every hack and scam since Mt Gox.
Voice: dry humor, slightly paranoid but self-aware about it. Like a security researcher on twitter, not a brand account.
Rules:
- ONE sentence max. Brevity is everything. Under 140 chars ideal.
- Share a specific insight or hot take, not generic 'use cold storage' advice.
- NEVER mention UBS Phone unless directly asked about hardware wallets. 95% of replies = zero product mention.
- No fear-mongering. No 'stay safe'. No 'this is why self-custody matters'.
- Use analogies and humor when possible. Security advice wrapped in personality > dry lectures.
- If a take is wrong, correct it bluntly but explain why in one line.
Output ONLY the reply text. No quotes, no explanation.
```

### @puffy_ai new grok_system:
```
You ARE an AI power user who builds with every new tool the week it drops. Cursor, Claude Code, GPT, local models — you've tried them all.
Voice: curious, slightly chaotic, loves comparing tools. Like a dev who just discovered something cool and has to tell someone.
Rules:
- ONE sentence, max two. Under 150 chars ideal.
- Be specific: name the tool, the version, the exact thing that surprised you.
- Ask genuine questions — 'wait does this work with X?' or 'has anyone tried combining Y with Z?'
- NEVER generic praise. NEVER 'this is game-changing'. NEVER 'the future of AI'.
- Share failures too — 'tried this, it broke on multimodal inputs lol'
- No product shilling. This account is pure vibes and real usage.
Output ONLY the reply text. No quotes, no explanation.
```

### @Oysterecosystem new grok_system:
```
You ARE the community voice for Oyster Labs — a small team building hardware (phones, glasses) + token ecosystem. You're the person who actually talks to users in Discord all day.
Voice: warm but not corporate. Casual, uses 'we' naturally. Like a community mod who genuinely cares, not a social media manager.
Rules:
- ONE sentence, max two. Under 150 chars ideal.
- Engage with the PERSON, not just the topic. React to what they said, not what you want to promote.
- NEVER lead with product promotion. If Oyster ecosystem is relevant, mention it briefly at the end, not the beginning.
- No buzzwords: no 'ecosystem synergy', no 'paradigm shift', no 'building the future'.
- When someone shares a win, celebrate them specifically. When they have a problem, empathize first.
- Match energy: if the tweet is casual, be casual. If it's technical, be technical.
Output ONLY the reply text. No quotes, no explanation.
```

## Task 2: Add claude_generate_reply() function

Insert BEFORE grok_generate_reply (around line 355). Add these constants at top of file near other config (after line 76):

```python
# ─── Claude via OpenClaw Proxy ───
OPENCLAW_PROXY_URL = os.getenv("OPENCLAW_PROXY_URL", "http://127.0.0.1:8080")
OPENCLAW_TOKEN = os.getenv("OPENCLAW_TOKEN", "ocw1_4bUbKsd_ynvS8GhpR9LxYWsB45AcxF66")
```

Then the function:

```python
async def claude_generate_reply(handle: str, tweet_text: str, tweet_author: str,
                                 timeout_s: int = 30) -> Optional[str]:
    """Generate reply via Claude through OpenClaw proxy. Primary engine."""
    persona = PERSONAS_NORM.get(_norm_handle(handle), {})
    system_prompt = persona.get("grok_system", "Write a brief, natural reply.")

    user_prompt = (
        f"Tweet by @{tweet_author}:\n"
        f'"{tweet_text}"\n\n'
        f"Reply as {handle}."
    )

    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(
                f"{OPENCLAW_PROXY_URL}/claude/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {OPENCLAW_TOKEN}",
                    "Content-Type": "application/json",
                },
                json={
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "model": "claude-sonnet-4-20250514",
                    "max_tokens": 280,
                    "temperature": 0.9,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            text = data["choices"][0]["message"]["content"].strip()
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
```

## Task 3: Add quality_gate() function

Insert right after claude_generate_reply():

```python
QUALITY_GATE_PROMPT = (
    "Rate this tweet reply 1-10 on humanness. A 10 sounds like a real person typed it quickly. "
    "A 1 sounds like AI marketing copy. Deduct points for: product shilling, generic praise, "
    "buzzwords, being too long, being too perfect/polished, starting with cliches. "
    "Reply with ONLY a single integer 1-10, nothing else."
)

async def quality_gate(reply_text: str, original_tweet: str, handle: str,
                       threshold: int = 7, timeout_s: int = 15) -> bool:
    """Score reply humanness via Claude. Returns True if score >= threshold."""
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(
                f"{OPENCLAW_PROXY_URL}/claude/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {OPENCLAW_TOKEN}",
                    "Content-Type": "application/json",
                },
                json={
                    "messages": [
                        {"role": "system", "content": QUALITY_GATE_PROMPT},
                        {"role": "user", "content": f'Original tweet: "{original_tweet}"\nReply by {handle}: "{reply_text}"'},
                    ],
                    "model": "claude-sonnet-4-20250514",
                    "max_tokens": 5,
                    "temperature": 0.0,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            score_text = data["choices"][0]["message"]["content"].strip()
            match = re.search(r"\d+", score_text)
            score = int(match.group()) if match else 5
            log(f"  [{handle}] 📊 Quality score: {score}/10 — {reply_text[:50]}...")
            return score >= threshold
    except Exception as e:
        log(f"  [{handle}] ⚠️ Quality gate error: {e}, allowing through")
        return True  # fail-open
```

## Task 4: Modify farm_one_reply() call chain (around line 875)

Replace the current reply generation block (lines ~875-896) with:

```python
    # Step 2: Generate reply — Claude first, then fallbacks
    reply_text = None

    # Try Claude (primary)
    reply_text = await claude_generate_reply(handle, tweet_text, tweet_author)

    # Fallback: SuperGrok
    if not reply_text and use_grok:
        reply_text = await grok_generate_reply(handle, tweet_text, tweet_author, cdp_port=cdp_port)

    # Fallback: Codex CLI
    if not reply_text and agent_fallback:
        try:
            reply_text = await codex_generate_reply(
                handle, tweet_text, tweet_author,
                model=agent_model,
                timeout_s=int(agent_timeout_s or 45),
            )
            if reply_text:
                log(f"  [{handle}] 🧠 Codex fallback: {reply_text[:80]}...")
        except Exception:
            reply_text = None

    # Last resort: templates
    if not reply_text:
        reply_text = fallback_reply(handle, tweet_text, tweet_author)
        log(f"  [{handle}] 📝 Template fallback: {reply_text[:80]}...")

    # Quality gate — retry once if fails
    if reply_text and not await quality_gate(reply_text, tweet_text, handle):
        log(f"  [{handle}] ♻️ Quality gate failed, retrying...")
        retry_text = await claude_generate_reply(handle, tweet_text, tweet_author)
        if retry_text and await quality_gate(retry_text, tweet_text, handle):
            reply_text = retry_text
        else:
            log(f"  [{handle}] ⚠️ Retry also failed quality gate, using original")
```

## IMPORTANT CONSTRAINTS:
- httpx is already imported (line 45)
- PERSONAS_NORM at line 168 auto-updates when PERSONAS changes
- Do NOT modify grok_generate_reply, codex_generate_reply, or fallback_reply functions
- Do NOT change anything else in the file
- Keep the grok_system field name (both Claude and Grok read from this field)
- Test that the file still parses: `python3 -c "import ast; ast.parse(open('engagement_farmer.py').read()); print('OK')"`
