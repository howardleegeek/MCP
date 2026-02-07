"""
配置管理模块

提供统一的配置管理功能，包括配置的读取、保存和验证。
"""

import json
import os
from pathlib import Path
from typing import Any
from dataclasses import dataclass, asdict

from .exceptions import ConfigurationError


@dataclass
class TwitterConfig:
    """Twitter 配置数据类
    
    Attributes:
        rapidapi_key: RapidAPI 的 API Key
        rapidapi_host: RapidAPI 的 Host 地址
        default_method: 默认发帖方式 (rapidapi/browser/auto)
        log_level: 日志级别
    """
    rapidapi_key: str = ""
    rapidapi_host: str = "twitter-api45.p.rapidapi.com"
    default_method: str = "auto"
    log_level: str = "INFO"


class ConfigManager:
    """配置管理器
    
    管理 Twitter Poster 的配置文件，提供统一的配置读写接口。
    
    Example:
        >>> config = ConfigManager()
        >>> config.set("rapidapi_key", "your_key_here")
        >>> config.save()
        >>> 
        >>> # 读取配置
        >>> key = config.get("rapidapi_key")
    """
    
    def __init__(
        self,
        config_dir: Path | str | None = None,
        config_file: str = "config.json"
    ) -> None:
        """初始化配置管理器
        
        Args:
            config_dir: 配置目录，默认为 ~/.twitter-poster
            config_file: 配置文件名，默认为 config.json
        """
        if config_dir is None:
            config_dir = Path.home() / ".twitter-poster"
        
        self.config_dir = Path(config_dir)
        self.config_file = self.config_dir / config_file
        self._config: dict[str, Any] = {}
        self._load()
    
    def _load(self) -> None:
        """从文件加载配置"""
        if self.config_file.exists():
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    self._config = json.load(f)
            except json.JSONDecodeError as e:
                raise ConfigurationError(
                    f"配置文件格式错误: {e}"
                )
            except IOError as e:
                raise ConfigurationError(
                    f"无法读取配置文件: {e}"
                )
    
    def save(self) -> None:
        """保存配置到文件"""
        try:
            self.config_dir.mkdir(parents=True, exist_ok=True)
            # 设置文件权限，保护敏感信息
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(self._config, f, indent=2, ensure_ascii=False)
            os.chmod(self.config_file, 0o600)
        except IOError as e:
            raise ConfigurationError(f"无法保存配置文件: {e}")
    
    def get(self, key: str, default: Any = None) -> Any:
        """获取配置项
        
        Args:
            key: 配置项键名
            default: 默认值
            
        Returns:
            配置项值或默认值
        """
        return self._config.get(key, default)
    
    def set(self, key: str, value: Any) -> None:
        """设置配置项
        
        Args:
            key: 配置项键名
            value: 配置项值
        """
        self._config[key] = value
    
    def delete(self, key: str) -> None:
        """删除配置项
        
        Args:
            key: 配置项键名
        """
        if key in self._config:
            del self._config[key]
    
    def get_all(self) -> dict[str, Any]:
        """获取所有配置
        
        Returns:
            包含所有配置的字典
        """
        return self._config.copy()
    
    def is_configured(self, method: str = "rapidapi") -> bool:
        """检查指定方法是否已配置
        
        Args:
            method: 发帖方法 (rapidapi/browser)
            
        Returns:
            如果已配置返回 True，否则返回 False
        """
        if method == "rapidapi":
            return bool(self._config.get("rapidapi_key"))
        elif method == "browser":
            cookies_file = self.config_dir / "twitter_cookies.json"
            return cookies_file.exists()
        return False
    
    def get_cookies_path(self, name: str = "twitter_cookies.json") -> Path:
        """获取 Cookies 文件路径
        
        Args:
            name: Cookies 文件名
            
        Returns:
            Cookies 文件的完整路径
        """
        return self.config_dir / name
    
    def get_log_path(self, name: str = "posts.log") -> Path:
        """获取日志文件路径
        
        Args:
            name: 日志文件名
            
        Returns:
            日志文件的完整路径
        """
        return self.config_dir / name
    
    def to_dataclass(self) -> TwitterConfig:
        """转换为数据类
        
        Returns:
            TwitterConfig 数据类实例
        """
        return TwitterConfig(
            rapidapi_key=self.get("rapidapi_key", ""),
            rapidapi_host=self.get("rapidapi_host", "twitter-api45.p.rapidapi.com"),
            default_method=self.get("default_method", "auto"),
            log_level=self.get("log_level", "INFO"),
        )
