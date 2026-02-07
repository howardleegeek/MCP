"""
Twitter Poster - 专业发推工具
支持: RapidAPI / Browser模拟 / 定时发布

该包提供了多种方式来发布 Twitter 推文：
- RapidAPI 模式：使用 RapidAPI 的官方 Twitter API
- Browser 模式：使用 Playwright 模拟浏览器操作
- Stealth 模式：增强反检测能力
"""

from .poster import TwitterPoster
from .config import ConfigManager
from .exceptions import (
    TwitterPosterError,
    ConfigurationError,
    AuthenticationError,
    RateLimitError,
    TweetError,
)

__version__ = "1.0.0"
__author__ = "ClawGlasses"
__all__ = [
    "TwitterPoster",
    "ConfigManager",
    "TwitterPosterError",
    "ConfigurationError",
    "AuthenticationError",
    "RateLimitError",
    "TweetError",
]