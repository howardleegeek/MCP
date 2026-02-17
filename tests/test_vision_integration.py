"""
Integration tests for vision-related functions in twitter_poster.py, engagement_farmer.py, and marketing_analyzer.py.

This module tests the following functionality:
A. twitter_poster.py: _vision_pre_check, _check_image_quality, _vision_post_verify
B. engagement_farmer.py: _vision_analyze_tweet, _verify_reply_posted, _check_persona_consistency
C. marketing_analyzer.py: MarketingAnalyzer class methods

All external dependencies (CDP, Vision API, file system) are mocked.
"""

import asyncio
import base64
import json
import os
import pytest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Any
from unittest.mock import AsyncMock, MagicMock, patch, call
import sys

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from twitter_poster import TwitterPoster
from engagement_farmer import (
    _vision_analyze_tweet,
    _verify_reply_posted,
    _check_persona_consistency,
    TWEET_ANALYSIS_CACHE_DIR,
    _get_tweet_cache_path,
    _is_cache_valid,
    _norm_handle,
    PERSONAS_NORM,
)
from marketing_analyzer import MarketingAnalyzer


# =============================================================================
# A. twitter_poster.py Tests
# =============================================================================


class TestVisionPreCheck:
    """Tests for _vision_pre_check function."""

    @pytest.mark.asyncio
    async def test_vision_pre_check_ok(self):
        """Test successful pre-check: mock screenshot + agent returns OK."""
        # Setup
        mock_page = AsyncMock()
        mock_page.locator = MagicMock()
        mock_dialog = MagicMock()
        mock_dialog.count = AsyncMock(return_value=1)
        mock_page.locator.return_value = mock_dialog
        mock_page.screenshot = AsyncMock(return_value=b"fake_screenshot")

        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(return_value=json.dumps({
            "ok": True,
            "issues": [],
            "has_text": True,
            "has_image_preview": False,
            "text_preview": "Test tweet content...",
            "empty_compose": False,
            "identity_handle": "@testhandle"
        }))

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute
        result = await poster._vision_pre_check(
            page=mock_page,
            text="Test tweet content that is longer than 50 characters to test preview",
            expected_handle="@testhandle",
            agent=mock_agent
        )

        # Verify
        assert result["ok"] is True
        assert len(result["issues"]) == 0
        assert result["severity"] == "none"
        mock_page.screenshot.assert_called_once_with(type="jpeg", quality=70)
        mock_agent._call_openai.assert_called_once()

    @pytest.mark.asyncio
    async def test_vision_pre_check_empty_content(self):
        """Test pre-check detects empty compose: mock agent detects empty content."""
        # Setup
        mock_page = AsyncMock()
        mock_page.locator = MagicMock()
        mock_dialog = MagicMock()
        mock_dialog.count = AsyncMock(return_value=1)
        mock_page.locator.return_value = mock_dialog
        mock_page.screenshot = AsyncMock(return_value=b"fake_screenshot")

        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(return_value=json.dumps({
            "ok": False,
            "issues": ["Empty text area"],
            "has_text": False,
            "empty_compose": True,
            "identity_handle": "@testhandle"
        }))

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute
        result = await poster._vision_pre_check(
            page=mock_page,
            text="Test content",
            expected_handle="@testhandle",
            agent=mock_agent
        )

        # Verify - should detect empty compose
        assert result["ok"] is False
        assert result["severity"] == "critical"
        assert any("empty" in issue.lower() for issue in result["issues"])

    @pytest.mark.asyncio
    async def test_vision_pre_check_timeout(self):
        """Test pre-check graceful fallback when agent times out."""
        # Setup
        mock_page = AsyncMock()
        mock_page.locator = MagicMock()
        mock_dialog = MagicMock()
        mock_dialog.count = AsyncMock(return_value=1)
        mock_page.locator.return_value = mock_dialog
        mock_page.screenshot = AsyncMock(return_value=b"fake_screenshot")

        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(side_effect=asyncio.TimeoutError())

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute
        result = await poster._vision_pre_check(
            page=mock_page,
            text="Test content",
            expected_handle="@testhandle",
            agent=mock_agent
        )

        # Verify - graceful fallback
        assert result["ok"] is False
        assert result["severity"] == "warning"
        assert any("timed out" in issue.lower() or "failed" in issue.lower()
                   for issue in result["issues"])

    @pytest.mark.asyncio
    async def test_vision_pre_check_skip(self):
        """Test pre-check skips when skip=True or agent disabled."""
        # Setup
        mock_page = AsyncMock()
        mock_agent = MagicMock()
        mock_agent.enabled = False

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute with skip=True
        result = await poster._vision_pre_check(
            page=mock_page,
            text="Test content",
            expected_handle="@testhandle",
            agent=mock_agent,
            skip=True
        )

        # Verify
        assert result["ok"] is True
        assert result["severity"] == "none"
        # Should not call screenshot
        assert not mock_page.screenshot.called


class TestCheckImageQuality:
    """Tests for _check_image_quality function."""

    @pytest.mark.asyncio
    async def test_check_image_quality_good(self, tmp_path):
        """Test image quality check for good quality image: score > 0.5."""
        # Create a test image file
        test_image = tmp_path / "test_image.jpg"
        test_image.write_bytes(b"fake_jpg_data")

        # Setup
        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(return_value=json.dumps({
            "quality_score": 0.85,
            "issues": [],
            "recommendation": "Image looks great",
            "blurred": False,
            "too_dark": False,
            "too_bright": False,
            "text_readable": True,
            "safe_area_16_9": True,
            "safe_area_1_1": True
        }))

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Mock PIL to avoid import issues
        with patch.dict(sys.modules, {'PIL': MagicMock(), 'PIL.Image': MagicMock()}):
            # Execute
            result = await poster._check_image_quality(
                image_path=str(test_image),
                agent=mock_agent
            )

        # Verify
        assert result["quality_score"] > 0.5
        assert result["quality_score"] == 0.85
        assert len(result["issues"]) == 0

    @pytest.mark.asyncio
    async def test_check_image_quality_bad(self, tmp_path):
        """Test image quality check for blurry image: score < 0.2."""
        # Create a test image file
        test_image = tmp_path / "blurry_image.jpg"
        test_image.write_bytes(b"fake_blurry_data")

        # Setup
        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(return_value=json.dumps({
            "quality_score": 0.15,
            "issues": ["Image appears blurry", "Low contrast"],
            "recommendation": "Retake photo with better lighting",
            "blurred": True,
            "too_dark": False,
            "too_bright": False,
            "text_readable": False,
            "safe_area_16_9": False,
            "safe_area_1_1": False
        }))

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Mock PIL to avoid import issues
        with patch.dict(sys.modules, {'PIL': MagicMock(), 'PIL.Image': MagicMock()}):
            # Execute
            result = await poster._check_image_quality(
                image_path=str(test_image),
                agent=mock_agent
            )

        # Verify - should penalize for blur (score further reduced)
        assert result["quality_score"] < 0.2
        assert len(result["issues"]) > 0

    @pytest.mark.asyncio
    async def test_check_image_quality_file_not_found(self, tmp_path):
        """Test image quality check when file doesn't exist."""
        # Setup
        non_existent = tmp_path / "does_not_exist.jpg"
        mock_agent = MagicMock()
        mock_agent.enabled = True

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute
        result = await poster._check_image_quality(
            image_path=str(non_existent),
            agent=mock_agent
        )

        # Verify
        assert result["quality_score"] == 0.0
        assert any("not found" in issue.lower() for issue in result["issues"])

    @pytest.mark.asyncio
    async def test_check_image_quality_skip(self, tmp_path):
        """Test image quality check skips when skip=True."""
        # Create a test image
        test_image = tmp_path / "test.jpg"
        test_image.write_bytes(b"data")

        mock_agent = MagicMock()
        mock_agent.enabled = False

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute
        result = await poster._check_image_quality(
            image_path=str(test_image),
            agent=mock_agent,
            skip=True
        )

        # Verify - should return default values
        assert result["quality_score"] == 0.5


class TestVisionPostVerify:
    """Tests for _vision_post_verify function."""

    @pytest.mark.asyncio
    async def test_vision_post_verify_ok(self):
        """Test post-verify detects visible tweet: verified=True."""
        # Setup
        mock_page = AsyncMock()
        mock_page.screenshot = AsyncMock(return_value=b"screenshot_bytes")

        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(return_value=json.dumps({
            "verified": True,
            "visible": True,
            "flagged": False,
            "folded": False,
            "handles_visible": ["@testhandle"],
            "text_preview": "Expected tweet text..."
        }))

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute
        result = await poster._vision_post_verify(
            page=mock_page,
            expected_text="Expected tweet text that we just posted...",
            expected_handle="@testhandle",
            agent=mock_agent
        )

        # Verify
        assert result["verified"] is True
        assert result["visible"] is True
        assert result["flagged"] is False
        assert result["folded"] is False

    @pytest.mark.asyncio
    async def test_vision_post_verify_flagged(self):
        """Test post-verify detects flagged tweet: flagged=True."""
        # Setup
        mock_page = AsyncMock()
        mock_page.screenshot = AsyncMock(return_value=b"screenshot_bytes")

        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(return_value=json.dumps({
            "verified": False,
            "visible": False,
            "flagged": True,
            "folded": False,
            "handles_visible": ["@testhandle"],
            "text_preview": ""
        }))

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute
        result = await poster._vision_post_verify(
            page=mock_page,
            expected_text="Tweet text",
            expected_handle="@testhandle",
            agent=mock_agent
        )

        # Verify
        assert result["flagged"] is True
        assert result["verified"] is False

    @pytest.mark.asyncio
    async def test_vision_post_verify_folded(self):
        """Test post-verify detects collapsed tweet: folded=True."""
        # Setup
        mock_page = AsyncMock()
        mock_page.screenshot = AsyncMock(return_value=b"screenshot_bytes")

        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(return_value=json.dumps({
            "verified": True,
            "visible": False,
            "flagged": False,
            "folded": True,
            "handles_visible": ["@testhandle"],
            "text_preview": "Tweet text..."
        }))

        poster = TwitterPoster(cdp_endpoint="http://fake:9222")

        # Execute
        result = await poster._vision_post_verify(
            page=mock_page,
            expected_text="Tweet text",
            expected_handle="@testhandle",
            agent=mock_agent
        )

        # Verify
        assert result["folded"] is True
        assert result["visible"] is False


# =============================================================================
# B. engagement_farmer.py Tests
# =============================================================================


class TestVisionAnalyzeTweet:
    """Tests for _vision_analyze_tweet function."""

    @pytest.mark.asyncio
    async def test_vision_analyze_tweet_with_media(self):
        """Test vision analysis of tweet with media: has_media=True, media_description non-empty."""
        # Setup
        mock_page = AsyncMock()
        mock_page.goto = AsyncMock()
        mock_page.wait_for_timeout = AsyncMock()
        mock_page.screenshot = AsyncMock(return_value=b"tweet_screenshot")

        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock(return_value=json.dumps({
            "has_media": True,
            "media_description": "A screenshot of code showing an AI agent implementation",
            "likes": 542,
            "retweets": 89,
            "replies": 23,
            "author_handle": "@techbro",
            "author_followers": 15200,
            "author_bio": "Building AI agents"
        }))

        # Use a temp cache dir
        with patch('engagement_farmer.TWEET_ANALYSIS_CACHE_DIR', '/tmp/test_cache'):
            cache_dir = Path('/tmp/test_cache')
            cache_dir.mkdir(parents=True, exist_ok=True)

            try:
                # Execute
                result = await _vision_analyze_tweet(
                    page=mock_page,
                    tweet_id="123456789",
                    agent=mock_agent
                )

                # Verify
                assert result is not None
                assert result["has_media"] is True
                assert len(result["media_description"]) > 0
                assert result["engagement_level"] in ["high", "medium", "low"]
                assert "media_description" in result
                assert result["author_profile"]["handle"] == "@techbro"
                assert result["likes"] == 542

            finally:
                # Cleanup
                import shutil
                if cache_dir.exists():
                    shutil.rmtree(cache_dir)

    @pytest.mark.asyncio
    async def test_vision_analyze_tweet_cache(self):
        """Test second call to same tweet_id uses cache without API call."""
        # Setup cache file
        cache_data = {
            "has_media": False,
            "media_description": "",
            "engagement_level": "high",
            "author_profile": {
                "handle": "@cacheduser",
                "followers": 1000,
                "bio": "Cached user"
            },
            "full_context": "cached context",
            "likes": 100,
            "retweets": 20,
            "replies": 5,
            "timestamp": datetime.now().isoformat()
        }

        mock_page = AsyncMock()
        mock_agent = MagicMock()
        mock_agent.enabled = True
        mock_agent._call_openai = AsyncMock()  # Should not be called

        # Use temp cache dir and pre-populate cache
        with patch('engagement_farmer.TWEET_ANALYSIS_CACHE_DIR', '/tmp/test_cache2'):
            cache_dir = Path('/tmp/test_cache2')
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file = cache_dir / "123456789.json"

            try:
                # Write cached data
                cache_file.write_text(json.dumps(cache_data))

                # Execute
                result = await _vision_analyze_tweet(
                    page=mock_page,
                    tweet_id="123456789",
                    agent=mock_agent
                )

                # Verify
                assert result is not None
                assert result["has_media"] is False
                assert result["author_profile"]["handle"] == "@cacheduser"
                # Should NOT call API
                mock_agent._call_openai.assert_not_called()

            finally:
                # Cleanup
                import shutil
                if cache_dir.exists():
                    shutil.rmtree(cache_dir)

    @pytest.mark.asyncio
    async def test_vision_analyze_tweet_no_agent(self):
        """Test vision analysis returns None when agent is disabled."""
        mock_page = AsyncMock()
        mock_agent = MagicMock()
        mock_agent.enabled = False

        # Execute
        result = await _vision_analyze_tweet(
            page=mock_page,
            tweet_id="123456789",
            agent=mock_agent
        )

        # Verify
        assert result is None


class TestVerifyReplyPosted:
    """Tests for _verify_reply_posted function."""

    @pytest.mark.asyncio
    async def test_verify_reply_posted_success(self):
        """Test reply verification: DOM check finds text → success=True."""
        # Setup
        mock_page = AsyncMock()
        mock_page.wait_for_timeout = AsyncMock()
        mock_page.screenshot = AsyncMock(return_value=b"screenshot")

        # DOM-based verification succeeds
        mock_page.evaluate = AsyncMock(return_value={
            "text_found": True,
            "has_show_replies": False,
            "reply_elements_count": 1
        })

        mock_agent = MagicMock()
        mock_agent.enabled = True

        # Execute
        result = await _verify_reply_posted(
            page=mock_page,
            reply_text="This is a test reply",
            agent=mock_agent
        )

        # Verify
        assert result["success"] is True
        assert result["visible"] is True
        assert result["folded"] is False

    @pytest.mark.asyncio
    async def test_verify_reply_folded(self):
        """Test reply verification detects folded reply: folded=True."""
        # Setup
        mock_page = AsyncMock()
        mock_page.wait_for_timeout = AsyncMock()
        mock_page.screenshot = AsyncMock(return_value=b"screenshot")

        # DOM check finds text but it's folded
        mock_page.evaluate = AsyncMock(return_value={
            "text_found": True,
            "has_show_replies": True,
            "reply_elements_count": 5
        })

        mock_agent = MagicMock()
        mock_agent.enabled = True

        # Execute
        result = await _verify_reply_posted(
            page=mock_page,
            reply_text="This is a test reply",
            agent=mock_agent
        )

        # Verify
        assert result["success"] is True
        assert result["visible"] is False
        assert result["folded"] is True


class TestCheckPersonaConsistency:
    """Tests for _check_persona_consistency function."""

    @pytest.mark.asyncio
    async def test_persona_consistency_ok(self, monkeypatch):
        """Test persona consistency check: consistent=True, diversity_score > 0.5."""
        # Setup: Mock API response
        mock_response = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "consistent": True,
                        "tone_match": 0.9,
                        "authenticity": 0.85,
                        "diversity_score": 0.75,
                        "suggestions": ["Good tone", "Consider shorter"]
                    })
                }
            }]
        }

        mock_httpx_client = AsyncMock()
        mock_post = AsyncMock()
        mock_post.json.return_value = mock_response
        mock_post.raise_for_status = MagicMock()
        mock_httpx_client.post.return_value = mock_post
        mock_httpx_client.__aenter__ = AsyncMock(return_value=mock_httpx_client)
        mock_httpx_client.__aexit__ = AsyncMock()

        # Set environment variable
        monkeypatch.setenv("ZAI_API_KEY", "fake_test_key")

        with patch('httpx.AsyncClient', return_value=mock_httpx_client):
            # Execute
            result = await _check_persona_consistency(
                reply_text="Great point about AI agents!",
                account_handle="@ClawGlasses",
                recent_replies=[
                    "AI agents are the future",
                    "Agreed on this",
                ]
            )

        # Verify
        assert result["consistent"] is True
        assert result["diversity_score"] > 0.5
        assert result["diversity_score"] == 0.75
        assert len(result["suggestions"]) > 0

    @pytest.mark.asyncio
    async def test_persona_consistency_repetitive(self, monkeypatch):
        """Test persona consistency detects repetitive patterns: diversity_score < 0.3."""
        # Setup: Mock API response with low diversity
        mock_response = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "consistent": True,
                        "tone_match": 0.95,
                        "authenticity": 0.7,
                        "diversity_score": 0.2,
                        "suggestions": ["Reply is too similar to previous ones", "Vary your language"]
                    })
                }
            }]
        }

        mock_httpx_client = AsyncMock()
        mock_post = AsyncMock()
        mock_post.json.return_value = mock_response
        mock_post.raise_for_status = MagicMock()
        mock_httpx_client.post.return_value = mock_post
        mock_httpx_client.__aenter__ = AsyncMock(return_value=mock_httpx_client)
        mock_httpx_client.__aexit__ = AsyncMock()

        # Set environment variable
        monkeypatch.setenv("ZAI_API_KEY", "fake_test_key")

        with patch('httpx.AsyncClient', return_value=mock_httpx_client):
            # Execute
            result = await _check_persona_consistency(
                reply_text="Great point about AI!",
                account_handle="@ClawGlasses",
                recent_replies=[
                    "Great point about AI!",
                    "Great point about AI!",
                ]
            )

        # Verify
        assert result["diversity_score"] < 0.3
        assert result["diversity_score"] == 0.2

    @pytest.mark.asyncio
    async def test_persona_consistency_no_api_key(self, monkeypatch):
        """Test persona consistency defaults when no API key is set."""
        # Ensure no API key is set
        monkeypatch.delenv("ZAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)

        # Execute
        result = await _check_persona_consistency(
            reply_text="Test reply",
            account_handle="@ClawGlasses",
        )

        # Verify - default to allowing
        assert result["consistent"] is True
        assert result["diversity_score"] == 0.5

    @pytest.mark.asyncio
    async def test_persona_consistency_api_error(self, monkeypatch):
        """Test persona consistency handles API errors gracefully."""
        # Setup: Mock API error
        mock_httpx_client = AsyncMock()
        mock_post = AsyncMock()
        mock_post.raise_for_status = MagicMock(side_effect=Exception("API Error"))
        mock_httpx_client.post.return_value = mock_post
        mock_httpx_client.__aenter__ = AsyncMock(return_value=mock_httpx_client)
        mock_httpx_client.__aexit__ = AsyncMock()

        # Set environment variable
        monkeypatch.setenv("ZAI_API_KEY", "fake_test_key")

        with patch('httpx.AsyncClient', return_value=mock_httpx_client):
            # Execute
            result = await _check_persona_consistency(
                reply_text="Test reply",
                account_handle="@ClawGlasses",
            )

        # Verify - graceful fallback
        assert result["consistent"] is True
        assert result["diversity_score"] == 0.5


# =============================================================================
# C. marketing_analyzer.py Tests
# =============================================================================


class TestMarketingAnalyzer:
    """Tests for MarketingAnalyzer class methods."""

    @pytest.mark.asyncio
    async def test_analytics_snapshot(self):
        """Test analytics snapshot: mock CDP + Vision → returns valid AnalyticsData."""
        # Setup
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        # Mock CDP connection
        with patch('playwright.async_api.async_playwright') as mock_playwright:
            mock_pw_instance = MagicMock()
            mock_chromium = AsyncMock()
            mock_chromium.connect_over_cdp = AsyncMock(return_value=mock_browser)
            mock_browser.contexts = []
            mock_browser.new_context = AsyncMock(return_value=mock_context)
            mock_context.new_page = AsyncMock(return_value=mock_page)
            mock_pw_instance.chromium = mock_chromium

            async def mock_playwright_ctx():
                yield mock_pw_instance

            mock_playwright.return_value.__aenter__ = AsyncMock(return_value=mock_pw_instance)
            mock_playwright.return_value.__aexit__ = AsyncMock()

            # Setup page behavior
            mock_page.goto = AsyncMock()
            mock_page.screenshot = AsyncMock(return_value=b"analytics_screenshot")
            mock_page.close = AsyncMock()

            # Mock agent for vision analysis
            mock_agent = MagicMock()
            mock_agent._call_openai = AsyncMock(return_value=json.dumps({
                "impressions": 15000,
                "engagements": 1234,
                "followers": 5678,
                "follower_delta": 100,
                "engagement_rate": 0.082,
                "top_tweets": [
                    {"text": "Tweet about AI agents", "impressions": 1000, "engagements": 50},
                    {"text": "Product announcement", "impressions": 800, "engagements": 40},
                    {"text": "Engagement tweet", "impressions": 600, "engagements": 35}
                ]
            }))

            # Create analyzer with temp base dir
            with patch('marketing_analyzer.create_ui_agent_from_env', return_value=mock_agent):
                analyzer = MarketingAnalyzer(cdp_endpoint="http://fake:9222")

                with patch.object(analyzer, 'base_dir', Path('/tmp/test_marketing')):
                    analyzer.base_dir.mkdir(parents=True, exist_ok=True)

                    try:
                        # Execute
                        result = await analyzer.analytics_snapshot(account="@testhandle")

                        # Verify
                        assert result["success"] is True
                        assert "data" in result
                        assert result["data"]["analytics"]["impressions"] == 15000
                        assert result["data"]["analytics"]["engagements"] == 1234
                        assert result["data"]["analytics"]["followers"] == 5678
                        assert result["data"]["analytics"]["follower_delta"] == 100
                        assert len(result["data"]["analytics"]["top_tweets"]) == 3

                    finally:
                        # Cleanup
                        import shutil
                        base = Path('/tmp/test_marketing')
                        if base.exists():
                            shutil.rmtree(base)

    @pytest.mark.asyncio
    async def test_competitor_analysis(self):
        """Test competitor analysis: mock competitor data → returns list."""
        # Setup mock competitors file
        mock_competitors = [
            {"handle": "@competitor1", "category": "AI"},
            {"handle": "@competitor2", "category": "Crypto"}
        ]

        # Setup CDP mocks
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        with patch('playwright.async_api.async_playwright') as mock_playwright:
            mock_pw_instance = MagicMock()
            mock_chromium = AsyncMock()
            mock_chromium.connect_over_cdp = AsyncMock(return_value=mock_browser)
            mock_browser.contexts = []
            mock_browser.new_context = AsyncMock(return_value=mock_context)
            mock_context.new_page = AsyncMock(return_value=mock_page)
            mock_pw_instance.chromium = mock_chromium

            async def mock_playwright_ctx():
                yield mock_pw_instance

            mock_playwright.return_value.__aenter__ = AsyncMock(return_value=mock_pw_instance)
            mock_playwright.return_value.__aexit__ = AsyncMock()

            mock_page.goto = AsyncMock()
            mock_page.screenshot = AsyncMock(return_value=b"screenshot")
            mock_page.close = AsyncMock()

            # Mock agent
            mock_agent = MagicMock()
            mock_agent._call_openai = AsyncMock(return_value=json.dumps({
                "follower_count": 10000,
                "posting_frequency": "daily",
                "content_types": ["text", "images"],
                "engagement_rate": 0.05
            }))

            with patch('marketing_analyzer.create_ui_agent_from_env', return_value=mock_agent):
                analyzer = MarketingAnalyzer(
                    cdp_endpoint="http://fake:9222",
                    accounts_file="/tmp/test_competitors.json"
                )

                # Write mock competitors file
                with patch('marketing_analyzer.Path') as mock_path:
                    mock_path_instance = MagicMock()
                    mock_path.return_value = mock_path_instance
                    mock_path_instance.read_text.return_value = json.dumps(mock_competitors)

                    with patch.object(analyzer, 'base_dir', Path('/tmp/test_marketing2')):
                        analyzer.base_dir.mkdir(parents=True, exist_ok=True)

                        try:
                            # Execute
                            result = await analyzer.competitor_analysis()

                            # Verify
                            assert result["success"] is True
                            assert "data" in result
                            assert len(result["data"]["competitors"]) == 2

                        finally:
                            import shutil
                            base = Path('/tmp/test_marketing2')
                            if base.exists():
                                shutil.rmtree(base)

    @pytest.mark.asyncio
    async def test_trend_detection_match(self):
        """Test trend detection: mock AI-related trends → relevance > 0."""
        # Setup CDP mocks
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        with patch('playwright.async_api.async_playwright') as mock_playwright:
            mock_pw_instance = MagicMock()
            mock_chromium = AsyncMock()
            mock_chromium.connect_over_cdp = AsyncMock(return_value=mock_browser)
            mock_browser.contexts = []
            mock_browser.new_context = AsyncMock(return_value=mock_context)
            mock_context.new_page = AsyncMock(return_value=mock_page)
            mock_pw_instance.chromium = mock_chromium

            async def mock_playwright_ctx():
                yield mock_pw_instance

            mock_playwright.return_value.__aenter__ = AsyncMock(return_value=mock_pw_instance)
            mock_playwright.return_value.__aexit__ = AsyncMock()

            mock_page.goto = AsyncMock()
            mock_page.screenshot = AsyncMock(return_value=b"trends_screenshot")
            mock_page.close = AsyncMock()

            # Mock agent with AI-related trends
            mock_agent = MagicMock()
            mock_agent._call_openai = AsyncMock(return_value=json.dumps({
                "topics": [
                    {"topic": "AI agents revolution", "description": "Latest AI breakthrough", "relevance_score": 1.0, "reason": "matches keyword AI"},
                    {"topic": "Crypto regulation", "description": "New laws", "relevance_score": 0.5, "reason": "somewhat related to crypto"},
                    {"topic": "Sports news", "description": "Football updates", "relevance_score": 0.0, "reason": "not related"}
                ]
            }))

            with patch('marketing_analyzer.create_ui_agent_from_env', return_value=mock_agent):
                analyzer = MarketingAnalyzer(cdp_endpoint="http://fake:9222")

                with patch.object(analyzer, 'base_dir', Path('/tmp/test_marketing3')):
                    analyzer.base_dir.mkdir(parents=True, exist_ok=True)

                    try:
                        # Execute
                        result = await analyzer.trend_detection()

                        # Verify
                        assert result["success"] is True
                        assert result["relevant_count"] == 2  # AI and Crypto
                        assert len(result["data"]["relevant_trends"]) == 2

                    finally:
                        import shutil
                        base = Path('/tmp/test_marketing3')
                        if base.exists():
                            shutil.rmtree(base)

    @pytest.mark.asyncio
    async def test_trend_detection_no_match(self):
        """Test trend detection: mock irrelevant trends → filtered out."""
        # Setup CDP mocks
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        with patch('playwright.async_api.async_playwright') as mock_playwright:
            mock_pw_instance = MagicMock()
            mock_chromium = AsyncMock()
            mock_chromium.connect_over_cdp = AsyncMock(return_value=mock_browser)
            mock_browser.contexts = []
            mock_browser.new_context = AsyncMock(return_value=mock_context)
            mock_context.new_page = AsyncMock(return_value=mock_page)
            mock_pw_instance.chromium = mock_chromium

            async def mock_playwright_ctx():
                yield mock_pw_instance

            mock_playwright.return_value.__aenter__ = AsyncMock(return_value=mock_pw_instance)
            mock_playwright.return_value.__aexit__ = AsyncMock()

            mock_page.goto = AsyncMock()
            mock_page.screenshot = AsyncMock(return_value=b"trends_screenshot")
            mock_page.close = AsyncMock()

            # Mock agent with no relevant trends
            mock_agent = MagicMock()
            mock_agent._call_openai = AsyncMock(return_value=json.dumps({
                "topics": [
                    {"topic": "Sports news", "description": "Football updates", "relevance_score": 0.0, "reason": "not related"},
                    {"topic": "Weather update", "description": "Tomorrow's forecast", "relevance_score": 0.0, "reason": "not related"}
                ]
            }))

            with patch('marketing_analyzer.create_ui_agent_from_env', return_value=mock_agent):
                analyzer = MarketingAnalyzer(cdp_endpoint="http://fake:9222")

                with patch.object(analyzer, 'base_dir', Path('/tmp/test_marketing4')):
                    analyzer.base_dir.mkdir(parents=True, exist_ok=True)

                    try:
                        # Execute
                        result = await analyzer.trend_detection()

                        # Verify
                        assert result["success"] is True
                        assert result["relevant_count"] == 0
                        assert len(result["data"]["relevant_trends"]) == 0
                        assert len(result["data"]["all_topics"]) == 2

                    finally:
                        import shutil
                        base = Path('/tmp/test_marketing4')
                        if base.exists():
                            shutil.rmtree(base)

    @pytest.mark.asyncio
    async def test_content_performance(self):
        """Test content performance: mock tweet data → returns performance analysis."""
        # Setup CDP mocks
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        with patch('playwright.async_api.async_playwright') as mock_playwright:
            mock_pw_instance = MagicMock()
            mock_chromium = AsyncMock()
            mock_chromium.connect_over_cdp = AsyncMock(return_value=mock_browser)
            mock_browser.contexts = []
            mock_browser.new_context = AsyncMock(return_value=mock_context)
            mock_context.new_page = AsyncMock(return_value=mock_page)
            mock_pw_instance.chromium = mock_chromium

            async def mock_playwright_ctx():
                yield mock_pw_instance

            mock_playwright.return_value.__aenter__ = AsyncMock(return_value=mock_pw_instance)
            mock_playwright.return_value.__aexit__ = AsyncMock()

            mock_page.goto = AsyncMock()
            mock_page.screenshot = AsyncMock(return_value=b"tweets_screenshot")
            mock_page.evaluate = AsyncMock()
            mock_page.wait_for_timeout = AsyncMock()
            mock_page.close = AsyncMock()

            # Mock agent with tweet performance data
            mock_agent = MagicMock()
            mock_agent._call_openai = AsyncMock(return_value=json.dumps({
                "tweets": [
                    {
                        "summary": "Tweet about AI agents",
                        "likes": 150,
                        "retweets": 25,
                        "replies": 10,
                        "views": 2000,
                        "has_media": True
                    },
                    {
                        "summary": "Crypto security tweet",
                        "likes": 80,
                        "retweets": 15,
                        "replies": 5,
                        "views": 1200,
                        "has_media": False
                    }
                ]
            }))

            with patch('marketing_analyzer.create_ui_agent_from_env', return_value=mock_agent):
                analyzer = MarketingAnalyzer(cdp_endpoint="http://fake:9222")

                with patch.object(analyzer, 'base_dir', Path('/tmp/test_marketing5')):
                    analyzer.base_dir.mkdir(parents=True, exist_ok=True)

                    try:
                        # Execute
                        result = await analyzer.content_performance(account="@testhandle", days=7)

                        # Verify
                        assert result["success"] is True
                        assert result["tweets_analyzed"] == 2
                        assert result["data"]["performance"]["handle"] == "@testhandle"
                        assert len(result["data"]["performance"]["tweets"]) == 2

                    finally:
                        import shutil
                        base = Path('/tmp/test_marketing5')
                        if base.exists():
                            shutil.rmtree(base)

    @pytest.mark.asyncio
    async def test_daily_report(self):
        """Test daily report: mock all data → generates Markdown."""
        # Setup mock data files
        mock_analytics = {
            "timestamp": datetime.now().isoformat(),
            "account": "@testhandle",
            "analytics": {
                "impressions": 15000,
                "engagements": 1234,
                "followers": 5678,
                "follower_delta": 100,
                "engagement_rate": 0.082,
                "top_tweets": []
            },
            "growth": {
                "impressions_delta": 2000,
                "engagements_delta": 150,
                "followers_delta": 50
            }
        }

        mock_performance = {
            "timestamp": datetime.now().isoformat(),
            "account": "@testhandle",
            "performance": {
                "handle": "@testhandle",
                "tweets": [
                    {"summary": "AI tweet", "likes": 150, "retweets": 25, "replies": 10, "views": 2000, "has_media": True},
                    {"summary": "Crypto tweet", "likes": 80, "retweets": 15, "replies": 5, "views": 1200, "has_media": False}
                ],
                "top_performing_types": ["high engagement", "media-rich"],
                "media_vs_text_insights": "Media performs better",
                "topic_distribution": {"AI": 1, "crypto": 1}
            }
        }

        mock_competitors = {
            "timestamp": datetime.now().isoformat(),
            "competitors": [
                {"handle": "@comp1", "category": "AI", "follower_count": 10000, "posting_frequency": "daily", "content_types": ["text"], "engagement_rate": 0.05}
            ],
            "summary": {
                "total_competitors": 1,
                "average_followers": 10000,
                "average_engagement_rate": 0.05
            }
        }

        mock_trends = {
            "timestamp": datetime.now().isoformat(),
            "all_topics": [{"topic": "AI agents", "description": "Hot topic", "relevance_score": 1.0, "reason": "AI keyword"}],
            "relevant_trends": [{"topic": "AI agents", "description": "Hot topic", "relevance_score": 1.0, "reason": "AI keyword"}],
            "total_trends": 1,
            "relevant_count": 1
        }

        analyzer = MarketingAnalyzer(cdp_endpoint="http://fake:9222")

        with patch.object(analyzer, 'base_dir', Path('/tmp/test_marketing6')):
            analyzer.base_dir.mkdir(parents=True, exist_ok=True)

            try:
                # Create subdirectories and write mock data
                (analyzer.base_dir / "analytics").mkdir(exist_ok=True)
                (analyzer.base_dir / "performance").mkdir(exist_ok=True)
                (analyzer.base_dir / "competitor_reports").mkdir(exist_ok=True)
                (analyzer.base_dir / "trends").mkdir(exist_ok=True)
                (analyzer.base_dir / "daily_reports").mkdir(exist_ok=True)

                date_str = datetime.now().strftime("%Y%m%d")
                (analyzer.base_dir / "analytics" / f"{date_str}-testhandle.json").write_text(json.dumps(mock_analytics))
                (analyzer.base_dir / "performance" / f"{date_str}-testhandle.json").write_text(json.dumps(mock_performance))
                (analyzer.base_dir / "competitor_reports" / f"{date_str}.json").write_text(json.dumps(mock_competitors))
                (analyzer.base_dir / "trends" / f"{date_str}.json").write_text(json.dumps(mock_trends))

                # Execute
                result = await analyzer.generate_daily_report(account="@testhandle")

                # Verify
                assert result["success"] is True
                assert "report_path" in result
                assert result["sections"]["analytics"] is True
                assert result["sections"]["competitors"] is True
                assert result["sections"]["trends"] is True
                assert result["sections"]["performance"] is True

                # Verify report file exists and is valid Markdown
                report_path = Path(result["report_path"])
                assert report_path.exists()
                report_content = report_path.read_text()
                assert "# Twitter Marketing Daily Report" in report_content
                assert "@testhandle" in report_content

            finally:
                import shutil
                base = Path('/tmp/test_marketing6')
                if base.exists():
                    shutil.rmtree(base)

    @pytest.mark.asyncio
    async def test_daily_report_missing_data(self):
        """Test daily report: handles missing data gracefully."""
        analyzer = MarketingAnalyzer(cdp_endpoint="http://fake:9222")

        with patch.object(analyzer, 'base_dir', Path('/tmp/test_marketing7')):
            analyzer.base_dir.mkdir(parents=True, exist_ok=True)

            try:
                # Create only daily_reports directory, no data files
                (analyzer.base_dir / "daily_reports").mkdir(exist_ok=True)

                # Execute
                result = await analyzer.generate_daily_report(account="@testhandle")

                # Verify
                assert result["success"] is True
                assert "report_path" in result
                assert result["sections"]["analytics"] is False
                assert result["sections"]["competitors"] is False
                assert result["sections"]["trends"] is False
                assert result["sections"]["performance"] is False

            finally:
                import shutil
                base = Path('/tmp/test_marketing7')
                if base.exists():
                    shutil.rmtree(base)
