"""
Twitter Poster 异常定义模块

定义了所有可能的错误类型，便于调用方进行精确的错误处理。
"""


class TwitterPosterError(Exception):
    """Twitter Poster 基础异常类"""
    
    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code

    def __str__(self) -> str:
        if self.code:
            return f"[{self.code}] {self.message}"
        return self.message


class ConfigurationError(TwitterPosterError):
    """配置错误
    
    当配置文件缺失、格式错误或缺少必要配置项时抛出。
    """
    pass


class AuthenticationError(TwitterPosterError):
    """认证错误
    
    当 API Key 无效、Cookie 过期或登录状态失效时抛出。
    """
    pass


class RateLimitError(TwitterPosterError):
    """频率限制错误
    
    当超出 API 调用频率限制时抛出。
    """
    
    def __init__(
        self,
        message: str = "Rate limit exceeded",
        retry_after: int | None = None
    ) -> None:
        super().__init__(message, "RATE_LIMIT")
        self.retry_after = retry_after


class TweetError(TwitterPosterError):
    """推文错误
    
    当推文内容过长、包含非法字符或发布失败时抛出。
    """
    pass


class BrowserError(TwitterPosterError):
    """浏览器错误
    
    当浏览器启动失败、页面加载超时或元素未找到时抛出。
    """
    pass


class NetworkError(TwitterPosterError):
    """网络错误
    
    当网络连接失败、请求超时或服务器返回错误时抛出。
    """
    pass
