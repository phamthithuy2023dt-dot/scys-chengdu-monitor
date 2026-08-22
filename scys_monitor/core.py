"""监控主流程。

一轮检查的完整链路：
    拉取成都聚会列表 → 与本地已见记录比对 → 过滤掉开始时间已过的
    → PushPlus 推送 → 把已推送的 ID 写回本地记录
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from . import api, auth, notify
from .paths import LOG_FILE, ensure_dirs
from .store import DailyQuota, SeenStore

Logger = Callable[[str], None]


def make_logger(extra: Optional[Logger] = None, to_file: bool = True) -> Logger:
    ensure_dirs()

    def _log(message: str) -> None:
        line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}"
        try:
            print(line, flush=True)
        except (UnicodeEncodeError, OSError):
            pass
        if to_file:
            try:
                with open(LOG_FILE, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        if extra:
            extra(line)

    return _log


def _is_future(meeting: Dict[str, Any], now_ts: int) -> bool:
    start = meeting.get("start_ts", 0)
    # 时间字段缺失时保守放行，宁可多推一条也不漏
    return (not start) or start > now_ts


def _fetch_with_refresh(cfg: Dict[str, Any], logger: Logger):
    """拉成都聚会列表。

    若因登录态失效（HTTP 401/403）失败，先尝试 ``auth.refresh_token`` 自动续期，
    成功则用新凭据原地重试一次；刷新失败或未配置则原样抛出，由上层提示人工重导。
    """
    try:
        return api.fetch_meetings(cfg["scys"], logger=logger)
    except api.ScysError as exc:
        msg = str(exc)
        if "401" in msg or "403" in msg:
            logger("检测到登录态失效，尝试自动刷新登录态 …")
            if auth.refresh_token(cfg, logger):
                return api.fetch_meetings(cfg["scys"], logger=logger)
        raise


def run_once(
    cfg: Dict[str, Any],
    logger: Optional[Logger] = None,
    dry_run: bool = False,
    store: Optional[SeenStore] = None,
) -> Dict[str, Any]:
    log = logger or make_logger()
    store = store or SeenStore()
    monitor_cfg = cfg["monitor"]
    now_ts = int(time.time())

    log("开始检查成都聚会 …")
    meetings, debug = _fetch_with_refresh(cfg, log)
    log(
        f"抓取完成：接口 total={debug.get('total', 0)}，"
        f"本地命中成都 {len(meetings)} 条（city 参数用的是「{debug.get('city_used') or '全国'}」）"
    )

    result: Dict[str, Any] = {
        "fetched": len(meetings),
        "new": [],
        "expired_skipped": [],
        "pushed": [],
        "baseline": False,
        "debug": debug,
        "error": None,
    }

    if not meetings:
        log("本轮没有拿到任何成都聚会（可能确实没有，也可能是登录态失效）。")
        return result

    # 首次运行：只建立基线，不推送历史存量
    if store.is_empty() and monitor_cfg.get("first_run_silent", True):
        store.mark_many(meetings, pushed=False)
        store.save()
        result["baseline"] = True
        log(f"首次运行，已把当前 {len(meetings)} 条聚会记为「已见过」作为基线，本轮不推送。")
        log("从下一轮开始，只要出现新聚会就会推送到微信。")
        return result

    fresh = [m for m in meetings if not store.has(m["id"])]
    if not fresh:
        log("没有发现新聚会。")
        return result

    log(f"发现 {len(fresh)} 条从未见过的聚会：")
    for m in fresh:
        log(f"  - [{m['id']}] {m['name']} / {notify.fmt_time(m['start_ts'])}")

    if monitor_cfg.get("only_future", True):
        future = [m for m in fresh if _is_future(m, now_ts)]
        expired = [m for m in fresh if not _is_future(m, now_ts)]
    else:
        future, expired = list(fresh), []

    result["new"] = fresh
    result["expired_skipped"] = expired

    for m in expired:
        log(f"  × 跳过已过期：[{m['id']}] {m['name']}（{notify.fmt_time(m['start_ts'])}）")
        store.mark(m, pushed=False)

    if not future:
        store.save()
        log("新聚会都是已过期的，无需推送。")
        return result

    future.sort(key=lambda m: m.get("start_ts") or 0)
    limit = int(monitor_cfg.get("max_push_per_run", 5) or 0)
    run_limited = future[:limit] if limit > 0 else future
    deferred = future[len(run_limited):]

    # 每日额度（与早报共享 max_push_per_day 配额，默认 5 条/天：
    # 早报固定占 1 条，实时推送最多用 4 条）
    max_day = int(monitor_cfg.get("max_push_per_day", 5) or 0)
    send_now = run_limited
    dropped = []
    quota = DailyQuota()
    if max_day > 0:
        can = quota.remaining(max_day)
        if can < len(run_limited):
            send_now = run_limited[:can]
            dropped = run_limited[can:]

    if dry_run:
        message = notify.render_message(cfg, send_now)
        log(f"[演练模式] 本应推送 {len(send_now)} 条，标题：{message['title']}")
        if dropped:
            log(f"[演练模式] 另有 {len(dropped)} 条因今日推送额度已满（{max_day} 条/天）将被丢弃。")
        result["pushed"] = []
        store.save()
        return result

    pushed_ok: List[Dict[str, Any]] = []
    try:
        if monitor_cfg.get("merge_push", True):
            if send_now:
                message = notify.render_message(cfg, send_now)
                notify.send(cfg, message["title"], message["content"])
                pushed_ok = list(send_now)
                log(f"✓ 已推送到微信：{message['title']}")
        else:
            for m in send_now:
                message = notify.render_message(cfg, [m])
                notify.send(cfg, message["title"], message["content"])
                pushed_ok.append(m)
                log(f"✓ 已推送到微信：{m['name']}")
    except notify.PushError as exc:
        result["error"] = str(exc)
        log(f"✗ 推送失败：{exc}")
        log("  未推送成功的聚会不会写入已见记录，下一轮会自动重试。")
    else:
        # 发送成功才记账：扣减每日额度，并把「超额丢弃」的记为已见（不重试）
        if max_day > 0 and pushed_ok:
            quota.record(len(pushed_ok))
        if dropped:
            log(
                f"今日推送额度已满（{max_day} 条/天），以下 {len(dropped)} 场未开始聚会不再推送（直接丢弃）："
            )
            for m in dropped:
                log(f"  × [{m['id']}] {m['name']}")
            store.mark_many(dropped, pushed=False)
        store.mark_many(pushed_ok, pushed=True)
        result["pushed"] = pushed_ok
        if deferred:
            log(f"本轮限流，还有 {len(deferred)} 条新聚会留到下一轮推送。")

    store.save()
    return result


def test_connection(cfg: Dict[str, Any], logger: Optional[Logger] = None) -> Dict[str, Any]:
    """只拉取不推送，用于「测试连接」按钮。"""
    log = logger or make_logger()
    log("正在测试 scys.com 接口连通性与登录态 …")
    meetings, debug = _fetch_with_refresh(cfg, log)
    log(f"接口正常。成都聚会命中 {len(meetings)} 条，接口 total={debug.get('total', 0)}")

    now_ts = time.time()
    future = [m for m in meetings if _is_future(m, now_ts)]
    if future:
        log(f"  其中 {len(future)} 场尚未开始（仅展示前 3 场，历史存量不列出）：")
        for m in future[:3]:
            log(
                f"  · [{m['id']}] {m['name']} | {notify.fmt_time(m['start_ts'])} | "
                f"{m['organizer']} | {notify.fmt_quota(m)}"
            )
        if len(future) > 3:
            log(f"  · … 还有 {len(future) - 3} 场未展示")
    else:
        log("  全部为历史存量聚会（首次运行将自动建基线，不会推送）。")
    if debug.get("top_city"):
        names = [str(c.get("label") or c.get("city") or c) for c in debug["top_city"][:12]]
        log("  接口返回的热门城市写法：" + "、".join(names))
    return {"meetings": meetings, "debug": debug}


def check_token_expiry(
    cfg: Dict[str, Any], logger: Optional[Logger] = None, warn_days: Optional[int] = None
) -> Dict[str, Any]:
    """检查登录态（X-TOKEN）剩余有效期，必要时推送微信预警。

    这是「过期前一天提醒」功能：每天早报时刻（以及手动 ``--check-token``）顺带跑一次。
    若 X-TOKEN 已过期，或剩余不足 ``warn_days`` 天（默认取 monitor.token_warn_days，默认 1），
    就推一条微信提醒重导 cURL，避免监控在无人察觉时静默失效。

    注意：scys 的 Cookie 会话只有几小时寿命，但 X-TOKEN 是约 11 天的 JWT，
    这里监控的是 X-TOKEN（客户端唯一能解析、可预测过期的时间）。真正的 Cookie 一旦几小时过期，
    拉接口会先报 401，届时仍会走「401 提示人工重导」的链路。

    返回结构：{"warn": bool, "info": dict, "sent": bool, "reason": str}
    """
    log = logger or make_logger()
    monitor_cfg = cfg["monitor"]
    if warn_days is None:
        warn_days = int(monitor_cfg.get("token_warn_days", 1) or 1)
    warn_days = int(warn_days)

    x_token = (cfg.get("scys") or {}).get("x_token") or ""
    info = auth.token_expiry_info(x_token)

    if not info["ok"]:
        log(f"登录态预警跳过：{info['reason']}（不推送，避免噪音）。")
        return {"warn": False, "info": info, "sent": False, "reason": info["reason"]}

    should_warn = bool(info["expired"]) or (info["remaining_days"] <= warn_days)
    if not should_warn:
        log(f"登录态有效期正常：剩余约 {info['remaining_days']:.1f} 天（到期 {info['expire_iso']}）。")
        return {"warn": False, "info": info, "sent": False, "reason": "ok"}

    msg = notify.build_token_warning(cfg, info, warn_days)
    try:
        notify.send(cfg, msg["title"], msg["content"])
        log(f"⚠ 已推送登录态有效期预警：{msg['title']}")
        return {"warn": True, "info": info, "sent": True, "reason": ""}
    except notify.PushError as exc:
        log(f"✗ 登录态预警推送失败：{exc}")
        return {"warn": True, "info": info, "sent": False, "reason": str(exc)}


def daily_summary(cfg: Dict[str, Any], logger: Optional[Logger] = None) -> Dict[str, Any]:
    """每天固定推送一条「当日未开始聚会汇总」（早报）。

    与实时推送共享每日额度 max_push_per_day：早报固定占 1 条，
    实时推送最多用 剩余条数。额度不足时早报不发送并记录日志。

    无论早报是否开启，都会先跑一次「登录态有效期预警」check_token_expiry：
    若 X-TOKEN 已过期或剩余不足 monitor.token_warn_days 天，会推一条微信提醒
    重导 cURL——这比早报更关键，所以即使关掉早报也会执行。
    """
    log = logger or make_logger()
    monitor_cfg = cfg["monitor"]

    # 先检查登录态有效期（即使关闭早报也要提醒，这是比早报更关键的告警）
    check_token_expiry(cfg, logger=log)

    if not monitor_cfg.get("daily_summary", True):
        log("每日早报已关闭（monitor.daily_summary=false），跳过。")
        return {"sent": False, "skipped": True}

    hour = int(monitor_cfg.get("daily_hour", 9) or 9)
    date_str = time.strftime("%Y-%m-%d")
    log(f"生成每日早报（每天 {hour}:00 固定推送）…")

    meetings, debug = _fetch_with_refresh(cfg, log)
    now_ts = int(time.time())
    future = [m for m in meetings if _is_future(m, now_ts)]
    future.sort(key=lambda m: m.get("start_ts") or 0)

    max_day = int(monitor_cfg.get("max_push_per_day", 5) or 0)
    quota = DailyQuota()
    if max_day > 0 and not quota.can_push(max_day, 1):
        log(f"今日推送额度已满（{max_day} 条/天），每日早报未发送。")
        return {"sent": False, "reason": "quota"}

    msg = notify.build_daily_summary(cfg, future, date_str=date_str)
    try:
        notify.send(cfg, msg["title"], msg["content"])
    except notify.PushError as exc:
        log(f"✗ 每日早报推送失败：{exc}")
        return {"sent": False, "reason": str(exc)}

    if max_day > 0:
        quota.record(1)
    log(f"✓ 每日早报已推送，共 {len(future)} 场未开始聚会。")
    return {"sent": True, "count": len(future)}
