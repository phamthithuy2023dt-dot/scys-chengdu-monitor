"""微信推送（多渠道）。

当前支持两种免费/低成本渠道，通过 config 顶层 ``push.channel`` 切换：
  - "pushplus"   PushPlus        : POST https://www.pushplus.plus/send          （默认，需实名）
  - "serverchan" Server酱 Turbo  : POST https://sctapi.ftqq.com/{sendkey}.send   （免费 5 条/天，个人微信直连）

PushPlus 走 HTML 卡片，Server酱 走 Markdown（免费版微信里主要显示标题）。
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Dict, List

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# 渠道 -> 消息格式
_CHANNELS = {"pushplus": "html", "serverchan": "markdown"}


class PushError(Exception):
    """推送失败，message 为面向用户的中文提示。"""


def fmt_time(ts: int) -> str:
    if not ts:
        return "时间待定"
    dt = datetime.fromtimestamp(ts)
    return f"{dt:%Y-%m-%d %H:%M}（{WEEKDAYS[dt.weekday()]}）"


def fmt_quota(meeting: Dict[str, Any]) -> str:
    join_cnt = meeting.get("join_cnt", 0)
    stock = meeting.get("stock", 0)
    if stock:
        return f"{join_cnt}/{stock}"
    return f"{join_cnt}（名额未公开）"


def countdown(ts: int) -> str:
    if not ts:
        return ""
    delta = ts - int(datetime.now().timestamp())
    if delta <= 0:
        return "已开始"
    days, rem = divmod(delta, 86400)
    hours = rem // 3600
    if days:
        return f"还有 {days} 天 {hours} 小时"
    minutes = (rem % 3600) // 60
    return f"还有 {hours} 小时 {minutes} 分"


# ---------------- HTML（PushPlus） ----------------

def _card(meeting: Dict[str, Any]) -> str:
    rows = [
        ("聚会名称", meeting.get("name", "")),
        ("开始时间", f"{fmt_time(meeting.get('start_ts', 0))} · {countdown(meeting.get('start_ts', 0))}"),
        ("组织者", meeting.get("organizer", "未知")),
        ("报名人数", fmt_quota(meeting)),
    ]
    if meeting.get("region") or meeting.get("place"):
        location = " ".join(x for x in [meeting.get("region", ""), meeting.get("place", "")] if x)
        rows.append(("地点", location))
    if meeting.get("signup_end_ts"):
        rows.append(("报名截止", fmt_time(meeting["signup_end_ts"])))

    tds = "".join(
        f'<tr><td style="padding:4px 10px 4px 0;color:#888;white-space:nowrap;">{k}</td>'
        f'<td style="padding:4px 0;color:#222;"><b>{v}</b></td></tr>'
        for k, v in rows
    )
    return (
        '<div style="margin:0 0 14px 0;padding:12px 14px;border:1px solid #eee;'
        'border-radius:8px;background:#fafafa;">'
        f'<table style="border-collapse:collapse;font-size:15px;line-height:1.6;">{tds}</table>'
        f'<div style="margin-top:10px;"><a href="{meeting.get("url", "")}" '
        'style="color:#c0392b;font-weight:bold;text-decoration:none;">→ 立即查看并报名</a></div>'
        "</div>"
    )


def build_message(meetings: List[Dict[str, Any]]) -> Dict[str, str]:
    if len(meetings) == 1:
        m = meetings[0]
        title = f"【成都新聚会】{m['name']}"[:96]
    else:
        title = f"【成都新聚会】发现 {len(meetings)} 场新活动"

    body = "".join(_card(m) for m in meetings)
    footer = (
        '<div style="color:#aaa;font-size:12px;margin-top:6px;">'
        f"由「生财成都聚会监控」于 {datetime.now():%Y-%m-%d %H:%M} 检测到</div>"
    )
    return {"title": title, "content": body + footer}


# ---------------- Markdown（Server酱） ----------------

def _card_md(meeting: Dict[str, Any]) -> str:
    lines = [
        f"**{meeting.get('name', '')}**",
        f"- 开始时间：{fmt_time(meeting.get('start_ts', 0))} · {countdown(meeting.get('start_ts', 0))}",
        f"- 组织者：{meeting.get('organizer', '未知')}",
        f"- 报名人数：{fmt_quota(meeting)}",
    ]
    if meeting.get("region") or meeting.get("place"):
        location = " ".join(x for x in [meeting.get("region", ""), meeting.get("place", "")] if x)
        lines.append(f"- 地点：{location}")
    if meeting.get("signup_end_ts"):
        lines.append(f"- 报名截止：{fmt_time(meeting['signup_end_ts'])}")
    url = meeting.get("url", "")
    if url:
        lines.append(f"- 详情：{url}")
    return "\n".join(lines)


def build_markdown(meetings: List[Dict[str, Any]]) -> Dict[str, str]:
    if len(meetings) == 1:
        m = meetings[0]
        title = f"【成都新聚会】{m['name']}"[:96]
    else:
        title = f"【成都新聚会】发现 {len(meetings)} 场新活动"

    body = "\n\n".join(_card_md(m) for m in meetings)
    footer = f"\n\n> 由「生财成都聚会监控」于 {datetime.now():%Y-%m-%d %H:%M} 检测到"
    return {"title": title, "content": body + footer}


# ---------------- 每日汇总（早报） ----------------

def _daily_html(meetings: List[Dict[str, Any]], date_str: str) -> str:
    header = (
        f'<div style="font-size:16px;font-weight:bold;margin:0 0 12px 0;color:#c0392b;">'
        f'📅 成都聚会每日汇总 · {date_str}</div>'
    )
    if not meetings:
        body = '<div style="padding:10px 14px;border:1px solid #eee;border-radius:8px;background:#fafafa;color:#666;">今日暂无未开始的成都聚会。</div>'
    else:
        body = "".join(_card(m) for m in meetings)
    footer = (
        f'<div style="color:#aaa;font-size:12px;margin-top:6px;">'
        f'共 {len(meetings)} 场未开始 · 由「生财成都聚会监控」生成</div>'
    )
    return header + body + footer


def _daily_markdown(meetings: List[Dict[str, Any]], date_str: str) -> str:
    lines = [f"# 📅 成都聚会每日汇总 · {date_str}", ""]
    if not meetings:
        lines.append("> 今日暂无未开始的成都聚会。")
    else:
        lines.append(f"共 **{len(meetings)}** 场未开始：")
        lines.append("")
        for i, m in enumerate(meetings, 1):
            lines.append(f"### {i}. {m.get('name', '')}")
            lines.append(f"- 开始时间：{fmt_time(m.get('start_ts', 0))} · {countdown(m.get('start_ts', 0))}")
            lines.append(f"- 组织者：{m.get('organizer', '未知')}")
            lines.append(f"- 报名人数：{fmt_quota(m)}")
            if m.get("region") or m.get("place"):
                location = " ".join(x for x in [m.get("region", ""), m.get("place", "")] if x)
                lines.append(f"- 地点：{location}")
            if m.get("signup_end_ts"):
                lines.append(f"- 报名截止：{fmt_time(m['signup_end_ts'])}")
            if m.get("url"):
                lines.append(f"- 详情：{m['url']}")
            lines.append("")
    lines.append("> 由「生财成都聚会监控」生成")
    return "\n".join(lines)


def build_daily_summary(
    cfg: Dict[str, Any], meetings: List[Dict[str, Any]], date_str: str = ""
) -> Dict[str, str]:
    """生成「每日汇总」推送内容：列出全部未开始的聚会。

    date_str 不传则取本地当天日期。标题固定为「【成都聚会每日汇总】日期」。
    """
    date_str = date_str or datetime.now().strftime("%Y-%m-%d")
    fmt = _CHANNELS.get(_channel_of(cfg), "html")
    title = f"【成都聚会每日汇总】{date_str}"
    if fmt == "markdown":
        return {"title": title, "content": _daily_markdown(meetings, date_str)}
    return {"title": title, "content": _daily_html(meetings, date_str)}


# ---------------- 分发 ----------------

def _channel_of(cfg: Dict[str, Any]) -> str:
    return (cfg.get("push") or {}).get("channel") or "pushplus"


# ---------------- 登录态有效期预警 ----------------

def build_token_warning(
    cfg: Dict[str, Any], info: Dict[str, Any], warn_days: int = 1
) -> Dict[str, str]:
    """生成「登录态有效期预警」推送内容。

    info 来自 ``auth.token_expiry_info``。两种情形：
      - 已过期：提示立即重导 cURL；
      - 即将过期（剩余 ≤ warn_days 天）：提示提前重导，避免监控中断。
    """
    fmt = _CHANNELS.get(_channel_of(cfg), "html")
    expire_iso = info.get("expire_iso", "")
    warn_days = int(warn_days or 1)

    if info.get("expired"):
        title = "⚠️ 生财登录态已失效，请重导 cURL"
        intro = "你的 scys.com 登录态（X-TOKEN）已过期，监控已停止推送到微信。"
        tip = "请打开配置面板「第 1 步」重新粘贴浏览器复制的 cURL 导入，或在 scys.com 重新登录后导出 cURL 刷新 Cookie / X-TOKEN。"
        days_txt = f"已于 <b>{expire_iso}</b> 过期" if expire_iso else "具体过期时间无法解析"
    else:
        days = info.get("remaining_days", 0.0)
        title = f"⏰ 生财登录态将在 {days:.1f} 天内过期"
        intro = "你的 scys.com 登录态（X-TOKEN）即将到期，监控可能很快中断。"
        tip = f"建议在 {warn_days} 天内重新导入一次 cURL，避免错过新的成都聚会推送。"
        days_txt = f"剩余约 <b>{days:.1f}</b> 天（到期 {expire_iso}）" if expire_iso else f"剩余约 <b>{days:.1f}</b> 天"

    if fmt == "markdown":
        body = (
            f"{intro}\n\n"
            f"- 当前状态：{days_txt}\n"
            f"- 处理方式：{tip}\n\n"
            f"> 由「生财成都聚会监控」自动检测"
        )
    else:
        body = (
            '<div style="padding:12px 14px;border:1px solid #f5c6cb;border-radius:8px;'
            'background:#fff5f5;color:#a94442;font-size:15px;line-height:1.7;">'
            f"<div style=\"font-weight:bold;margin-bottom:6px;\">{intro}</div>"
            f"<div>当前状态：{days_txt}</div>"
            f"<div style=\"margin-top:6px;\">处理方式：{tip}</div>"
            '<div style="color:#aaa;font-size:12px;margin-top:8px;">'
            "由「生财成都聚会监控」自动检测</div>"
            "</div>"
        )
    return {"title": title, "content": body}


def render_message(cfg: Dict[str, Any], meetings: List[Dict[str, Any]]) -> Dict[str, str]:
    """按当前配置的渠道，生成对应格式（HTML / Markdown）的推送内容。"""
    fmt = _CHANNELS.get(_channel_of(cfg), "html")
    if fmt == "markdown":
        return build_markdown(meetings)
    return build_message(meetings)


def send(cfg: Dict[str, Any], title: str, content: str) -> Dict[str, Any]:
    """按 cfg['push']['channel'] 选择渠道发送。"""
    if _channel_of(cfg) == "serverchan":
        return _send_serverchan(cfg.get("serverchan", {}) or {}, title, content)
    return _send_pushplus(cfg.get("pushplus", {}) or {}, title, content)


def _send_pushplus(cfg: Dict[str, Any], title: str, content: str) -> Dict[str, Any]:
    token = (cfg.get("token") or "").strip()
    if not token:
        raise PushError("PushPlus token 未配置")

    payload: Dict[str, Any] = {
        "token": token,
        "title": title,
        "content": content,
        "template": cfg.get("template", "html") or "html",
        "channel": cfg.get("channel", "wechat") or "wechat",
    }
    if cfg.get("topic"):
        payload["topic"] = cfg["topic"]

    url = cfg.get("url") or "https://www.pushplus.plus/send"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(
            req, timeout=int(cfg.get("timeout", 20)), context=ssl.create_default_context()
        ) as resp:
            text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise PushError(f"PushPlus 返回 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise PushError(f"连接 PushPlus 失败：{exc.reason}") from exc

    try:
        result = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PushError(f"PushPlus 返回内容无法解析：{text[:150]}") from exc

    if int(result.get("code", -1)) != 200:
        raise PushError(f"PushPlus 推送失败：{result.get('msg') or text[:150]}")
    return result


def _send_serverchan(cfg: Dict[str, Any], title: str, content: str) -> Dict[str, Any]:
    sendkey = (cfg.get("sendkey") or "").strip()
    if not sendkey:
        raise PushError("Server酱 sendkey 未配置（在 sct.ftqq.com 微信扫码登录后复制 SendKey）")

    payload = {"title": title, "desp": content}
    ch = (cfg.get("channel") or "").strip()
    if ch:
        payload["channel"] = ch

    url = (cfg.get("url") or "https://sctapi.ftqq.com").rstrip("/") + "/" + sendkey + ".send"
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(
            req, timeout=int(cfg.get("timeout", 20)), context=ssl.create_default_context()
        ) as resp:
            text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise PushError(f"Server酱 返回 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise PushError(f"连接 Server酱 失败：{exc.reason}") from exc

    try:
        result = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PushError(f"Server酱 返回内容无法解析：{text[:150]}") from exc

    # Server酱 成功标志为 code == 0
    if int(result.get("code", -1)) != 0:
        raise PushError(f"Server酱 推送失败：{result.get('message') or result.get('msg') or text[:150]}")
    return result
