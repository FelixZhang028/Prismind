"""预设头像：固定样式与配色组合，仅存简短标识，不存储上传文件。"""

from __future__ import annotations

from typing import Any

ICONS = (
    "initial",
    "prism",
    "candlestick",
    "trend",
    "compass",
    "nodes",
    "bull",
    "owl",
    "whale",
)
COLORS = ("indigo", "emerald", "ocean", "amber", "rose", "slate")
DEFAULT_ICON = "initial"
DEFAULT_COLOR = "indigo"
DEFAULT_AVATAR = ""


class AvatarError(ValueError):
    """头像标识无效；内容是给用户看的原因。"""


def normalize(raw: Any) -> str:
    """校验并规范化预设头像标识（``样式:配色``）；默认组合归一为空串。"""

    if raw is None:
        return DEFAULT_AVATAR
    text = str(raw).strip().lower()
    if not text:
        return DEFAULT_AVATAR
    parts = text.split(":")
    if len(parts) != 2:
        raise AvatarError("请选择平台提供的头像样式和配色")
    icon, color = parts[0].strip(), parts[1].strip()
    if icon not in ICONS or color not in COLORS:
        raise AvatarError("请选择平台提供的头像样式和配色")
    if icon == DEFAULT_ICON and color == DEFAULT_COLOR:
        return DEFAULT_AVATAR
    return f"{icon}:{color}"
