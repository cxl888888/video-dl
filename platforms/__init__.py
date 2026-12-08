"""平台自动检测与路由"""

import re


def detect(url: str) -> str:
    """根据 URL 自动识别视频平台

    Returns:
        'bilibili' | 'douyin'
    Raises:
        ValueError: 不支持的平台
    """
    url_lower = url.lower()

    if "bilibili.com" in url_lower or "b23.tv" in url_lower:
        return "bilibili"
    elif "douyin.com" in url_lower or "iesdouyin.com" in url_lower:
        return "douyin"
    elif "xiaohongshu.com" in url_lower or "xhslink.com" in url_lower:
        return "xiaohongshu"
    elif "smartedu.cn" in url_lower or "zxx.edu.cn" in url_lower:
        return "smartedu"
    else:
        raise ValueError(
            f"不支持的平台，当前仅支持 B站、抖音、小红书、国家中小学智慧教育平台。\n"
            f"URL: {url}\n"
            f"如果是其他 yt-dlp 支持的网站，请直接用 yt-dlp 命令。"
        )
