#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生财有术(scys.com)成都聚会监控 —— 命令行入口。

常用用法：
    python monitor.py --once            # 检查一次（定时任务调用的就是这个）
    python monitor.py --loop            # 前台常驻循环
    python monitor.py --test            # 只测试接口连通性，不推送
    python monitor.py --test-push       # 发一条测试消息到微信
    python monitor.py --daily           # 立即发送每日早报
    python monitor.py --refresh         # 手动触发一次登录态刷新
    python monitor.py --check-token     # 检查 X-TOKEN 剩余有效期，必要时微信预警
    python monitor.py --list-seen       # 查看本地已见记录
    python monitor.py --forget <ID>     # 从已见记录中移除某条（验收用）
    python monitor.py --forget-latest   # 移除最近记录的一条（验收用）
    python monitor.py --import-curl f   # 从 cURL 文本文件导入接口配置
"""

from __future__ import annotations

import argparse
import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from scys_monitor import config as config_mod  # noqa: E402
from scys_monitor import auth, core, curl_import, notify, scheduler  # noqa: E402
from scys_monitor.store import SeenStore  # noqa: E402


def _force_utf8_stdout() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            try:
                setattr(
                    sys,
                    stream_name,
                    io.TextIOWrapper(stream.buffer, encoding="utf-8", errors="replace"),
                )
            except Exception:  # noqa: BLE001
                pass


def cmd_once(cfg, args) -> int:
    log = core.make_logger()
    problems = config_mod.validate(cfg)
    if problems and not args.dry_run:
        for p in problems:
            log(f"配置不完整：{p}")
        log("请先运行「1-打开配置面板.bat」补全配置。")
        return 2
    try:
        result = core.run_once(cfg, logger=log, dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001
        log(f"运行出错：{exc}")
        return 1
    log("本轮结束。")
    return 0 if not result.get("error") else 1


def cmd_loop(cfg, args) -> int:
    log = core.make_logger()
    interval = max(1, int(cfg["monitor"].get("interval_minutes", 12)))
    log(f"进入常驻模式，每 {interval} 分钟检查一次。按 Ctrl+C 退出。")
    while True:
        try:
            core.run_once(cfg, logger=log, dry_run=args.dry_run)
        except KeyboardInterrupt:
            log("已手动退出。")
            return 0
        except Exception as exc:  # noqa: BLE001
            log(f"本轮出错（不影响下一轮）：{exc}")
        try:
            time.sleep(interval * 60)
        except KeyboardInterrupt:
            log("已手动退出。")
            return 0


def cmd_test(cfg, _args) -> int:
    log = core.make_logger()
    try:
        core.test_connection(cfg, logger=log)
    except Exception as exc:  # noqa: BLE001
        log(f"测试失败：{exc}")
        return 1
    return 0


def cmd_daily(cfg, _args) -> int:
    log = core.make_logger()
    problems = config_mod.validate(cfg)
    if problems:
        for p in problems:
            log(f"配置不完整：{p}")
        return 2
    try:
        core.daily_summary(cfg, logger=log)
    except Exception as exc:  # noqa: BLE001
        log(f"每日早报出错：{exc}")
        return 1
    # 额度不足 / 已关闭属于正常情况，不算失败
    return 0


def cmd_refresh(cfg, _args) -> int:
    log = core.make_logger()
    if not auth.has_refresh_config(cfg):
        log("尚未配置自动刷新：请在配置里填入 scys.refresh.curl（浏览器「刷新 token 请求」的 cURL）。")
        log("配置方法见 使用说明.md 第 7 步。")
        return 2
    try:
        ok = auth.refresh_token(cfg, logger=log)
    except Exception as exc:  # noqa: BLE001
        log(f"刷新过程出错：{exc}")
        return 1
    return 0 if ok else 1


def cmd_check_token(cfg, _args) -> int:
    log = core.make_logger()
    res = core.check_token_expiry(cfg, logger=log)
    if res.get("warn"):
        if res.get("sent"):
            log("已推送登录态有效期预警到微信，请按提示重导 cURL。")
        else:
            log("检测到登录态临近过期，但微信推送失败，请手动查看日志或重导 cURL。")
    else:
        info = res.get("info", {})
        if info.get("ok"):
            log(f"登录态有效期正常：剩余约 {info.get('remaining_days', 0):.1f} 天（到期 {info.get('expire_iso', '')}）。")
        else:
            log(f"无法解析登录态有效期：{info.get('reason', '')}（请检查 X-TOKEN 是否填写）。")
    return 0


def cmd_test_push(cfg, _args) -> int:
    log = core.make_logger()
    demo = {
        "id": "0",
        "name": "【测试】这是一条来自成都聚会监控的测试推送",
        "start_ts": int(time.time()) + 86400 * 3,
        "join_cnt": 16,
        "stock": 30,
        "organizer": "小小安",
        "region": "四川省 成都市 武侯区",
        "place": "某某咖啡馆",
        "signup_end_ts": int(time.time()) + 86400 * 2,
        "url": "https://scys.com/meeting",
    }
    message = notify.render_message(cfg, [demo])
    try:
        notify.send(cfg, message["title"], message["content"])
    except notify.PushError as exc:
        log(f"测试推送失败：{exc}")
        return 1
    channel = (cfg.get("push") or {}).get("channel") or "pushplus"
    label = "Server酱" if channel == "serverchan" else "微信 PushPlus"
    log(f"测试推送已发送，请查看{label}。")
    return 0


def cmd_list_seen(_cfg, args) -> int:
    store = SeenStore()
    rows = store.recent(limit=args.limit)
    if not rows:
        print("本地还没有任何已见记录。")
        return 0
    print(f"共 {len(store.seen)} 条已见记录，最近 {len(rows)} 条：")
    for row in rows:
        pushed = row.get("pushed_at") or "未推送"
        print(
            f"  [{row['id']}] {row.get('name', '')} | 开始 {notify.fmt_time(row.get('start_ts', 0))} "
            f"| 首次见于 {row.get('first_seen', '?')} | 推送 {pushed}"
        )
    return 0


def cmd_forget(_cfg, args) -> int:
    store = SeenStore()
    if args.forget_latest:
        rows = store.recent(limit=1)
        if not rows:
            print("已见记录为空，无需移除。")
            return 0
        ids = [rows[0]["id"]]
    else:
        ids = args.forget
    removed = store.forget(ids)
    store.save()
    if removed:
        print("已从已见记录中移除：" + "、".join(removed))
        print("现在运行「立即检查一次」，这些聚会会被当成新增重新推送（前提是开始时间在未来）。")
    else:
        print("这些 ID 本来就不在已见记录里：" + "、".join(str(i) for i in ids))
    return 0


def cmd_import_curl(cfg, args) -> int:
    path = Path(args.import_curl)
    if not path.exists():
        print(f"文件不存在：{path}")
        return 1
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        summary = curl_import.apply_to_config(cfg, text)
    except ValueError as exc:
        print(f"解析失败：{exc}")
        return 1
    config_mod.save_config(cfg)
    print("已导入配置：")
    print(f"  接口地址：{summary['url']}")
    print(f"  Cookie：{'已写入' if summary['cookie'] else '未找到'}")
    print(f"  X-TOKEN：{'已写入' if summary['x_token'] else '未找到'}")
    if summary.get("city"):
        print(f"  城市参数：{summary['city']}")
    return 0


def cmd_task(_cfg, args) -> int:
    t = args.task
    if t in ("install", "uninstall", "status", "run"):
        if t == "install":
            ok, msg = scheduler.install(args.interval)
        elif t == "uninstall":
            ok, msg = scheduler.uninstall()
        elif t == "run":
            ok, msg = scheduler.run_now()
        else:
            ok, msg = scheduler.status()
    elif t.startswith("daily-"):
        sub = t[len("daily-"):]
        hour = int((_cfg.get("monitor") or {}).get("daily_hour", 9) or 9)
        if sub == "install":
            ok, msg = scheduler.install_daily(hour)
        elif sub == "uninstall":
            ok, msg = scheduler.uninstall_daily()
        elif sub == "run":
            ok, msg = scheduler.run_daily()
        else:
            ok, msg = scheduler.daily_status()
    else:
        ok, msg = scheduler.status()
    print(msg)
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="生财有术 scys.com 成都聚会监控推送工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument("--once", action="store_true", help="检查一次后退出（默认行为）")
    g.add_argument("--loop", action="store_true", help="前台常驻，按间隔循环检查")
    g.add_argument("--test", action="store_true", help="只测试接口连通性，不推送")
    g.add_argument("--test-push", action="store_true", help="发送一条测试推送到微信")
    g.add_argument("--daily", action="store_true", help="立即发送每日早报（每天 9 点定时任务调用的也是它）")
    g.add_argument("--refresh", action="store_true", help="手动触发一次登录态刷新（需先在配置里填 scys.refresh.curl）")
    g.add_argument("--check-token", action="store_true", help="检查 X-TOKEN 剩余有效期，必要时推送微信预警")
    g.add_argument("--list-seen", action="store_true", help="列出本地已见记录")
    g.add_argument("--forget", nargs="+", metavar="ID", help="从已见记录中移除指定聚会 ID")
    g.add_argument("--forget-latest", action="store_true", help="移除最近记录的一条聚会 ID")
    g.add_argument("--import-curl", metavar="FILE", help="从 cURL 文本文件导入接口配置")
    g.add_argument(
        "--task",
        choices=[
            "install", "uninstall", "status", "run",
            "daily-install", "daily-uninstall", "daily-status", "daily-run",
        ],
        help="管理 Windows 定时任务（含每日早报 daily-*）",
    )
    p.add_argument("--dry-run", action="store_true", help="演练模式：走完全部流程但不真的推送")
    p.add_argument("--interval", type=int, default=None, help="定时任务间隔分钟数")
    p.add_argument("--limit", type=int, default=20, help="--list-seen 显示条数")
    return p


def main(argv=None) -> int:
    _force_utf8_stdout()
    args = build_parser().parse_args(argv)

    cfg = config_mod.load_config()
    if args.interval is None:
        args.interval = int(cfg["monitor"].get("interval_minutes", 12))

    if args.test:
        return cmd_test(cfg, args)
    if args.test_push:
        return cmd_test_push(cfg, args)
    if args.daily:
        return cmd_daily(cfg, args)
    if args.refresh:
        return cmd_refresh(cfg, args)
    if args.check_token:
        return cmd_check_token(cfg, args)
    if args.list_seen:
        return cmd_list_seen(cfg, args)
    if args.forget or args.forget_latest:
        return cmd_forget(cfg, args)
    if args.import_curl:
        return cmd_import_curl(cfg, args)
    if args.task:
        return cmd_task(cfg, args)
    if args.loop:
        return cmd_loop(cfg, args)
    return cmd_once(cfg, args)


if __name__ == "__main__":
    raise SystemExit(main())
