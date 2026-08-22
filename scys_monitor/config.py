"""配置读写。

配置文件为项目根目录下的 config.json，缺失的字段会用默认值补齐。
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, Dict

from .paths import CONFIG_FILE

DEFAULTS: Dict[str, Any] = {
    "scys": {
        # 生财有术聚会列表的真实数据接口（POST，返回 JSON）
        "api_url": "https://scys.com/search/party/list",
        "cookie": "",
        "x_token": "",
        # 服务端筛选用的城市名
        "city": "成都市",
        # 本地二次校验用的关键词，防止服务端城市名格式不一致导致漏判/误判
        "city_keyword": "成都",
        "per_page": 20,
        "max_pages": 3,
        # not_type=8 与网页端一致，排除「打卡」类目
        "not_type": "8",
        "order_by": "default",
        "extra_headers": {},
        "timeout": 20,
        # 登录态自动刷新（被动刷新：拉接口吃到 401 时触发）。默认关闭，
        # 需在 refresh.curl 粘贴浏览器「刷新 token 请求」的 cURL 才生效。
        "refresh": {
            "enabled": False,
            "curl": "",          # 方式一：粘贴刷新请求的 Copy as cURL（优先）
            "url": "",           # 方式二：手动刷新接口地址
            "method": "POST",
            "token_path": "data.token",   # 响应 JSON 里新 X-TOKEN 的路径
            "cookie_path": "",   # 可选：响应里新 Cookie 的路径；留空则合并 Set-Cookie
            "body": {},          # 手动模式的请求体，可用 <x_token> 占位
            "extra_headers": {},
        },
    },
    "pushplus": {
        "token": "",
        "topic": "",
        "template": "html",
        "channel": "wechat",
        "url": "https://www.pushplus.plus/send",
        "timeout": 20,
    },
    "serverchan": {
        "sendkey": "",
        "channel": "",
        "url": "https://sctapi.ftqq.com",
        "timeout": 20,
    },
    "push": {
        # 推送渠道：pushplus（默认，需实名）/ serverchan（Server酱 Turbo，免费 5 条/天）
        "channel": "pushplus",
    },
    "monitor": {
        # 只推送「开始时间在未来」的聚会
        "only_future": True,
        "interval_minutes": 12,
        # 首次运行（本地无任何记录）时只建立基线、不推送，避免一次性刷屏
        "first_run_silent": True,
        "max_push_per_run": 5,
        # 一轮里发现多条新聚会时合并成一条推送
        "merge_push": True,
        # 每日推送总额度（条/天）。Server酱 Turbo 免费版为 5 条/天：
        # 早报固定占 1 条，实时推送最多用 4 条。换用不限额渠道可调大或设为 0（不限制）
        "max_push_per_day": 5,
        # 每日早报：每天 daily_hour 点固定推送一条「当日未开始聚会汇总」
        "daily_summary": True,
        "daily_hour": 9,
        # 登录态有效期预警：每天早报时刻顺带检查 X-TOKEN 剩余有效期，
        # 剩余不足 token_warn_days 天（或已过期）时推一条微信提醒重导 cURL。
        # 实测 scys 的 X-TOKEN 为自包含 JWT，约 11 天寿命；Cookie/会话才是几小时过期。
        "token_warn_days": 1,
    },
}

_SECRET_HINTS = ("在浏览器登录", "F12", "微信扫码关注")


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = deepcopy(base)
    for key, value in (override or {}).items():
        if key.startswith("_"):
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _strip_placeholder(value: Any) -> Any:
    """把 example 文件里的中文提示文案当成空值处理。"""
    if isinstance(value, str) and any(hint in value for hint in _SECRET_HINTS):
        return ""
    return value


def load_config(path=None) -> Dict[str, Any]:
    path = path or CONFIG_FILE
    raw: Dict[str, Any] = {}
    if path.exists():
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    cfg = _deep_merge(DEFAULTS, raw)

    scys = cfg["scys"]
    scys["cookie"] = str(_strip_placeholder(scys.get("cookie", ""))).strip()
    scys["x_token"] = str(_strip_placeholder(scys.get("x_token", ""))).strip()
    cfg["pushplus"]["token"] = str(
        _strip_placeholder(cfg["pushplus"].get("token", ""))
    ).strip()
    cfg["serverchan"]["sendkey"] = str(
        cfg["serverchan"].get("sendkey", "")
    ).strip()
    return cfg


def save_config(cfg: Dict[str, Any], path=None) -> None:
    path = path or CONFIG_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    tmp.replace(path)


def validate(cfg: Dict[str, Any]) -> list[str]:
    """返回缺失项的中文说明列表，空列表代表配置完整。"""
    problems: list[str] = []
    if not cfg["scys"].get("cookie") and not cfg["scys"].get("x_token"):
        problems.append("缺少 scys.com 登录凭证：Cookie 和 X-TOKEN 至少要填一个（建议两个都填）")
    channel = (cfg.get("push") or {}).get("channel") or "pushplus"
    if channel == "serverchan":
        if not (cfg.get("serverchan") or {}).get("sendkey"):
            problems.append("缺少 Server酱 sendkey，无法推送到微信（在 sct.ftqq.com 微信扫码登录后复制 SendKey）")
    else:
        if not (cfg.get("pushplus") or {}).get("token"):
            problems.append("缺少 PushPlus token，无法推送到微信（pushplus.plus 个人中心复制）")
    if not cfg["scys"].get("api_url"):
        problems.append("缺少聚会列表接口地址 api_url")
    return problems
