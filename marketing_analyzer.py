"""
Marketing Data Analyzer for Twitter

Usage:
    python3 marketing_analyzer.py --action snapshot --account @HANDLE --cdp-endpoint http://127.0.0.1:9222
    python3 marketing_analyzer.py --action competitors --cdp-endpoint http://127.0.0.1:9222
    python3 marketing_analyzer.py --action trends --cdp-endpoint http://127.0.0.1:9222
    python3 marketing_analyzer.py --action performance --account @HANDLE --cdp-endpoint http://127.0.0.1:9222
    python3 marketing_analyzer.py --action daily --account @HANDLE --cdp-endpoint http://127.0.0.1:9222

Features:
    - C1a: Analytics Snapshot - Capture and analyze Twitter Analytics dashboard
    - C1b: Competitor Analysis - Analyze competitor profiles and strategies
    - C1c: Trend Detection - Discover trending topics relevant to your niche
    - C1d: Content Performance - Analyze recent tweet performance
    - D1: Daily Report - Generate comprehensive marketing reports

Environment Variables:
    - ZAI_API_KEY or ANTHROPIC_AUTH_TOKEN: GLM Vision API key
    - ZAI_VISION_BASE_URL: Optional custom Vision API endpoint

Data Storage:
    - ~/.twitter-poster/analytics/YYYYMMDD-HANDLE.json
    - ~/.twitter-poster/competitor_reports/YYYYMMDD.json
    - ~/.twitter-poster/trends/YYYYMMDD.json
    - ~/.twitter-poster/performance/YYYYMMDD-HANDLE.json
    - ~/.twitter-poster/daily_reports/YYYYMMDD.md
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import httpx
import json
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ui_agent import create_ui_agent_from_env


@dataclass
class AnalyticsData:
    """Analytics snapshot data."""
    impressions: int
    engagements: int
    followers: int
    follower_delta: int
    engagement_rate: float
    top_tweets: List[Dict[str, Any]]
    screenshot_path: Optional[str] = None


@dataclass
class CompetitorData:
    """Competitor analysis data."""
    handle: str
    category: str
    follower_count: int
    posting_frequency: str
    content_types: List[str]
    engagement_rate: float
    screenshot_path: Optional[str] = None


@dataclass
class TrendData:
    """Trend detection data."""
    topic: str
    relevance_score: float
    reason: str
    screenshot_path: Optional[str] = None


@dataclass
class TweetPerformance:
    """Individual tweet performance data."""
    summary: str
    likes: int
    retweets: int
    replies: int
    views: int
    has_media: bool


@dataclass
class ContentPerformanceData:
    """Content performance analysis data."""
    handle: str
    tweets: List[TweetPerformance]
    top_performing_types: List[str]
    media_vs_text_insights: str
    topic_distribution: Dict[str, int]


class MarketingAnalyzer:
    """Marketing data analyzer using CDP browser automation and GLM Vision."""

    def __init__(self, cdp_endpoint: str, accounts_file: Optional[str] = None, debug: bool = False, timeout: int = 30):
        """Initialize the marketing analyzer.

        Args:
            cdp_endpoint: Chrome DevTools Protocol endpoint (e.g., http://127.0.0.1:9222)
            accounts_file: Path to competitors.json configuration file
            debug: Enable debug logging
            timeout: Default timeout for operations in seconds
        """
        self.cdp_endpoint = cdp_endpoint
        self.accounts_file = accounts_file or str(Path(__file__).parent / "competitors.json")
        self.agent = create_ui_agent_from_env()
        self.base_dir = Path.home() / ".twitter-poster"
        self.debug = debug
        self.default_timeout = timeout
        self._ensure_directories()

    def _ensure_directories(self):
        """Create all required data directories."""
        for subdir in ["analytics", "competitor_reports", "trends", "performance", "daily_reports"]:
            (self.base_dir / subdir).mkdir(parents=True, exist_ok=True)

    def _log(self, message: str, level: str = "INFO"):
        """Simple logging function."""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{timestamp}] [{level}] {message}")

    def _log_debug(self, message: str):
        """Debug logging function."""
        if self.debug:
            self._log(message, level="DEBUG")

    @asynccontextmanager
    async def _get_page(self):
        """Connect to Chrome via CDP and yield a (browser, page) tuple.

        Usage:
            async with self._get_page() as (browser, page):
                await page.goto(...)
        """
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            raise ImportError("Playwright not installed. Run: pip install playwright")

        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(self.cdp_endpoint)
            context = browser.contexts[0] if browser.contexts else await browser.new_context()
            page = await context.new_page()
            page.set_default_timeout(self.default_timeout * 1000)
            try:
                yield browser, page
            finally:
                await page.close()

    async def _screenshot_to_base64(self, page, full_page: bool = False) -> str:
        """Take screenshot and return base64 encoded JPEG."""
        try:
            jpeg_bytes = await page.screenshot(type="jpeg", quality=70, full_page=full_page)
            size_kb = len(jpeg_bytes) / 1024
            self._log_debug(f"Screenshot captured: {size_kb:.2f} KB")
            return base64.b64encode(jpeg_bytes).decode("utf-8")
        except Exception as e:
            self._log(f"Screenshot failed: {e}", level="ERROR")
            return ""

    async def _check_screenshot_valid(self, page) -> tuple[bool, str]:
        """Check if screenshot is valid (not blank or login page).

        Returns:
            (is_valid, reason) tuple
        """
        try:
            # Check screenshot size
            jpeg_bytes = await page.screenshot(type="jpeg", quality=70)
            size_kb = len(jpeg_bytes) / 1024

            if size_kb < 10:
                return False, f"Screenshot too small: {size_kb:.2f} KB (likely blank page)"

            # Check for login page
            page_text = await page.inner_text("body")
            page_text_lower = page_text.lower()
            if "log in" in page_text_lower or "sign in" in page_text_lower:
                return False, "Detected login page - user not logged in"

            return True, "OK"
        except Exception as e:
            return False, f"Screenshot validation failed: {e}"

    def _parse_json_from_text(self, text: str) -> Dict[str, Any]:
        """Parse JSON from text, handling markdown code blocks and common formats.

        Args:
            text: Text potentially containing JSON

        Returns:
            Parsed dict, or empty dict if parsing fails
        """
        text = (text or "").strip()
        if not text:
            return {}

        # Try to find JSON in markdown code block
        if "```" in text:
            json_match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
            if json_match:
                text = json_match.group(1)

        # Try exact JSON parsing first
        try:
            obj = json.loads(text)
            return obj if isinstance(obj, dict) else {}
        except json.JSONDecodeError:
            pass

        # Fallback: try to find first {...} object
        json_match = re.search(r"(\{[\s\S]*\})", text)
        if json_match:
            try:
                obj = json.loads(json_match.group(1))
                return obj if isinstance(obj, dict) else {}
            except json.JSONDecodeError:
                pass

        return {}

    async def _call_vision_api_direct(self, screenshot_b64: str, prompt: str) -> Dict[str, Any]:
        """Directly call z.ai GLM Vision API to analyze screenshot.

        Args:
            screenshot_b64: Base64 encoded JPEG screenshot
            prompt: Analysis prompt

        Returns:
            Parsed JSON response or error dict
        """
        api_key = os.getenv("ZAI_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN", "")
        if not api_key:
            return {"error": "No ZAI_API_KEY or ANTHROPIC_AUTH_TOKEN found"}

        base_url = (
            os.getenv("ZAI_VISION_BASE_URL")
            or os.getenv("ZAI_BASE_URL_PAAS")
            or "https://api.z.ai/api/paas/v4"
        ).rstrip("/")

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }

        payload = {
            "model": "glm-4.6v-flash",
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{screenshot_b64}"}}
                ]
            }],
            "temperature": 0.1,
            "max_tokens": 2000
        }

        max_retries = 2
        retry_delay = 3

        for attempt in range(max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=60) as client:
                    resp = await client.post(
                        f"{base_url}/chat/completions",
                        headers=headers,
                        json=payload
                    )

                    # Handle retryable errors
                    if resp.status_code in (502, 503, 429):
                        if attempt < max_retries:
                            self._log(f"API returned {resp.status_code}, retrying in {retry_delay}s... (attempt {attempt + 1}/{max_retries + 1})")
                            await asyncio.sleep(retry_delay)
                            continue
                        else:
                            return {"error": f"API returned {resp.status_code} after {max_retries} retries"}

                    resp.raise_for_status()
                    data = resp.json()

                    # Extract content (GLM has reasoning_content + content fields)
                    choice = data.get("choices", [{}])[0].get("message", {})
                    text = choice.get("content", "") or ""
                    reasoning = choice.get("reasoning_content", "") or ""

                    self._log_debug(f"Vision API response (first 200 chars): {(text or reasoning)[:200]}")

                    # Parse JSON from response
                    parsed = self._parse_json_from_text(text or reasoning)
                    if parsed:
                        return parsed
                    else:
                        return {"error": "Failed to parse JSON from vision response", "raw_text": text or reasoning}

            except httpx.TimeoutException:
                if attempt < max_retries:
                    self._log(f"Vision API timeout, retrying... (attempt {attempt + 1}/{max_retries + 1})")
                    await asyncio.sleep(retry_delay)
                else:
                    return {"error": "Vision API timeout after retries"}
            except httpx.HTTPStatusError as e:
                # Non-retryable HTTP errors
                return {"error": f"HTTP error: {e.response.status_code} - {e}"}
            except Exception as e:
                return {"error": f"Vision API error: {e}"}

        return {"error": "Unknown error in vision API call"}

    async def _call_vision_analysis(self, image_b64: str, prompt: str) -> Dict[str, Any]:
        """Call GLM Vision to analyze screenshot with graceful fallback.

        Args:
            image_b64: Base64 encoded screenshot
            prompt: Analysis prompt

        Returns:
            Parsed JSON response or error dict
        """
        if not image_b64:
            return {"error": "No image data provided"}

        self._log_debug(f"Calling vision analysis...")

        # Method 1: Try direct API call (more reliable)
        try:
            result = await self._call_vision_api_direct(image_b64, prompt)
            if "error" not in result:
                return result
            self._log(f"Direct vision API failed: {result.get('error')}", level="WARNING")
        except Exception as e:
            self._log(f"Direct vision API exception: {e}", level="WARNING")

        # Method 2: Try using agent's _call_openai (if available)
        try:
            if hasattr(self.agent, '_call_openai') and getattr(self.agent, 'enabled', False):
                system_prompt = "You are a precise data extraction expert. Extract information from screenshots and return results in JSON format."
                response = await self.agent._call_openai(
                    system=system_prompt,
                    user=f"{prompt}\n\nReturn your answer as valid JSON only.",
                    image_b64=image_b64
                )

                self._log_debug(f"Agent response (first 200 chars): {response[:200]}")

                # Parse JSON from response
                parsed = self._parse_json_from_text(response)
                if parsed:
                    return parsed
                else:
                    return {"error": "Failed to parse JSON from agent response", "raw_response": response}
        except Exception as e:
            self._log(f"Agent vision analysis failed: {e}", level="WARNING")

        return {"error": "All vision analysis methods failed"}

    async def _goto_and_wait(self, page, url: str, wait_seconds: int = 5) -> bool:
        """Navigate to URL and wait for dynamic content to render.

        Args:
            page: Playwright page
            url: URL to navigate to
            wait_seconds: Seconds to wait after navigation

        Returns:
            True if successful, False otherwise
        """
        try:
            self._log(f"Navigating to {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=self.default_timeout * 1000)
            await asyncio.sleep(wait_seconds)
            return True
        except Exception as e:
            self._log(f"Navigation failed: {e}", level="ERROR")
            return False

    async def analytics_snapshot(self, account: str) -> Dict[str, Any]:
        """C1a: Capture analytics snapshot and extract metrics.

        Args:
            account: Twitter handle (e.g., @MyHandle)

        Returns:
            Dict with analytics data and growth metrics
        """
        self._log(f"Starting analytics snapshot for {account}")
        result = {"account": account, "success": False}

        try:
            async with self._get_page() as (browser, page):
                handle = account.lstrip("@")
                analytics_url = f"https://x.com/{handle}/analytics"

                # Navigate and wait for dynamic content
                if not await self._goto_and_wait(page, analytics_url, wait_seconds=5):
                    result["error"] = "Failed to navigate to analytics page"
                    return result

                # Validate screenshot before analysis
                is_valid, validation_msg = await self._check_screenshot_valid(page)
                if not is_valid:
                    result["error"] = validation_msg
                    self._log(f"Screenshot validation failed: {validation_msg}", level="WARNING")
                    return result

                # Screenshot the dashboard
                screenshot_b64 = await self._screenshot_to_base64(page, full_page=False)

                if screenshot_b64:
                    # Extract metrics using Vision
                    prompt = """
                    Extract the following metrics from this Twitter Analytics dashboard:
                    - impressions (total number)
                    - engagements (total number)
                    - followers (current count)
                    - follower_delta (change in followers, positive or negative)
                    - engagement_rate (as decimal, e.g., 0.05 for 5%)
                    - top_tweets: list of top 3 tweets with their engagement metrics

                    Return JSON format:
                    {
                        "impressions": 12345,
                        "engagements": 1234,
                        "followers": 5678,
                        "follower_delta": 100,
                        "engagement_rate": 0.05,
                        "top_tweets": [
                            {"text": "summary of tweet", "impressions": 1000, "engagements": 50}
                        ]
                    }
                    """
                    vision_result = await self._call_vision_analysis(screenshot_b64, prompt)

                    if "error" not in vision_result:
                        # Calculate growth compared to previous snapshot
                        prev_data = self._load_previous_analytics(handle)

                        growth_metrics = {}
                        for key in ["impressions", "engagements", "followers"]:
                            if key in vision_result:
                                prev_val = prev_data.get(key, vision_result[key])
                                delta = vision_result[key] - prev_val
                                growth_metrics[f"{key}_delta"] = delta
                                if prev_val > 0:
                                    growth_metrics[f"{key}_growth_rate"] = delta / prev_val

                        analytics = AnalyticsData(
                            impressions=vision_result.get("impressions", 0),
                            engagements=vision_result.get("engagements", 0),
                            followers=vision_result.get("followers", 0),
                            follower_delta=vision_result.get("follower_delta", 0),
                            engagement_rate=vision_result.get("engagement_rate", 0),
                            top_tweets=vision_result.get("top_tweets", [])
                        )

                        # Save snapshot
                        date_str = datetime.now().strftime("%Y%m%d")
                        snapshot_path = self.base_dir / "analytics" / f"{date_str}-{handle}.json"
                        output = {
                            "timestamp": datetime.now().isoformat(),
                            "account": account,
                            "analytics": asdict(analytics),
                            "growth": growth_metrics
                        }
                        snapshot_path.write_text(json.dumps(output, indent=2))

                        result = {
                            "success": True,
                            "data": output,
                            "snapshot_path": str(snapshot_path)
                        }
                        self._log(f"Analytics snapshot saved to {snapshot_path}")
                    else:
                        result["error"] = vision_result.get("error", "Vision analysis failed")
                        self._log(f"Vision error: {result['error']}", level="ERROR")
                else:
                    result["error"] = "Failed to capture screenshot"

        except Exception as e:
            result["error"] = str(e)
            self._log(f"Analytics snapshot error: {e}", level="ERROR")

        return result

    def _load_previous_analytics(self, handle: str) -> Dict[str, int]:
        """Load previous analytics data for growth calculation."""
        try:
            analytics_dir = self.base_dir / "analytics"
            if not analytics_dir.exists():
                return {}

            # Find most recent snapshot for this handle
            pattern = f"*-{handle}.json"
            files = sorted(analytics_dir.glob(pattern), reverse=True)

            if files:
                prev_data = json.loads(files[0].read_text())
                analytics = prev_data.get("analytics", {})
                return {
                    "impressions": analytics.get("impressions", 0),
                    "engagements": analytics.get("engagements", 0),
                    "followers": analytics.get("followers", 0)
                }
        except Exception as e:
            self._log(f"Failed to load previous analytics: {e}", level="WARNING")

        return {}

    async def competitor_analysis(self) -> Dict[str, Any]:
        """C1b: Analyze competitor profiles and strategies.

        Returns:
            Dict with competitor comparison data
        """
        self._log("Starting competitor analysis")
        result = {"success": False, "competitors": []}

        try:
            # Load competitors list
            try:
                competitors = json.loads(Path(self.accounts_file).read_text())
            except Exception as e:
                result["error"] = f"Failed to load competitors file: {e}"
                return result

            async with self._get_page() as (browser, page):
                competitor_data = []

                for comp in competitors:
                    handle = comp.get("handle", "")
                    category = comp.get("category", "Unknown")
                    self._log(f"Analyzing {handle} ({category})")

                    try:
                        profile_url = f"https://x.com/{handle.lstrip('@')}"

                        # Navigate and wait for dynamic content
                        if not await self._goto_and_wait(page, profile_url, wait_seconds=3):
                            self._log(f"Failed to navigate to {handle}", level="WARNING")
                            continue

                        # Validate screenshot
                        is_valid, validation_msg = await self._check_screenshot_valid(page)
                        if not is_valid:
                            self._log(f"Screenshot validation failed for {handle}: {validation_msg}", level="WARNING")
                            continue

                        # Screenshot
                        screenshot_b64 = await self._screenshot_to_base64(page, full_page=False)

                        if screenshot_b64:
                            prompt = f"""
                            Analyze this Twitter profile for @{handle}:
                            - Extract follower count (as integer)
                            - Estimate posting frequency (e.g., "daily", "weekly", "multiple per day")
                            - Identify content types posted (e.g., "text", "images", "video", "links")
                            - Estimate engagement rate based on visible tweets (decimal)

                            Return JSON format:
                            {{
                                "follower_count": 12345,
                                "posting_frequency": "daily",
                                "content_types": ["text", "images"],
                                "engagement_rate": 0.03
                            }}
                            """
                            vision_result = await self._call_vision_analysis(screenshot_b64, prompt)

                            if "error" not in vision_result:
                                comp_data = CompetitorData(
                                    handle=handle,
                                    category=category,
                                    follower_count=vision_result.get("follower_count", 0),
                                    posting_frequency=vision_result.get("posting_frequency", "unknown"),
                                    content_types=vision_result.get("content_types", []),
                                    engagement_rate=vision_result.get("engagement_rate", 0)
                                )
                                competitor_data.append(asdict(comp_data))
                                self._log(f"Extracted data for {handle}: {vision_result.get('follower_count', 0)} followers")
                            else:
                                self._log(f"Vision failed for {handle}: {vision_result.get('error')}", level="WARNING")

                        # Small delay between requests
                        await asyncio.sleep(1)

                    except Exception as e:
                        self._log(f"Error analyzing {handle}: {e}", level="ERROR")
                        continue

                # Save competitor report
                date_str = datetime.now().strftime("%Y%m%d")
                report_path = self.base_dir / "competitor_reports" / f"{date_str}.json"
                report = {
                    "timestamp": datetime.now().isoformat(),
                    "competitors": competitor_data,
                    "summary": self._generate_competitor_summary(competitor_data)
                }
                report_path.write_text(json.dumps(report, indent=2))

                result = {
                    "success": True,
                    "data": report,
                    "report_path": str(report_path)
                }
                self._log(f"Competitor report saved to {report_path}")

        except Exception as e:
            result["error"] = str(e)
            self._log(f"Competitor analysis error: {e}", level="ERROR")

        return result

    def _generate_competitor_summary(self, competitors: List[Dict]) -> Dict[str, Any]:
        """Generate summary insights from competitor data."""
        if not competitors:
            return {}

        avg_followers = sum(c.get("follower_count", 0) for c in competitors) / len(competitors)
        avg_engagement = sum(c.get("engagement_rate", 0) for c in competitors) / len(competitors)

        # Count content types
        content_type_counts = {}
        for c in competitors:
            for ct in c.get("content_types", []):
                content_type_counts[ct] = content_type_counts.get(ct, 0) + 1

        return {
            "total_competitors": len(competitors),
            "average_followers": avg_followers,
            "average_engagement_rate": avg_engagement,
            "popular_content_types": sorted(content_type_counts.items(), key=lambda x: x[1], reverse=True)
        }

    async def trend_detection(self) -> Dict[str, Any]:
        """C1c: Detect trending topics relevant to your niche.

        Returns:
            Dict with detected trends
        """
        self._log("Starting trend detection")
        result = {"success": False, "trends": []}

        try:
            async with self._get_page() as (browser, page):
                explore_url = "https://x.com/explore"

                # Navigate and wait for dynamic content
                if not await self._goto_and_wait(page, explore_url, wait_seconds=5):
                    result["error"] = "Failed to navigate to explore page"
                    return result

                # Validate screenshot
                is_valid, validation_msg = await self._check_screenshot_valid(page)
                if not is_valid:
                    result["error"] = validation_msg
                    self._log(f"Screenshot validation failed: {validation_msg}", level="WARNING")
                    return result

                # Screenshot trending section
                screenshot_b64 = await self._screenshot_to_base64(page, full_page=False)

                if screenshot_b64:
                    # Define relevant keywords
                    keywords = ["AI", "DePIN", "crypto", "wearable", "glasses", "hardware wallet", "agent"]

                    prompt = f"""
                    Extract trending topics from this Twitter Explore page.
                    For each trending topic, provide:
                    - topic name
                    - description if available

                    Then check if any topic is related to these keywords: {', '.join(keywords)}
                    Mark relevance as 1.0 if directly matching, 0.5 if somewhat related, 0.0 otherwise.

                    Return JSON format:
                    {{
                        "topics": [
                            {{
                                "topic": "trending topic name",
                                "description": "brief description",
                                "relevance_score": 0.8,
                                "reason": "matches keyword AI"
                            }}
                        ]
                    }}
                    """
                    vision_result = await self._call_vision_analysis(screenshot_b64, prompt)

                    if "error" not in vision_result:
                        # Filter for relevant trends only
                        all_trends = vision_result.get("topics", [])
                        relevant_trends = [
                            TrendData(
                                topic=t["topic"],
                                relevance_score=t.get("relevance_score", 0),
                                reason=t.get("reason", "")
                            )
                            for t in all_trends
                            if t.get("relevance_score", 0) > 0
                        ]

                        # Save trends report
                        date_str = datetime.now().strftime("%Y%m%d")
                        trends_path = self.base_dir / "trends" / f"{date_str}.json"
                        report = {
                            "timestamp": datetime.now().isoformat(),
                            "all_topics": all_trends,
                            "relevant_trends": [asdict(t) for t in relevant_trends],
                            "total_trends": len(all_trends),
                            "relevant_count": len(relevant_trends)
                        }
                        trends_path.write_text(json.dumps(report, indent=2))

                        result = {
                            "success": True,
                            "data": report,
                            "trends_path": str(trends_path),
                            "relevant_count": len(relevant_trends)
                        }
                        self._log(f"Found {len(relevant_trends)} relevant trends out of {len(all_trends)} total")
                    else:
                        result["error"] = vision_result.get("error", "Vision analysis failed")
                else:
                    result["error"] = "Failed to capture screenshot"

        except Exception as e:
            result["error"] = str(e)
            self._log(f"Trend detection error: {e}", level="ERROR")

        return result

    async def content_performance(self, account: str, days: int = 7) -> Dict[str, Any]:
        """C1d: Analyze recent tweet performance.

        Args:
            account: Twitter handle (e.g., @MyHandle)
            days: Number of days to analyze (default: 7)

        Returns:
            Dict with content performance analysis
        """
        self._log(f"Starting content performance analysis for {account}")
        result = {"success": False}

        try:
            async with self._get_page() as (browser, page):
                handle = account.lstrip("@")
                profile_url = f"https://x.com/{handle}"

                # Navigate and wait for dynamic content
                if not await self._goto_and_wait(page, profile_url, wait_seconds=3):
                    result["error"] = "Failed to navigate to profile page"
                    return result

                # Validate screenshot
                is_valid, validation_msg = await self._check_screenshot_valid(page)
                if not is_valid:
                    result["error"] = validation_msg
                    self._log(f"Screenshot validation failed: {validation_msg}", level="WARNING")
                    return result

                # Scroll to capture recent tweets
                scroll_count = 0
                max_scrolls = 5
                tweet_performances = []

                while scroll_count < max_scrolls:
                    # Screenshot current view
                    screenshot_b64 = await self._screenshot_to_base64(page, full_page=False)

                    if screenshot_b64:
                        prompt = """
                        Extract performance data for visible tweets:
                        - Extract all visible tweets with their metrics
                        - For each tweet: summary text, likes, retweets, replies, views, and whether it has media

                        Return JSON format:
                        {
                            "tweets": [
                                {
                                    "summary": "brief text summary",
                                    "likes": 100,
                                    "retweets": 10,
                                    "replies": 5,
                                    "views": 1000,
                                    "has_media": true
                                }
                            ]
                        }
                        """
                        vision_result = await self._call_vision_analysis(screenshot_b64, prompt)

                        if "error" not in vision_result:
                            for t in vision_result.get("tweets", []):
                                try:
                                    perf = TweetPerformance(
                                        summary=str(t.get("summary", "")),
                                        likes=int(t.get("likes", 0) or 0),
                                        retweets=int(t.get("retweets", 0) or 0),
                                        replies=int(t.get("replies", 0) or 0),
                                        views=int(t.get("views", 0) or 0),
                                        has_media=bool(t.get("has_media", False))
                                    )
                                    # Avoid duplicates by checking summary
                                    if not any(existing.summary == perf.summary for existing in tweet_performances):
                                        tweet_performances.append(perf)
                                except Exception:
                                    continue

                    # Scroll down
                    await page.evaluate("window.scrollBy(0, window.innerHeight * 0.8)")
                    await asyncio.sleep(2)
                    scroll_count += 1

                # Generate insights
                if tweet_performances:
                    # Calculate performance by content type
                    media_tweets = [t for t in tweet_performances if t.has_media]
                    text_tweets = [t for t in tweet_performances if not t.has_media]

                    avg_engagement_media = (
                        sum(t.engagement_rate() for t in media_tweets) / len(media_tweets)
                        if media_tweets else 0
                    )
                    avg_engagement_text = (
                        sum(t.engagement_rate() for t in text_tweets) / len(text_tweets)
                        if text_tweets else 0
                    )

                    # Top performing tweets
                    top_tweets = sorted(tweet_performances, key=lambda t: t.total_engagement(), reverse=True)[:5]

                    # Topic distribution (simple keyword based)
                    topic_distribution = {"AI": 0, "DePIN": 0, "crypto": 0, "product": 0, "other": 0}
                    for t in tweet_performances:
                        summary_lower = t.summary.lower()
                        if "ai" in summary_lower or "artificial" in summary_lower:
                            topic_distribution["AI"] += 1
                        elif "depin" in summary_lower or "network" in summary_lower:
                            topic_distribution["DePIN"] += 1
                        elif "crypto" in summary_lower or "token" in summary_lower or "nft" in summary_lower:
                            topic_distribution["crypto"] += 1
                        elif "product" in summary_lower or "launch" in summary_lower or "feature" in summary_lower:
                            topic_distribution["product"] += 1
                        else:
                            topic_distribution["other"] += 1

                    media_insight = "Media performs better" if avg_engagement_media > avg_engagement_text else "Text performs better"
                    if abs(avg_engagement_media - avg_engagement_text) < 0.01:
                        media_insight = "Similar performance"

                    top_types = ["high engagement", "media-rich", "educational"]

                    perf_data = ContentPerformanceData(
                        handle=account,
                        tweets=[asdict(t) for t in tweet_performances],
                        top_performing_types=top_types,
                        media_vs_text_insights=media_insight,
                        topic_distribution=topic_distribution
                    )

                    # Save performance report
                    date_str = datetime.now().strftime("%Y%m%d")
                    perf_path = self.base_dir / "performance" / f"{date_str}-{handle}.json"
                    report = {
                        "timestamp": datetime.now().isoformat(),
                        "account": account,
                        "performance": asdict(perf_data)
                    }
                    perf_path.write_text(json.dumps(report, indent=2))

                    result = {
                        "success": True,
                        "data": report,
                        "performance_path": str(perf_path),
                        "tweets_analyzed": len(tweet_performances)
                    }
                    self._log(f"Analyzed {len(tweet_performances)} tweets")
                else:
                    result["error"] = "No tweets analyzed"

        except Exception as e:
            result["error"] = str(e)
            self._log(f"Content performance analysis error: {e}", level="ERROR")

        return result

    async def generate_daily_report(self, account: str) -> Dict[str, Any]:
        """D1: Generate comprehensive daily marketing report.

        Args:
            account: Twitter handle (e.g., @MyHandle)

        Returns:
            Dict with generated report
        """
        self._log(f"Generating daily report for {account}")
        result = {"success": False}

        try:
            date_str = datetime.now().strftime("%Y%m%d")
            handle = account.lstrip("@")

            # Load all available data for the day
            analytics_data = None
            competitors_data = None
            trends_data = None
            performance_data = None

            # Load analytics
            analytics_path = self.base_dir / "analytics" / f"{date_str}-{handle}.json"
            if analytics_path.exists():
                analytics_data = json.loads(analytics_path.read_text())

            # Load competitors
            competitors_path = self.base_dir / "competitor_reports" / f"{date_str}.json"
            if competitors_path.exists():
                competitors_data = json.loads(competitors_path.read_text())

            # Load trends
            trends_path = self.base_dir / "trends" / f"{date_str}.json"
            if trends_path.exists():
                trends_data = json.loads(trends_path.read_text())

            # Load performance
            perf_path = self.base_dir / "performance" / f"{date_str}-{handle}.json"
            if perf_path.exists():
                performance_data = json.loads(perf_path.read_text())

            # Generate markdown report
            report_lines = [
                f"# Twitter Marketing Daily Report - {datetime.now().strftime('%Y-%m-%d')}",
                f"Account: {account}",
                f"",
                "---",
                f"",
            ]

            # Analytics Section
            if analytics_data:
                report_lines.extend([
                    "## 1. Analytics Overview",
                    f"",
                ])

                analytics = analytics_data.get("analytics", {})
                growth = analytics_data.get("growth", {})

                report_lines.extend([
                    f"- **Impressions**: {analytics.get('impressions', 0):,}",
                    f"- **Engagements**: {analytics.get('engagements', 0):,}",
                    f"- **Followers**: {analytics.get('followers', 0):,} ({analytics.get('follower_delta', 0):+d})",
                    f"- **Engagement Rate**: {analytics.get('engagement_rate', 0):.2%}",
                    f"",
                ])

                if growth:
                    report_lines.append("**Growth vs Previous Period:**")
                    report_lines.append("")
                    for key, val in growth.items():
                        if "delta" in key:
                            report_lines.append(f"- {key}: {val:,}")
                        elif "rate" in key:
                            report_lines.append(f"- {key}: {val:.2%}")
                    report_lines.append("")

            # Content Performance Section
            if performance_data:
                perf = performance_data.get("performance", {})
                tweets = perf.get("tweets", [])

                report_lines.extend([
                    "## 2. Content Performance",
                    f"",
                    f"- **Tweets Analyzed**: {len(tweets)}",
                    f"- **Media vs Text**: {perf.get('media_vs_text_insights', 'N/A')}",
                    f"",
                ])

                if perf.get("top_performing_types"):
                    report_lines.append("**Top Performing Content Types:**")
                    for ct in perf.get("top_performing_types", []):
                        report_lines.append(f"- {ct}")
                    report_lines.append("")

                if perf.get("topic_distribution"):
                    report_lines.append("**Topic Distribution:**")
                    for topic, count in perf.get("topic_distribution", {}).items():
                        report_lines.append(f"- {topic}: {count} tweets")
                    report_lines.append("")

                # Top tweets
                if tweets:
                    report_lines.append("**Top Performing Tweets:**")
                    sorted_tweets = sorted(tweets, key=lambda t: t.get("likes", 0) + t.get("retweets", 0), reverse=True)[:3]
                    for i, t in enumerate(sorted_tweets, 1):
                        report_lines.extend([
                            f"",
                            f"{i}. {t.get('summary', 'N/A')[:100]}...",
                            f"   - Likes: {t.get('likes', 0)} | Retweets: {t.get('retweets', 0)} | Views: {t.get('views', 0)}",
                        ])
                    report_lines.append("")

            # Competitor Section
            if competitors_data:
                report_lines.extend([
                    "## 3. Competitor Analysis",
                    f"",
                ])

                for comp in competitors_data.get("competitors", [])[:3]:
                    report_lines.extend([
                        f"- **{comp.get('handle', 'N/A')}** ({comp.get('category', 'Unknown')})",
                        f"  - Followers: {comp.get('follower_count', 0):,}",
                        f"  - Posting: {comp.get('posting_frequency', 'unknown')}",
                        f"  - Engagement Rate: {comp.get('engagement_rate', 0):.2%}",
                        f"",
                    ])

                summary = competitors_data.get("summary", {})
                if summary:
                    report_lines.append("**Summary:**")
                    report_lines.extend([
                        f"- Total Competitors: {summary.get('total_competitors', 0)}",
                        f"- Avg Followers: {summary.get('average_followers', 0):,.0f}",
                        f"- Avg Engagement: {summary.get('average_engagement_rate', 0):.2%}",
                        f"",
                    ])

            # Trends Section
            if trends_data:
                relevant = trends_data.get("relevant_trends", [])
                report_lines.extend([
                    "## 4. Trending Topics",
                    f"",
                    f"- Total Trends Found: {trends_data.get('total_trends', 0)}",
                    f"- Relevant Trends: {trends_data.get('relevant_count', 0)}",
                    f"",
                ])

                if relevant:
                    report_lines.extend([
                        "**Relevant Trends:**",
                        f"",
                    ])
                    for t in relevant[:5]:
                        report_lines.extend([
                            f"- **{t.get('topic', 'N/A')}** (Relevance: {t.get('relevance_score', 0):.2f})",
                            f"  - {t.get('reason', 'N/A')}",
                            f"",
                        ])

            # Strategy Recommendations
            report_lines.extend([
                "## 5. Tomorrow's Strategy",
                f"",
                "**Recommendations:**",
                f"",
            ])

            # Generate data-driven recommendations
            recommendations = []

            if performance_data:
                perf = performance_data.get("performance", {})
                if perf.get("media_vs_text_insights", "") == "Media performs better":
                    recommendations.append("- Continue using media-rich content (images/videos)")
                else:
                    recommendations.append("- Experiment with more media content to boost engagement")

                # Topic-based recommendations
                topic_dist = perf.get("topic_distribution", {})
                if topic_dist:
                    top_topic = max(topic_dist.items(), key=lambda x: x[1])
                    recommendations.append(f"- Focus more on '{top_topic[0]}' content (highest performing)")

            if trends_data and trends_data.get("relevant_count", 0) > 0:
                relevant_trends = trends_data.get("relevant_trends", [])
                trend_names = [t.get("topic", "") for t in relevant_trends[:3]]
                if trend_names:
                    recommendations.append(f"- Engage with trending topics: {', '.join(trend_names)}")

            if analytics_data:
                growth = analytics_data.get("growth", {})
                if growth.get("followers_delta", 0) < 0:
                    recommendations.append("- Review content strategy: follower decline detected")
                elif growth.get("followers_delta", 0) > 0:
                    recommendations.append("- Double down on current strategy: positive follower growth")

                if analytics_data.get("analytics", {}).get("engagement_rate", 0) < 0.02:
                    recommendations.append("- Try interactive content (polls, questions) to boost engagement")

            # If no data-driven recommendations, add generic ones
            if not recommendations:
                recommendations.extend([
                    "- Post consistently during peak hours (9-11 AM, 6-8 PM)",
                    "- Engage with followers to boost interaction rates",
                    "- Use relevant hashtags and trending topics"
                ])

            report_lines.extend(recommendations)
            report_lines.extend([
                f"",
                "---",
                f"",
                f"*Report generated at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*",
            ])

            # Save markdown report
            report_md = "\n".join(report_lines)
            report_path = self.base_dir / "daily_reports" / f"{date_str}.md"
            report_path.write_text(report_md)

            result = {
                "success": True,
                "report_path": str(report_path),
                "sections": {
                    "analytics": analytics_data is not None,
                    "competitors": competitors_data is not None,
                    "trends": trends_data is not None,
                    "performance": performance_data is not None,
                }
            }
            self._log(f"Daily report saved to {report_path}")

        except Exception as e:
            result["error"] = str(e)
            self._log(f"Daily report generation error: {e}", level="ERROR")

        return result


# Helper methods for TweetPerformance
def engagement_rate(self: TweetPerformance) -> float:
    """Calculate engagement rate (engagements / views)."""
    views = self.views if self.views > 0 else 1
    return (self.likes + self.retweets + self.replies) / views


def total_engagement(self: TweetPerformance) -> int:
    """Calculate total engagement."""
    return self.likes + self.retweets + self.replies


# Monkey patch the methods onto TweetPerformance
TweetPerformance.engagement_rate = engagement_rate
TweetPerformance.total_engagement = total_engagement


async def main():
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="Twitter Marketing Data Analyzer")
    parser.add_argument(
        "--action",
        required=True,
        choices=["snapshot", "competitors", "trends", "performance", "daily"],
        help="Action to perform"
    )
    parser.add_argument(
        "--account",
        help="Twitter handle (required for snapshot, performance, daily)"
    )
    parser.add_argument(
        "--cdp-endpoint",
        default="http://127.0.0.1:9222",
        help="Chrome CDP endpoint (default: http://127.0.0.1:9222)"
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Number of days to analyze for performance (default: 7)"
    )
    parser.add_argument(
        "--accounts-file",
        help="Path to competitors.json file"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging"
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Default timeout in seconds (default: 30)"
    )

    args = parser.parse_args()

    # Validate required arguments
    if args.action in ["snapshot", "performance", "daily"] and not args.account:
        parser.error(f"--account is required for action '{args.action}'")

    # Create analyzer
    analyzer = MarketingAnalyzer(
        cdp_endpoint=args.cdp_endpoint,
        accounts_file=args.accounts_file,
        debug=args.debug,
        timeout=args.timeout
    )

    # Execute action
    result = None
    if args.action == "snapshot":
        result = await analyzer.analytics_snapshot(args.account)
    elif args.action == "competitors":
        result = await analyzer.competitor_analysis()
    elif args.action == "trends":
        result = await analyzer.trend_detection()
    elif args.action == "performance":
        result = await analyzer.content_performance(args.account, args.days)
    elif args.action == "daily":
        result = await analyzer.generate_daily_report(args.account)

    # Output result
    print("\n" + "=" * 60)
    if result.get("success"):
        print("SUCCESS")
        for key, value in result.items():
            if key != "success":
                print(f"{key}: {value}")
    else:
        print("FAILED")
        print(f"Error: {result.get('error', 'Unknown error')}")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
