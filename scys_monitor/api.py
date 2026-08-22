"""scys.com 聚会列表接口访问层。

接口来源（通过前端 JS bundle 逆向确认）：
    POST https://scys.com/search/party/list
    请求体：{"form": {...}, "orderBy": "default", "page": 1, "perPage": 20}
    鉴权：Cookie（withCredentials）+ 请求头 X-TOKEN（前端取自 localStorage["__user_token.v3"]）

返回体（去掉外层信封后）：
    {
      "items": [ { id, name, time, join_cnt, stock, province, city, district,
                   place, xq_group_number, type, setting: {...} }, ... ],
      "total": 123,
      "extra": { "user": { "<xq_group_number>": {"name": "...", ...} }, ... }
    }
"""

from __future__ import annotations

import gzip
import json
import ssl
import urllib.error
import urllib.request
import zlib
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class ScysError(Exception):
    """接口调用失败时抛出，message 为面向用户的中文提示。"""


def _build_headers(scys_cfg: Dict[str, Any]) -> Dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Origin": "https://scys.com",
        "Referer": "https://scys.com/meeting",
        "User-Agent": scys_cfg.get("user_agent") or DEFAULT_UA,
        "X-Device-Type": "pc",
        "X-TOKEN": scys_cfg.get("x_token", "") or "",
    }
    cookie = (scys_cfg.get("cookie") or "").strip()
    if cookie:
        headers["Cookie"] = cookie
    for key, value in (scys_cfg.get("extra_headers") or {}).items():
        if value:
            headers[str(key)] = str(value)
    return headers


def _ascii_safe_headers(headers: Dict[str, str]) -> Dict[str, Any]:
    """HTTP 请求头必须是 ASCII。若某个头的值含非 ASCII 字符（例如 Cookie
    里的前端缓存字段 ``"city":"成都市"``），urllib/http.client 发送时会用
    latin-1 编码，遇到中文就报
    ``'latin-1' codec can't encode characters ...`` 错误。

    这里把含非 ASCII 的头值转成 UTF-8 字节，与浏览器「直接发送原始字节」
    的行为一致：既不丢失任何字符，也不改变鉴权所需的 cookie 内容。
    """
    out: Dict[str, Any] = {}
    for key, value in headers.items():
        if isinstance(value, str) and any(ord(ch) > 126 for ch in value):
            out[key] = value.encode("utf-8")
        else:
            out[key] = value
    return out


def _decode_body(resp) -> str:
    raw = resp.read()
    encoding = (resp.headers.get("Content-Encoding") or "").lower()
    if "gzip" in encoding:
        raw = gzip.decompress(raw)
    elif "deflate" in encoding:
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            raw = zlib.decompress(raw, -zlib.MAX_WBITS)
    return raw.decode("utf-8", errors="replace")


def _unwrap(payload: Any) -> Dict[str, Any]:
    """脱掉 {status:0, data:{...}} 这层信封。"""
    if not isinstance(payload, dict):
        raise ScysError("接口返回格式异常，不是合法的 JSON 对象")

    if "items" in payload:
        return payload

    status = payload.get("status")
    if status not in (None, 0):
        msg = payload.get("msg") or payload.get("message") or "未知错误"
        raise ScysError(f"接口返回错误（status={status}）：{msg}")

    data = payload.get("data")
    if isinstance(data, dict):
        return data
    raise ScysError("接口返回中找不到 items 字段，接口结构可能已变更")


def _post(url: str, headers: Dict[str, str], body: Dict[str, Any], timeout: int) -> Dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = _ascii_safe_headers(headers)
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            text = _decode_body(resp)
    except urllib.error.HTTPError as exc:  # noqa: PERF203
        if exc.code in (401, 403):
            raise ScysError(
                f"登录态失效（HTTP {exc.code}）。请重新登录 scys.com 并更新 Cookie / X-TOKEN。"
            ) from exc
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        raise ScysError(f"接口返回 HTTP {exc.code}。{detail}") from exc
    except urllib.error.URLError as exc:
        raise ScysError(f"网络请求失败：{exc.reason}") from exc

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        head = text.strip()[:200]
        raise ScysError(f"接口返回的不是 JSON（可能被重定向到登录页）：{head}") from exc
    return _unwrap(payload)


def fetch_page(
    scys_cfg: Dict[str, Any],
    page: int = 1,
    city: Optional[str] = None,
) -> Dict[str, Any]:
    """拉取一页聚会列表，返回已脱信封的 dict。"""
    city_value = scys_cfg.get("city", "") if city is None else city
    if city_value == "全国":
        city_value = ""

    form: Dict[str, Any] = {
        "province": scys_cfg.get("province", "") or "",
        "city": city_value or "",
        "district": scys_cfg.get("district", "") or "",
        "time": "",
    }
    if scys_cfg.get("not_type"):
        form["not_type"] = str(scys_cfg["not_type"])

    body = {
        "form": form,
        "orderBy": scys_cfg.get("order_by", "default") or "default",
        "page": int(page),
        "perPage": int(scys_cfg.get("per_page", 20)),
    }
    return _post(
        scys_cfg["api_url"],
        _build_headers(scys_cfg),
        body,
        int(scys_cfg.get("timeout", 20)),
    )


def _organizer_name(item: Dict[str, Any], user_map: Dict[str, Any]) -> str:
    number = item.get("xq_group_number")
    if number is None:
        return ""
    info = user_map.get(str(number)) or {}
    return str(info.get("name") or "").strip()


def normalize_item(item: Dict[str, Any], user_map: Dict[str, Any]) -> Dict[str, Any]:
    """把接口原始字段整理成推送用的结构。"""

    def _to_int(value: Any) -> int:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return 0

    setting = item.get("setting") or {}
    info_form = setting.get("info_form") or {}
    place_parts = [
        str(item.get("province") or ""),
        str(item.get("city") or ""),
        str(item.get("district") or ""),
    ]
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or "").strip() or "(无标题聚会)",
        "start_ts": _to_int(item.get("time")),
        "join_cnt": _to_int(item.get("join_cnt")),
        "stock": _to_int(item.get("stock")),
        "organizer": _organizer_name(item, user_map) or "未知",
        "province": str(item.get("province") or ""),
        "city": str(item.get("city") or ""),
        "district": str(item.get("district") or ""),
        "place": str(item.get("place") or ""),
        "region": " ".join(p for p in place_parts if p),
        "signup_end_ts": _to_int(info_form.get("gmt_end")),
        "type": _to_int(item.get("type")),
        "url": f"https://scys.com/meeting/detail?id={item.get('id')}",
    }


def _match_city(meeting: Dict[str, Any], keyword: str) -> bool:
    if not keyword:
        return True
    haystack = " ".join(
        [
            meeting.get("province", ""),
            meeting.get("city", ""),
            meeting.get("district", ""),
            meeting.get("place", ""),
        ]
    )
    return keyword in haystack


def fetch_meetings(scys_cfg: Dict[str, Any], logger=None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """按配置抓取成都的聚会列表。

    返回 (聚会列表, 调试信息)。为了防止服务端城市名格式与配置不一致，
    这里会在「配置城市」拿不到结果时自动回退到关键词写法再试一次。
    """
    debug: Dict[str, Any] = {}
    city_candidates: List[str] = []
    for candidate in (scys_cfg.get("city"), scys_cfg.get("city_keyword")):
        candidate = (candidate or "").strip()
        if candidate and candidate not in city_candidates:
            city_candidates.append(candidate)
    if not city_candidates:
        city_candidates = [""]

    keyword = (scys_cfg.get("city_keyword") or "").strip()
    max_pages = max(1, int(scys_cfg.get("max_pages", 3)))

    for city in city_candidates:
        collected: Dict[str, Dict[str, Any]] = {}
        total = 0
        top_city: List[Any] = []
        for page in range(1, max_pages + 1):
            data = fetch_page(scys_cfg, page=page, city=city)
            extra = data.get("extra") or {}
            user_map = extra.get("user") or {}
            if page == 1:
                total = int(data.get("total") or 0)
                top_city = extra.get("top_city") or []
            items = data.get("items") or []
            for raw in items:
                meeting = normalize_item(raw, user_map)
                if meeting["id"]:
                    collected.setdefault(meeting["id"], meeting)
            if logger:
                logger(f"  · city={city or '全国'} 第{page}页 返回 {len(items)} 条 / total={total}")
            if len(items) < int(scys_cfg.get("per_page", 20)):
                break

        meetings = [m for m in collected.values() if _match_city(m, keyword)]
        debug = {
            "city_used": city,
            "total": total,
            "fetched": len(collected),
            "matched": len(meetings),
            "top_city": top_city,
        }
        if meetings:
            return meetings, debug
        if logger:
            logger(f"  · city={city or '全国'} 未匹配到含「{keyword}」的聚会，尝试下一种城市写法")

    return [], debug
