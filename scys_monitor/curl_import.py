"""把浏览器 F12 里「Copy as cURL」复制出来的命令解析成配置。

支持 Chrome/Edge 的 bash 与 cmd 两种 Copy as cURL 格式。
用户不需要懂命令行，直接整段粘贴即可。
"""

from __future__ import annotations

import json
import re
import shlex
from typing import Any, Dict, List


def _normalize(text: str) -> str:
    text = text.strip()
    # 去掉换行续行符：bash 用 \，PowerShell 用 `，cmd 用 ^
    text = re.sub(r"\\\s*\r?\n", " ", text)
    text = re.sub(r"`\s*\r?\n", " ", text)
    text = re.sub(r"\^\s*\r?\n", " ", text)
    text = re.sub(r"\r?\n", " ", text)
    # cmd 版本用双引号包裹，内部用 ^" 转义
    text = text.replace('^"', '"')
    return text


def _tokenize(text: str) -> List[str]:
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        # 引号不配对时退回非 posix 模式，并手动剥掉外层引号
        tokens = shlex.split(text, posix=False)
        cleaned = []
        for tok in tokens:
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in "\"'":
                tok = tok[1:-1]
            cleaned.append(tok)
        return cleaned


def parse_curl(text: str) -> Dict[str, Any]:
    """返回 {url, headers, cookie, body}。解析失败时抛 ValueError。"""
    tokens = _tokenize(_normalize(text))
    if not tokens or "curl" not in tokens[0].lower():
        raise ValueError("这段内容看起来不是 cURL 命令，请在 F12 的 Network 面板右键请求 → Copy → Copy as cURL")

    url = ""
    headers: Dict[str, str] = {}
    cookie = ""
    body = ""

    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-H", "--header") and i + 1 < len(tokens):
            i += 1
            raw = tokens[i]
            if ":" in raw:
                key, value = raw.split(":", 1)
                key, value = key.strip(), value.strip()
                if key.lower() == "cookie":
                    cookie = value
                else:
                    headers[key] = value
        elif tok in ("-b", "--cookie") and i + 1 < len(tokens):
            i += 1
            cookie = tokens[i]
        elif tok in ("--data-raw", "--data", "-d", "--data-binary") and i + 1 < len(tokens):
            i += 1
            body = tokens[i]
        elif tok in ("-X", "--request", "--compressed", "--location", "-L", "-s", "--silent"):
            if tok in ("-X", "--request"):
                i += 1
        elif tok.startswith("http://") or tok.startswith("https://"):
            url = tok
        i += 1

    if not url:
        raise ValueError("没能从这段 cURL 里找到请求地址（URL）")
    return {"url": url, "headers": headers, "cookie": cookie, "body": body}


IGNORED_HEADERS = {
    "content-type",
    "accept",
    "accept-encoding",
    "accept-language",
    "content-length",
    "host",
    "connection",
    "origin",
    "referer",
    "user-agent",
    "cookie",
    "sec-fetch-dest",
    "sec-fetch-mode",
    "sec-fetch-site",
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
    "priority",
    "x-device-type",
}


def apply_to_config(cfg: Dict[str, Any], curl_text: str) -> Dict[str, Any]:
    """把 cURL 中的 URL / Cookie / X-TOKEN / 城市参数写进配置，返回改动摘要。"""
    parsed = parse_curl(curl_text)
    scys = cfg["scys"]
    summary: Dict[str, Any] = {"url": parsed["url"], "cookie": False, "x_token": False, "city": None}

    scys["api_url"] = parsed["url"]

    if parsed["cookie"]:
        scys["cookie"] = parsed["cookie"]
        summary["cookie"] = True

    extra: Dict[str, str] = {}
    for key, value in parsed["headers"].items():
        low = key.lower()
        if low == "x-token":
            scys["x_token"] = value
            summary["x_token"] = bool(value)
        elif low == "user-agent":
            scys["user_agent"] = value
        elif low not in IGNORED_HEADERS:
            extra[key] = value
    if extra:
        scys["extra_headers"] = extra

    if parsed["body"]:
        try:
            body = json.loads(parsed["body"])
        except json.JSONDecodeError:
            body = None
        if isinstance(body, dict):
            form = body.get("form") or {}
            if isinstance(form, dict):
                city = str(form.get("city") or "").strip()
                if city and city != "全国":
                    scys["city"] = city
                    summary["city"] = city
                if form.get("province"):
                    scys["province"] = form["province"]
                if form.get("not_type"):
                    scys["not_type"] = str(form["not_type"])
            if body.get("orderBy"):
                scys["order_by"] = body["orderBy"]
            if body.get("perPage"):
                try:
                    scys["per_page"] = max(10, int(body["perPage"]))
                except (TypeError, ValueError):
                    pass

    return summary
