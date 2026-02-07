"""
工具函数模块

提供各种辅助函数，包括文本处理、验证等。
"""

import re
from typing import TypeVar

T = TypeVar('T')


def truncate_text(text: str, max_length: int, suffix: str = "...") -> str:
    """截断文本
    
    将文本截断到指定长度，并添加后缀。
    
    Args:
        text: 原始文本
        max_length: 最大长度
        suffix: 截断后缀
        
    Returns:
        截断后的文本
        
    Example:
        >>> truncate_text("Hello World", 8)
        'Hello...'
    """
    if len(text) <= max_length:
        return text
    return text[:max_length - len(suffix)] + suffix


def validate_tweet_text(text: str) -> tuple[bool, str | None]:
    """验证推文内容
    
    检查推文是否符合 Twitter 的要求。
    
    Args:
        text: 推文内容
        
    Returns:
        (是否有效, 错误信息或 None)
        
    Example:
        >>> validate_tweet_text("Hello")
        (True, None)
        >>> validate_tweet_text("a" * 281)
        (False, "Tweet exceeds 280 characters")
    """
    if not text or not text.strip():
        return False, "Tweet text is empty"
    
    # Twitter 标准推文限制为 280 字符
    # Twitter Blue 用户限制为 4000 字符（需特殊处理）
    max_chars = 280
    
    if len(text) > max_chars:
        return False, f"Tweet exceeds {max_chars} characters"
    
    return True, None


def split_thread(text: str, max_length: int = 280) -> list[str]:
    """将长文本分割为推文串
    
    智能分割长文本，尽量在句子边界处分割。
    
    Args:
        text: 原始长文本
        max_length: 每条推文的最大长度
        
    Returns:
        分割后的推文列表
        
    Example:
        >>> split_thread("First sentence. Second sentence. Third sentence.", 20)
        ['First sentence.', 'Second sentence.', 'Third sentence.']
    """
    if len(text) <= max_length:
        return [text]
    
    tweets = []
    current = ""
    
    # 尝试按句子分割
    sentences = re.split(r'(?<=[.!?。！？])\s+', text)
    
    for sentence in sentences:
        if len(current) + len(sentence) + 1 <= max_length:
            if current:
                current += " " + sentence
            else:
                current = sentence
        else:
            if current:
                tweets.append(current.strip())
            
            # 如果单个句子太长，强制分割
            if len(sentence) > max_length:
                words = sentence.split()
                current = ""
                for word in words:
                    if len(current) + len(word) + 1 <= max_length:
                        if current:
                            current += " " + word
                        else:
                            current = word
                    else:
                        if current:
                            tweets.append(current.strip())
                        current = word
            else:
                current = sentence
    
    if current:
        tweets.append(current.strip())
    
    return tweets


def format_thread_with_numbers(tweets: list[str]) -> list[str]:
    """为推文串添加编号
    
    Args:
        tweets: 推文列表
        
    Returns:
        添加编号后的推文列表
        
    Example:
        >>> format_thread_with_numbers(["First", "Second", "Third"])
        ['(1/3) First', '(2/3) Second', '(3/3) Third']
    """
    total = len(tweets)
    return [f"({i+1}/{total}) {tweet}" for i, tweet in enumerate(tweets)]


def mask_sensitive(value: str, visible_chars: int = 4) -> str:
    """遮盖敏感信息
    
    Args:
        value: 原始值
        visible_chars: 保留可见的字符数
        
    Returns:
        遮盖后的字符串
        
    Example:
        >>> mask_sensitive("secret_key_12345")
        'secr***********'
    """
    if not value:
        return ""
    
    if len(value) <= visible_chars * 2:
        return "*" * len(value)
    
    return value[:visible_chars] + "*" * (len(value) - visible_chars * 2) + value[-visible_chars:]


def sanitize_filename(filename: str) -> str:
    """净化文件名
    
    移除文件名中的非法字符。
    
    Args:
        filename: 原始文件名
        
    Returns:
        净化后的文件名
        
    Example:
        >>> sanitize_filename("hello/world:test.txt")
        'hello_world_colon.txt'
    """
    # 替换非法字符
    illegal_chars = '<>:"/\\|?*'
    for char in illegal_chars:
        filename = filename.replace(char, '_')
    
    # 移除控制字符
    filename = ''.join(char for char in filename if ord(char) > 31)
    
    # 移除首尾空格和点
    filename = filename.strip(' .')
    
    return filename


def parse_delay(delay_str: str) -> int:
    """解析延迟字符串
    
    支持多种格式：纯数字（秒）、带单位（如 "5m", "1h"）
    
    Args:
        delay_str: 延迟字符串
        
    Returns:
        延迟秒数
        
    Example:
        >>> parse_delay("30")
        30
        >>> parse_delay("5m")
        300
        >>> parse_delay("1h")
        3600
    """
    delay_str = delay_str.strip().lower()
    
    if delay_str.endswith('h'):
        return int(delay_str[:-1]) * 3600
    elif delay_str.endswith('m'):
        return int(delay_str[:-1]) * 60
    elif delay_str.endswith('s'):
        return int(delay_str[:-1])
    else:
        return int(delay_str)
