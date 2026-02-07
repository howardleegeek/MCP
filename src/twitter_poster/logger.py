"""
日志工具模块

提供统一的日志记录功能，支持文件和控制台输出。
"""

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO


class Logger:
    """日志记录器
    
    统一的日志管理，支持同时输出到控制台和文件。
    
    Example:
        >>> logger = Logger("~/.twitter-poster/posts.log")
        >>> logger.info("操作成功")
        >>> logger.error("发生错误", exc_info=True)
    """
    
    def __init__(
        self,
        log_file: Path | str | None = None,
        level: str = "INFO",
        console: bool = True
    ) -> None:
        """初始化日志记录器
        
        Args:
            log_file: 日志文件路径，如果为 None 则不写入文件
            level: 日志级别 (DEBUG/INFO/WARNING/ERROR/CRITICAL)
            console: 是否输出到控制台
        """
        self.log_file = Path(log_file) if log_file else None
        self.level = getattr(logging, level.upper(), logging.INFO)
        self.console = console
        
        # 创建日志目录
        if self.log_file:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
    
    def _write(self, message: str, level: str = "INFO") -> None:
        """写入日志
        
        Args:
            message: 日志消息
            level: 日志级别
        """
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = f"[{timestamp}] [{level}] {message}"
        
        # 控制台输出
        if self.console:
            print(log_entry)
        
        # 文件输出
        if self.log_file:
            try:
                with open(self.log_file, 'a', encoding='utf-8') as f:
                    f.write(log_entry + '\n')
            except IOError:
                pass  # 忽略文件写入错误
    
    def debug(self, message: str) -> None:
        """记录 DEBUG 级别日志"""
        if self.level <= logging.DEBUG:
            self._write(message, "DEBUG")
    
    def info(self, message: str) -> None:
        """记录 INFO 级别日志"""
        if self.level <= logging.INFO:
            self._write(message, "INFO")
    
    def warning(self, message: str) -> None:
        """记录 WARNING 级别日志"""
        if self.level <= logging.WARNING:
            self._write(message, "WARNING")
    
    def error(self, message: str, exc_info: bool = False) -> None:
        """记录 ERROR 级别日志
        
        Args:
            message: 错误消息
            exc_info: 是否包含异常信息
        """
        if self.level <= logging.ERROR:
            self._write(message, "ERROR")
            if exc_info:
                import traceback
                self._write(traceback.format_exc(), "ERROR")
    
    def success(self, message: str) -> None:
        """记录成功操作
        
        这是 info 的包装，用于语义化的成功记录。
        """
        self.info(f"✅ {message}")
    
    def failure(self, message: str) -> None:
        """记录失败操作
        
        这是 error 的包装，用于语义化的失败记录。
        """
        self.error(f"❌ {message}")
    
    def read_logs(self, lines: int = 100) -> list[str]:
        """读取最近的日志
        
        Args:
            lines: 要读取的行数
            
        Returns:
            日志行列表
        """
        if not self.log_file or not self.log_file.exists():
            return []
        
        try:
            with open(self.log_file, 'r', encoding='utf-8') as f:
                all_lines = f.readlines()
                return all_lines[-lines:]
        except IOError:
            return []


def get_logger(
    log_file: Path | str | None = None,
    level: str = "INFO"
) -> Logger:
    """获取日志记录器实例
    
    工厂函数，用于创建 Logger 实例。
    
    Args:
        log_file: 日志文件路径
        level: 日志级别
        
    Returns:
        Logger 实例
        
    Example:
        >>> from twitter_poster.logger import get_logger
        >>> logger = get_logger("~/.twitter-poster/app.log")
        >>> logger.info("应用启动")
    """
    return Logger(log_file, level)
