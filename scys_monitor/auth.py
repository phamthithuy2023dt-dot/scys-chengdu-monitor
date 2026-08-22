"""scys.com 登录态自动刷新。

为什么需要它
------------
实测发现：scys 的 X-TOKEN 是一个 JWT，其 ``token_expire`` 字段其实有
十几天寿命，但真正卡住接口的是**服务端会话 / Cookie**（寿命只有几小时）。
服务端会话过期后，拉接口会返回 HTTP 401。我们没法从 JWT 预测这个过期时刻，
所以这里采用「**被动刷新**」策略：一旦拉接口吃到 401，就调用 ``refresh_token``
尝试续期，成功就拿到新凭据原地重试，失败再老实提示人工重导 cURL。

刷新请求的两种来源（都通过 config 驱动，不写死）：
1. 粘贴刷新请求的 cURL（最稳）：用户在浏览器 F12 抓到那个「返回新 token」
   的请求，整段粘进 ``scys.refresh.curl``。我们复用 curl_import 解析出
   URL/头/Cookie/Body，并把其中的旧 X-TOKEN 替换成当前值后重放。
2. 手动填 URL/Method/Body/Token 路径：适合已知接口形状的场景。

刷新成功后，从响应里按 ``token_path``（如 ``data.token``）取出新 X-TOKEN；
若响应带了 ``Set-Cookie``（或 ``cookie_path`` 指向 JSON 里的 cookie），
则合并进 ``Cookie`` 头。最终把新凭据写回 ``config.json`` 持久化。
"""

from __future__ import annotations

import base64
import json
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from . import api, config as config_mod, curl_import
from .paths import CONFIG_FILE


# ---------------------------------------------------------------------------
# JWT 解析与过期判断（仅读 payload，不校验签名——本地诊断用，足够判断是否该刷新）
# ---------------------------------------------------------------------------

def decode_x_token(x_token: str) -> Optional[Dict[str, Any]]:
    """把 X-TOKEN（JWT）的 payload 解码成 dict；不是 JWT 或解码失败返回 None。"""
    if not x_token or x_token.count(".") != 2:
        return None
    try:
        seg = x_token.split(".")[1]
        seg += "=" * (-len(seg) % 4)
        return json.loads(base64.urlsafe_b64decode(seg))
    except Exception:  # noqa: BLE001
        return None


def _coerce_ts(value: Any) -> Optional[int]:
    """把可能是「秒」或「毫秒」的时间戳统一成秒级 int。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v > 1e12:  # 毫秒
        return int(v / 1000)
    if 1e9 < v < 1e12:  # 秒
        return int(v)
    return None


def token_expire_ts(x_token: str) -> Optional[int]:
    """返回 X-TOKEN 的过期时间戳（秒）；无法判断返回 None。

    优先级：token_expire（scys 自定义）> exp（标准 JWT）> xq_gmt_expire。
    """
    payload = decode_x_token(x_token)
    if not payload:
        return None
    for key in ("token_expire", "exp", "xq_gmt_expire"):
        ts = _coerce_ts(payload.get(key))
        if ts:
            return ts
    return None


def needs_refresh(x_token: str, threshold_min: int = 60) -> bool:
    """是否应该主动刷新。

    - X-TOKEN 为空/不是 JWT → True（宁可刷）
    - 距过期不足 threshold_min 分钟 → True
    - 否则 False
    """
    ts = token_expire_ts(x_token)
    if ts is None:
        return True
    return ts - int(time.time()) <= threshold_min * 60


def token_expiry_info(x_token: str) -> Dict[str, Any]:
    """解析 X-TOKEN 的有效期信息，供「登录态有效期预警」判断。

    返回结构：
        {
          "ok": bool,            # 能否解析出过期时间
          "expired": bool,       # 是否已过期
          "remaining_seconds": int,
          "remaining_days": float,
          "expire_iso": str,     # 本地可读到期时间；无法判断为 ""
          "reason": str,         # ok=False 时的原因
        }
    """
    if not x_token:
        return {
            "ok": False, "expired": False, "remaining_seconds": 0,
            "remaining_days": 0.0, "expire_iso": "", "reason": "X-TOKEN 为空",
        }
    ts = token_expire_ts(x_token)
    if ts is None:
        return {
            "ok": False, "expired": False, "remaining_seconds": 0,
            "remaining_days": 0.0, "expire_iso": "",
            "reason": "无法从 X-TOKEN 解析出过期时间（可能不是 JWT）",
        }
    now = int(time.time())
    remaining = ts - now
    return {
        "ok": True,
        "expired": remaining <= 0,
        "remaining_seconds": remaining,
        "remaining_days": remaining / 86400.0,
        "expire_iso": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M"),
        "reason": "",
    }


# ---------------------------------------------------------------------------
# 刷新请求构建
# ---------------------------------------------------------------------------

def _get_json_path(obj: Any, path: str) -> Any:
    cur: Any = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _build_refresh_request(
    scys: Dict[str, Any]
) -> Tuple[str, Dict[str, Any], str]:
    """根据 config 构造刷新请求，返回 (url, headers, body_str)。"""
    r: Dict[str, Any] = scys.get("refresh") or {}
    current_token = (scys.get("x_token") or "").strip()
    current_cookie = (scys.get("cookie") or "").strip()

    if r.get("curl"):
        parsed = curl_import.parse_curl(r["curl"])
        url = parsed["url"]
        headers: Dict[str, Any] = dict(parsed["headers"])
        body = parsed["body"]
        # 把捕获到的旧 token 替换成当前 token（覆盖 header 与 body）
        old_tok = (headers.get("X-TOKEN") or "").strip()
        if old_tok and current_token and old_tok != current_token:
            body = body.replace(old_tok, current_token)
            for k in list(headers.keys()):
                if str(headers[k]).strip() == old_tok:
                    headers[k] = current_token
        if current_token:
            headers["X-TOKEN"] = current_token
        if current_cookie:
            headers["Cookie"] = current_cookie
        return url, headers, body

    # 手动模式
    url = (r.get("url") or "").strip()
    if not url:
        base = scys.get("api_url") or "https://scys.com"
        url = base.rsplit("/", 1)[0] + "/refresh"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "X-Device-Type": "pc",
        "Origin": "https://scys.com",
        "Referer": "https://scys.com/meeting",
        "User-Agent": scys.get("user_agent") or api.DEFAULT_UA,
    }
    if current_token:
        headers["X-TOKEN"] = current_token
    if current_cookie:
        headers["Cookie"] = current_cookie
    for k, v in (r.get("extra_headers") or {}).items():
        if v:
            headers[str(k)] = str(v)
    body_tmpl = r.get("body") or {}
    body_str = json.dumps(body_tmpl, ensure_ascii=False)
    if current_token:
        body_str = body_str.replace("<x_token>", current_token)
    return url, headers, body_str


def _merge_cookie(existing: str, set_cookie: str) -> str:
    """把响应里的 Set-Cookie 按 name 合并进现有 Cookie 头。"""
    jars: Dict[str, str] = {}
    for part in (set_cookie or "").split(","):
        seg = part.split(";")[0].strip()
        if "=" in seg:
            name, _, value = seg.partition("=")
            name = name.strip()
            jars[name] = f"{name}={value.strip()}"
    if not jars:
        return existing
    ex: Dict[str, str] = {}
    for c in (existing or "").split(";"):
        c = c.strip()
        if "=" in c:
            n, _, v = c.partition("=")
            ex[n.strip()] = c
    ex.update(jars)
    return "; ".join(ex.values())


# ---------------------------------------------------------------------------
# 对外：执行一次刷新
# ---------------------------------------------------------------------------

def refresh_token(cfg: Dict[str, Any], logger=None) -> bool:
    """尝试刷新登录态。成功时改写 ``cfg['scys']`` 并持久化 config.json，返回 True。

    失败（未配置 / 网络错 / 响应里取不到新 token）返回 False，不会抛异常。
    """
    log = logger or (lambda m: None)
    scys = cfg["scys"]
    r: Dict[str, Any] = scys.get("refresh") or {}
    if not (r.get("enabled") or r.get("curl") or r.get("url")):
        log("未启用自动刷新：scys.refresh 未配置（缺 curl/url）。请先在配置里填入刷新请求的 cURL。")
        return False

    try:
        url, headers, body = _build_refresh_request(scys)
    except ValueError as exc:
        log(f"✗ 刷新请求构造失败：{exc}")
        return False
    if not url:
        log("✗ 刷新请求缺少 URL。")
        return False

    log(f"尝试刷新登录态：{url}")
    timeout = int(scys.get("timeout", 20))
    try:
        data = body.encode("utf-8") if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        send_headers = api._ascii_safe_headers(headers)
        req = urllib.request.Request(url, data=data, headers=send_headers, method=(r.get("method") or "POST"))
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            text = api._decode_body(resp)
            set_cookie = ", ".join(resp.headers.get_all("Set-Cookie") or [])
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        log(f"✗ 刷新失败（HTTP {exc.code}）：{detail}")
        return False
    except Exception as exc:  # noqa: BLE001
        log(f"✗ 刷新请求异常：{exc}")
        return False

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        log("✗ 刷新响应不是 JSON，无法提取新 token。")
        return False

    token_path = (r.get("token_path") or "data.token").strip()
    new_token = _get_json_path(payload, token_path)
    if not new_token:
        log(f"✗ 在响应路径 '{token_path}' 未找到新 X-TOKEN。请按实际响应调整 token_path。")
        return False
    new_token = str(new_token).strip()

    new_cookie = ""
    cookie_path = (r.get("cookie_path") or "").strip()
    if cookie_path:
        new_cookie = _get_json_path(payload, cookie_path) or ""
    if not new_cookie and set_cookie:
        new_cookie = _merge_cookie(scys.get("cookie", ""), set_cookie)

    scys["x_token"] = new_token
    if new_cookie:
        scys["cookie"] = new_cookie
    config_mod.save_config(cfg)
    extra = " + Cookie" if new_cookie else ""
    log(f"✓ 登录态已刷新并写入 config.json（X-TOKEN{extra}）。")
    return True


def has_refresh_config(cfg: Dict[str, Any]) -> bool:
    r: Dict[str, Any] = (cfg.get("scys") or {}).get("refresh") or {}
    return bool(r.get("enabled") or r.get("curl") or r.get("url"))
