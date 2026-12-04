"""Shared extraction guards for direct and proxied public web content."""
import re


def is_suspect(text: str) -> bool:
    """Detect interstitials without trusting an HTTP 200 or a proxy label."""
    marks = (
        r"verify you are human", r"checking your browser", r"enable javascript and cookies",
        r"this page displays a fallback", r"robot policy", r"g-recaptcha", r"cf-chl",
        r"security check", r"access denied", r"just a moment", r"captcha",
        r"环境异常", r"完成验证", r"请完成安全验证", r"去验证", r"验证一下", r"访问过于频繁", r"操作频繁",
        r"参数错误", r"该内容已被发布者删除", r"违规无法查看", r"账号已被冻结", r"系统维护中",
        r"内容因违规无法查看", r"此内容因违规无法查看",
    )
    return any(re.search(mark, text, re.IGNORECASE) for mark in marks)
