#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生财成都聚会监控 —— 图形配置面板。

双击「1-打开配置面板.bat」即可使用，全程不需要敲命令。
"""

from __future__ import annotations

import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))

from scys_monitor import config as config_mod  # noqa: E402
from scys_monitor import auth, core, curl_import, notify, scheduler  # noqa: E402
from scys_monitor.paths import LOG_FILE, ROOT  # noqa: E402
from scys_monitor.store import SeenStore  # noqa: E402

BG = "#f5f6f8"
CARD = "#ffffff"
FG = "#1f2329"
MUTED = "#8a9099"
ACCENT = "#c0392b"
OK = "#1f9254"
FONT = ("Microsoft YaHei UI", 10)
FONT_B = ("Microsoft YaHei UI", 10, "bold")
FONT_TITLE = ("Microsoft YaHei UI", 15, "bold")
FONT_SMALL = ("Microsoft YaHei UI", 9)

# 下拉框显示名 -> 配置里的值
CHANNEL_MAP = {"PushPlus": "pushplus", "Server酱 Turbo": "serverchan"}
CHANNEL_INV = {v: k for k, v in CHANNEL_MAP.items()}


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = config_mod.load_config()
        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.busy = False
        self.channel_map = CHANNEL_MAP

        root.title("生财有术 · 成都聚会监控")
        root.geometry("980x760")
        root.minsize(880, 660)
        root.configure(bg=BG)

        self._init_style()
        self._build()
        self._load_into_widgets()
        self._pump_logs()
        self.refresh_task_status()
        self.refresh_daily_status()

    # ---------------- 界面 ----------------
    def _init_style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD, relief="flat")
        style.configure("TLabel", background=CARD, foreground=FG, font=FONT)
        style.configure("Bg.TLabel", background=BG, foreground=FG, font=FONT)
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=FONT_SMALL)
        style.configure("Head.TLabel", background=CARD, foreground=FG, font=FONT_B)
        style.configure("TButton", font=FONT, padding=(12, 6))
        style.configure("Accent.TButton", font=FONT_B, padding=(14, 7))
        style.configure("TEntry", fieldbackground="#ffffff", font=FONT)
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", font=FONT, padding=(18, 8))

    def _card(self, parent, title: str, subtitle: str = "") -> ttk.Frame:
        outer = ttk.Frame(parent, style="Card.TFrame")
        outer.pack(fill="x", padx=16, pady=(0, 12))
        inner = ttk.Frame(outer, style="Card.TFrame")
        inner.pack(fill="x", padx=16, pady=14)
        ttk.Label(inner, text=title, style="Head.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(inner, text=subtitle, style="Muted.TLabel", wraplength=880,
                      justify="left").pack(anchor="w", pady=(3, 8))
        return inner

    def _build(self):
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=16, pady=(14, 10))
        tk.Label(header, text="生财有术 · 成都聚会监控", bg=BG, fg=FG, font=FONT_TITLE).pack(side="left")
        self.status_label = tk.Label(header, text="", bg=BG, fg=MUTED, font=FONT_SMALL)
        self.status_label.pack(side="right")

        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=0, pady=0)

        tab_cfg = ttk.Frame(nb)
        tab_run = ttk.Frame(nb)
        nb.add(tab_cfg, text="  配置  ")
        nb.add(tab_run, text="  运行与验收  ")

        self._build_config_tab(tab_cfg)
        self._build_run_tab(tab_run)

        log_wrap = tk.Frame(self.root, bg=BG)
        log_wrap.pack(fill="both", expand=True, padx=16, pady=(4, 12))
        tk.Label(log_wrap, text="运行日志", bg=BG, fg=FG, font=FONT_B).pack(anchor="w", pady=(0, 4))
        self.log_box = scrolledtext.ScrolledText(
            log_wrap, height=12, font=("Consolas", 9), bg="#ffffff", fg="#333333",
            relief="flat", borderwidth=1, wrap="word",
        )
        self.log_box.pack(fill="both", expand=True)
        self.log_box.configure(state="disabled")

    def _build_config_tab(self, parent):
        canvas = tk.Canvas(parent, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        body = ttk.Frame(canvas)
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(win, width=e.width))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))

        # 第一步
        c1 = self._card(
            body,
            "第 1 步 · scys.com 登录凭证",
            "最省事的做法：浏览器登录 scys.com/meeting → 按 F12 → Network → 筛选 Fetch/XHR → "
            "刷新页面 → 找到名为 list 的请求 → 右键 Copy → Copy as cURL(bash) → 点下面的按钮粘贴。",
        )
        btn_row = ttk.Frame(c1, style="Card.TFrame")
        btn_row.pack(fill="x", pady=(0, 10))
        ttk.Button(btn_row, text="① 粘贴 cURL 一键导入（推荐）", style="Accent.TButton",
                   command=self.open_curl_dialog).pack(side="left")
        ttk.Label(btn_row, text="或在下面两栏手动填写", style="Muted.TLabel").pack(side="left", padx=10)

        ttk.Label(c1, text="Cookie（F12 → Network → 请求头里的 cookie 整行）").pack(anchor="w")
        self.cookie_text = tk.Text(c1, height=4, font=("Consolas", 9), wrap="char",
                                   relief="solid", borderwidth=1)
        self.cookie_text.pack(fill="x", pady=(3, 10))

        ttk.Label(c1, text="X-TOKEN（F12 → Application → Local Storage → scys.com → __user_token.v3）").pack(anchor="w")
        self.token_var = tk.StringVar()
        ttk.Entry(c1, textvariable=self.token_var, font=("Consolas", 9)).pack(fill="x", pady=(3, 4))
        ttk.Label(c1, text="两者至少填一个，都填最稳。凭证过期后重新复制一次即可。",
                  style="Muted.TLabel").pack(anchor="w")

        ttk.Label(c1, text="登录态自动刷新 cURL（选填，解决 Cookie 几小时就过期的问题）").pack(anchor="w", pady=(10, 0))
        self.refresh_curl_var = tk.StringVar()
        self.refresh_curl_entry = ttk.Entry(c1, textvariable=self.refresh_curl_var, font=("Consolas", 9))
        self.refresh_curl_entry.pack(fill="x", pady=(3, 2))
        ttk.Label(c1, text="把浏览器里「刷新 token 请求」的 cURL 粘这里；之后监控吃到 401 会自动续期，不必再手动导入。",
                  style="Muted.TLabel").pack(anchor="w")

        # 第二步
        c2 = self._card(
            body,
            "第 2 步 · 微信推送渠道",
            "先在下拉框选推送渠道，再填对应的一项（另一项留空即可）。"
            "Server酱 Turbo 免费版每天 5 条、个人微信直连，日常监控够用；PushPlus 不限条数但需实名。",
        )
        ch_row = ttk.Frame(c2, style="Card.TFrame")
        ch_row.pack(fill="x", pady=(0, 8))
        ttk.Label(ch_row, text="推送渠道").pack(side="left")
        self.channel_var = tk.StringVar()
        ch_combo = ttk.Combobox(
            ch_row, textvariable=self.channel_var,
            values=list(self.channel_map.keys()), state="readonly", width=18,
        )
        ch_combo.pack(side="left", padx=(8, 0))
        ch_combo.bind("<<ComboboxSelected>>", lambda e: self._toggle_channel())

        self.channel_fields = ttk.Frame(c2, style="Card.TFrame")
        self.channel_fields.pack(fill="x")

        self.pushplus_frame = ttk.Frame(self.channel_fields, style="Card.TFrame")
        ttk.Label(
            self.pushplus_frame,
            text="PushPlus token（微信关注 pushplus 公众号 → pushplus.plus 个人中心复制）",
        ).pack(anchor="w")
        self.pushplus_var = tk.StringVar()
        ttk.Entry(self.pushplus_frame, textvariable=self.pushplus_var, font=("Consolas", 9)).pack(
            fill="x", pady=(3, 4))

        self.serverchan_frame = ttk.Frame(self.channel_fields, style="Card.TFrame")
        ttk.Label(
            self.serverchan_frame,
            text="Server酱 sendkey（sct.ftqq.com 微信扫码登录 → SendKey 页面复制）",
        ).pack(anchor="w")
        self.serverchan_var = tk.StringVar()
        ttk.Entry(self.serverchan_frame, textvariable=self.serverchan_var, font=("Consolas", 9)).pack(
            fill="x", pady=(3, 4))
        ttk.Label(
            self.serverchan_frame,
            text="免费版每天 5 条；群发、卡片详情需订阅会员。一般监控场景足够。",
            style="Muted.TLabel",
        ).pack(anchor="w")

        row2 = ttk.Frame(c2, style="Card.TFrame")
        row2.pack(fill="x", pady=(8, 0))
        ttk.Button(row2, text="发送一条测试推送", command=self.do_test_push).pack(side="left")
        ttk.Label(row2, text="收到微信消息即代表推送链路打通", style="Muted.TLabel").pack(side="left", padx=10)

        # 第三步
        c3 = self._card(body, "第 3 步 · 监控设置", "")
        grid = ttk.Frame(c3, style="Card.TFrame")
        grid.pack(fill="x")
        ttk.Label(grid, text="城市（服务端筛选值）").grid(row=0, column=0, sticky="w", pady=4)
        self.city_var = tk.StringVar()
        ttk.Entry(grid, textvariable=self.city_var, width=18).grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(grid, text="本地校验关键词").grid(row=0, column=2, sticky="w", padx=(20, 0))
        self.keyword_var = tk.StringVar()
        ttk.Entry(grid, textvariable=self.keyword_var, width=12).grid(row=0, column=3, sticky="w", padx=8)

        ttk.Label(grid, text="检查间隔（分钟）").grid(row=1, column=0, sticky="w", pady=4)
        self.interval_var = tk.StringVar()
        ttk.Spinbox(grid, from_=5, to=60, textvariable=self.interval_var, width=8).grid(
            row=1, column=1, sticky="w", padx=8)
        ttk.Label(grid, text="每轮最多推送").grid(row=1, column=2, sticky="w", padx=(20, 0))
        self.maxpush_var = tk.StringVar()
        ttk.Spinbox(grid, from_=1, to=20, textvariable=self.maxpush_var, width=8).grid(
            row=1, column=3, sticky="w", padx=8)

        self.future_var = tk.BooleanVar()
        self.merge_var = tk.BooleanVar()
        self.silent_var = tk.BooleanVar()
        self.daily_var = tk.BooleanVar()
        opts = ttk.Frame(c3, style="Card.TFrame")
        opts.pack(fill="x", pady=(8, 0))
        for text, var in (
            ("只推送开始时间在未来的聚会", self.future_var),
            ("同一轮多条新聚会合并成一条推送", self.merge_var),
            ("首次运行只建基线、不推送历史存量", self.silent_var),
            ("启用每日早报：每天 9 点固定推送一条「当日未开始聚会汇总」", self.daily_var),
        ):
            tk.Checkbutton(opts, text=text, variable=var, bg=CARD, fg=FG, font=FONT,
                           activebackground=CARD, selectcolor="#ffffff",
                           anchor="w").pack(anchor="w")

        # 保存
        c4 = self._card(body, "保存并验证", "")
        row4 = ttk.Frame(c4, style="Card.TFrame")
        row4.pack(fill="x")
        ttk.Button(row4, text="保存配置", style="Accent.TButton", command=self.do_save).pack(side="left")
        ttk.Button(row4, text="测试 scys 接口连接", command=self.do_test_conn).pack(side="left", padx=8)
        ttk.Button(row4, text="打开配置文件所在目录", command=self.open_folder).pack(side="left")

    def _build_run_tab(self, parent):
        body = ttk.Frame(parent)
        body.pack(fill="both", expand=True, pady=(12, 0))

        c1 = self._card(body, "手动运行", "先手动跑一次，确认能正常抓到成都聚会。")
        row = ttk.Frame(c1, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="立即检查一次（会真的推送）", style="Accent.TButton",
                   command=lambda: self.do_run_once(False)).pack(side="left")
        ttk.Button(row, text="演练一次（不推送）",
                   command=lambda: self.do_run_once(True)).pack(side="left", padx=8)

        c2 = self._card(
            body, "自动监控（Windows 任务计划程序）",
            "开启后即使关掉这个窗口也会在后台按间隔运行，电脑重启并登录后自动恢复。",
        )
        row2 = ttk.Frame(c2, style="Card.TFrame")
        row2.pack(fill="x")
        ttk.Button(row2, text="开启自动监控", style="Accent.TButton",
                   command=self.do_install_task).pack(side="left")
        ttk.Button(row2, text="停止自动监控", command=self.do_uninstall_task).pack(side="left", padx=8)
        ttk.Button(row2, text="查看任务状态", command=self.do_task_status).pack(side="left")
        self.task_label = ttk.Label(c2, text="", style="Muted.TLabel")
        self.task_label.pack(anchor="w", pady=(8, 0))

        c_daily = self._card(
            body, "每日早报（固定 9:00 推送）",
            "每天 9 点通过微信固定推送一条「当天所有未开始聚会」的汇总清单。"
            "与实时推送共享每日额度（默认 5 条/天：早报占 1，实时最多 4）。",
        )
        row_d = ttk.Frame(c_daily, style="Card.TFrame")
        row_d.pack(fill="x")
        ttk.Button(row_d, text="立即发送早报", style="Accent.TButton",
                   command=self.do_send_daily).pack(side="left")
        ttk.Button(row_d, text="设置每天9点早报", command=self.do_install_daily).pack(side="left", padx=8)
        ttk.Button(row_d, text="取消每日早报", command=self.do_uninstall_daily).pack(side="left", padx=8)
        ttk.Button(row_d, text="早报状态", command=self.do_daily_status).pack(side="left")
        self.daily_label = ttk.Label(c_daily, text="", style="Muted.TLabel")
        self.daily_label.pack(anchor="w", pady=(8, 0))

        c_refresh = self._card(
            body, "登录态自动刷新（选配）",
            "scys 的 Cookie 寿命只有几小时，到时拉接口会报 401。把「刷新 token 请求」的 cURL 填在"
            "配置页第 1 步后，监控吃到 401 会自动续期；也可点下面按钮手动试一次。",
        )
        row_r = ttk.Frame(c_refresh, style="Card.TFrame")
        row_r.pack(fill="x")
        ttk.Button(row_r, text="立即刷新登录态", style="Accent.TButton",
                   command=self.do_refresh).pack(side="left")
        self.refresh_label = ttk.Label(c_refresh, text="", style="Muted.TLabel")
        self.refresh_label.pack(anchor="w", pady=(8, 0))

        c_token = self._card(
            body, "登录态有效期预警（推荐）",
            "scys 的 X-TOKEN 是自包含 JWT，约 11 天寿命（Cookie 会话则只有几小时）。每天早报时刻"
            "会自动检查剩余有效期，临近过期或已过期时推一条微信提醒你重导 cURL，避免监控静默失效。"
            "也可以点下面按钮立即检查。",
        )
        row_t = ttk.Frame(c_token, style="Card.TFrame")
        row_t.pack(fill="x")
        ttk.Button(row_t, text="立即检查登录态有效期", style="Accent.TButton",
                   command=self.do_check_token).pack(side="left")
        self.token_label = ttk.Label(c_token, text="", style="Muted.TLabel")
        self.token_label.pack(anchor="w", pady=(8, 0))

        c3 = self._card(
            body, "验收工具",
            "验收方法：移除一条最近的真实聚会 ID → 立即检查一次 → 微信应当收到这条聚会的推送，"
            "且再次检查不会重复推送。",
        )
        row3 = ttk.Frame(c3, style="Card.TFrame")
        row3.pack(fill="x")
        ttk.Button(row3, text="查看已见记录", command=self.do_list_seen).pack(side="left")
        ttk.Button(row3, text="移除最近一条记录", command=self.do_forget_latest).pack(side="left", padx=8)
        ttk.Button(row3, text="按 ID 移除…", command=self.do_forget_by_id).pack(side="left")
        ttk.Button(row3, text="清空全部记录", command=self.do_clear_seen).pack(side="left", padx=8)

        c4 = self._card(body, "日志文件", str(LOG_FILE))
        ttk.Button(c4, text="打开日志文件", command=self.open_log).pack(anchor="w")

    # ---------------- 数据绑定 ----------------
    def _load_into_widgets(self):
        scys = self.cfg["scys"]
        self.cookie_text.delete("1.0", "end")
        self.cookie_text.insert("1.0", scys.get("cookie", ""))
        self.token_var.set(scys.get("x_token", ""))
        self.refresh_curl_var.set((scys.get("refresh") or {}).get("curl", ""))
        self.city_var.set(scys.get("city", "成都市"))
        self.keyword_var.set(scys.get("city_keyword", "成都"))

        self.pushplus_var.set(self.cfg["pushplus"].get("token", ""))
        self.serverchan_var.set(self.cfg["serverchan"].get("sendkey", ""))

        cur_channel = (self.cfg.get("push") or {}).get("channel") or "pushplus"
        self.channel_var.set(CHANNEL_INV.get(cur_channel, "PushPlus"))
        self._toggle_channel()

        mon = self.cfg["monitor"]
        self.interval_var.set(str(mon.get("interval_minutes", 12)))
        self.maxpush_var.set(str(mon.get("max_push_per_run", 5)))
        self.future_var.set(bool(mon.get("only_future", True)))
        self.merge_var.set(bool(mon.get("merge_push", True)))
        self.silent_var.set(bool(mon.get("first_run_silent", True)))
        self.daily_var.set(bool(mon.get("daily_summary", True)))

    def _collect(self):
        scys = self.cfg["scys"]
        scys["cookie"] = self.cookie_text.get("1.0", "end").strip()
        scys["x_token"] = self.token_var.get().strip()
        refresh = scys.setdefault("refresh", {})
        refresh["curl"] = self.refresh_curl_var.get().strip()
        refresh["enabled"] = bool(refresh["curl"]) or bool(refresh.get("enabled"))
        scys["city"] = self.city_var.get().strip() or "成都市"
        scys["city_keyword"] = self.keyword_var.get().strip() or "成都"

        self.cfg["pushplus"]["token"] = self.pushplus_var.get().strip()
        self.cfg["serverchan"]["sendkey"] = self.serverchan_var.get().strip()
        self.cfg["push"]["channel"] = self.channel_map.get(self.channel_var.get(), "pushplus")

        mon = self.cfg["monitor"]
        mon["interval_minutes"] = self._int(self.interval_var.get(), 12, 5, 60)
        mon["max_push_per_run"] = self._int(self.maxpush_var.get(), 5, 1, 20)
        mon["only_future"] = bool(self.future_var.get())
        mon["merge_push"] = bool(self.merge_var.get())
        mon["first_run_silent"] = bool(self.silent_var.get())
        mon["daily_summary"] = bool(self.daily_var.get())

    @staticmethod
    def _int(value, default, low, high):
        try:
            return max(low, min(high, int(str(value).strip())))
        except (TypeError, ValueError):
            return default

    def _toggle_channel(self):
        channel = self.channel_map.get(self.channel_var.get(), "pushplus")
        self.pushplus_frame.pack_forget()
        self.serverchan_frame.pack_forget()
        target = self.serverchan_frame if channel == "serverchan" else self.pushplus_frame
        target.pack(fill="x", pady=(0, 8))

    # ---------------- 日志 ----------------
    def log(self, message: str):
        self.log_queue.put(message)

    def _pump_logs(self):
        drained = False
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            drained = True
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line + "\n")
            self.log_box.configure(state="disabled")
        if drained:
            self.log_box.see("end")
        self.root.after(150, self._pump_logs)

    def _run_bg(self, name, func):
        if self.busy:
            messagebox.showinfo("请稍候", "上一个操作还没结束。")
            return
        self.busy = True
        self.status_label.config(text=f"{name} 进行中…", fg=ACCENT)

        def worker():
            try:
                func()
            except Exception as exc:  # noqa: BLE001
                self.log(f"✗ {name}出错：{exc}")
            finally:
                self.busy = False
                self.root.after(0, lambda: self.status_label.config(text=f"{name} 已完成", fg=OK))

        threading.Thread(target=worker, daemon=True).start()

    def _logger(self):
        return core.make_logger(extra=lambda line: self.log_queue.put(line), to_file=True)

    # ---------------- 动作 ----------------
    def do_save(self):
        self._collect()
        config_mod.save_config(self.cfg)
        problems = config_mod.validate(self.cfg)
        self.log("配置已保存到 config.json")
        if problems:
            for p in problems:
                self.log("  ⚠ " + p)
            messagebox.showwarning("配置已保存，但还不完整", "\n".join(problems))
        else:
            messagebox.showinfo("已保存", "配置完整，可以开始测试连接了。")

    def do_test_conn(self):
        self._collect()
        config_mod.save_config(self.cfg)

        def job():
            log = self._logger()
            try:
                core.test_connection(self.cfg, logger=log)
            except Exception as exc:  # noqa: BLE001
                log(f"✗ 连接失败：{exc}")

        self._run_bg("测试连接", job)

    def do_test_push(self):
        self._collect()
        config_mod.save_config(self.cfg)

        def job():
            log = self._logger()
            demo = {
                "id": "0",
                "name": "【测试】成都聚会监控推送通道正常",
                "start_ts": int(time.time()) + 86400 * 3,
                "join_cnt": 16,
                "stock": 30,
                "organizer": "小小安",
                "region": "四川省 成都市 武侯区",
                "place": "某某咖啡馆",
                "signup_end_ts": int(time.time()) + 86400 * 2,
                "url": "https://scys.com/meeting",
            }
            msg = notify.render_message(self.cfg, [demo])
            try:
                notify.send(self.cfg, msg["title"], msg["content"])
                log("✓ 测试推送已发送，请查看微信。")
            except notify.PushError as exc:
                log(f"✗ 测试推送失败：{exc}")

        self._run_bg("测试推送", job)

    def do_run_once(self, dry: bool):
        self._collect()
        config_mod.save_config(self.cfg)
        problems = config_mod.validate(self.cfg)
        if problems and not dry:
            messagebox.showwarning("配置不完整", "\n".join(problems))
            return

        def job():
            log = self._logger()
            core.run_once(self.cfg, logger=log, dry_run=dry)

        self._run_bg("演练检查" if dry else "检查一次", job)

    def do_refresh(self):
        self._collect()
        config_mod.save_config(self.cfg)
        if not auth.has_refresh_config(self.cfg):
            messagebox.showinfo(
                "未配置刷新",
                "请先在「配置」页第 1 步的「登录态自动刷新 cURL」里粘贴浏览器刷新请求的 cURL。",
            )
            return

        def job():
            log = self._logger()
            try:
                ok = auth.refresh_token(self.cfg, logger=log)
            except Exception as exc:  # noqa: BLE001
                log(f"✗ 刷新出错：{exc}")
                return
            if ok:
                log("✓ 登录态刷新成功，新 X-TOKEN 已写入 config.json。")
            else:
                log("✗ 登录态刷新失败（检查 refresh cURL 是否正确，或暂时手动重新导入凭证）。")
            self.root.after(0, self._load_into_widgets)

        self._run_bg("刷新登录态", job)

    def do_check_token(self):
        self._collect()
        config_mod.save_config(self.cfg)

        def job():
            log = self._logger()
            res = core.check_token_expiry(self.cfg, logger=log)
            self.root.after(0, lambda: self._show_token_result(res))

        self._run_bg("检查登录态有效期", job)

    def _show_token_result(self, res: dict) -> None:
        if not res.get("warn"):
            info = res.get("info", {})
            if info.get("ok"):
                self.token_label.config(
                    text=f"○ 登录态有效期正常：剩余约 {info.get('remaining_days', 0):.1f} "
                         f"天（到期 {info.get('expire_iso', '')}）")
            else:
                self.token_label.config(text=f"○ 无法解析有效期：{info.get('reason', '')}")
        elif res.get("sent"):
            self.token_label.config(text="● 已推送登录态有效期预警到微信，请按提示重导 cURL。")
        else:
            self.token_label.config(text="● 检测到登录态临近过期，但微信推送失败，请手动查看日志或重导 cURL。")

    def do_install_task(self):
        self._collect()
        config_mod.save_config(self.cfg)
        problems = config_mod.validate(self.cfg)
        if problems:
            messagebox.showwarning("配置不完整", "请先补全配置再开启自动监控：\n" + "\n".join(problems))
            return
        interval = self.cfg["monitor"]["interval_minutes"]
        ok, msg = scheduler.install(interval)
        self.log(msg)
        (messagebox.showinfo if ok else messagebox.showerror)("自动监控", msg)
        self.refresh_task_status()

    def do_uninstall_task(self):
        ok, msg = scheduler.uninstall()
        self.log(msg)
        (messagebox.showinfo if ok else messagebox.showerror)("自动监控", msg)
        self.refresh_task_status()

    def do_task_status(self):
        ok, msg = scheduler.status()
        self.log(msg)
        self.refresh_task_status()

    def refresh_task_status(self):
        ok, msg = scheduler.status()
        if ok:
            next_run = ""
            for line in msg.splitlines():
                if "下次运行时间" in line or "Next Run Time" in line:
                    next_run = line.split(":", 1)[-1].strip()
            self.task_label.config(text=f"● 自动监控已开启{'，下次运行：' + next_run if next_run else ''}")
        else:
            self.task_label.config(text="○ 自动监控未开启")

    def do_send_daily(self):
        self._collect()
        config_mod.save_config(self.cfg)

        def job():
            log = self._logger()
            try:
                core.daily_summary(self.cfg, logger=log)
            except Exception as exc:  # noqa: BLE001
                log(f"✗ 早报出错：{exc}")

        self._run_bg("发送早报", job)

    def do_install_daily(self):
        self._collect()
        config_mod.save_config(self.cfg)
        problems = config_mod.validate(self.cfg)
        if problems:
            messagebox.showwarning("配置不完整", "请先补全配置：\n" + "\n".join(problems))
            return
        hour = int(self.cfg["monitor"].get("daily_hour", 9) or 9)
        ok, msg = scheduler.install_daily(hour)
        self.log(msg)
        (messagebox.showinfo if ok else messagebox.showerror)("每日早报", msg)
        self.refresh_daily_status()

    def do_uninstall_daily(self):
        ok, msg = scheduler.uninstall_daily()
        self.log(msg)
        (messagebox.showinfo if ok else messagebox.showerror)("每日早报", msg)
        self.refresh_daily_status()

    def do_daily_status(self):
        ok, msg = scheduler.daily_status()
        self.log(msg)
        self.refresh_daily_status()

    def refresh_daily_status(self):
        ok, msg = scheduler.daily_status()
        if ok:
            next_run = ""
            for line in msg.splitlines():
                if "下次运行时间" in line or "Next Run Time" in line:
                    next_run = line.split(":", 1)[-1].strip()
            self.daily_label.config(text=f"● 每日早报已开启{'，下次运行：' + next_run if next_run else ''}")
        else:
            self.daily_label.config(text="○ 每日早报未开启")

    def do_list_seen(self):
        store = SeenStore()
        rows = store.recent(limit=30)
        if not rows:
            self.log("本地还没有任何已见记录。")
            return
        self.log(f"共 {len(store.seen)} 条已见记录，最近 {len(rows)} 条：")
        for row in rows:
            self.log(
                f"  [{row['id']}] {row.get('name', '')} | 开始 {notify.fmt_time(row.get('start_ts', 0))}"
                f" | 推送 {row.get('pushed_at') or '未推送'}"
            )

    def do_forget_latest(self):
        store = SeenStore()
        rows = store.recent(limit=1)
        if not rows:
            messagebox.showinfo("验收工具", "已见记录为空，先跑一次检查建立基线。")
            return
        target = rows[0]
        if not messagebox.askyesno(
            "确认移除",
            f"将从已见记录中移除：\n\n[{target['id']}] {target.get('name', '')}\n\n"
            "移除后点「立即检查一次」，它会被当成新增重新推送。继续吗？",
        ):
            return
        store.forget([target["id"]])
        store.save()
        self.log(f"已移除记录：[{target['id']}] {target.get('name', '')}")
        self.log("现在点「立即检查一次」即可验证推送。")

    def do_forget_by_id(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("按 ID 移除已见记录")
        dialog.configure(bg=CARD)
        dialog.geometry("420x150")
        dialog.transient(self.root)
        tk.Label(dialog, text="输入聚会 ID（多个用空格或逗号分隔）", bg=CARD, fg=FG,
                 font=FONT).pack(anchor="w", padx=16, pady=(16, 6))
        var = tk.StringVar()
        tk.Entry(dialog, textvariable=var, font=("Consolas", 10)).pack(fill="x", padx=16)

        def confirm():
            ids = [x for x in var.get().replace(",", " ").replace("，", " ").split() if x]
            if not ids:
                return
            store = SeenStore()
            removed = store.forget(ids)
            store.save()
            self.log("已移除：" + ("、".join(removed) if removed else "（这些 ID 本来就不在记录里）"))
            dialog.destroy()

        ttk.Button(dialog, text="确认移除", command=confirm).pack(pady=14)

    def do_clear_seen(self):
        if not messagebox.askyesno(
            "确认清空",
            "清空后下一次检查会把当前所有成都聚会重新记为基线（默认不推送）。继续吗？",
        ):
            return
        store = SeenStore()
        store.data["seen"] = {}
        store.save()
        self.log("已清空全部已见记录。")

    def open_folder(self):
        import subprocess

        subprocess.Popen(["explorer", str(ROOT)])

    def open_log(self):
        import subprocess

        if not LOG_FILE.exists():
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            LOG_FILE.write_text("", encoding="utf-8")
        subprocess.Popen(["notepad", str(LOG_FILE)])

    def open_curl_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("粘贴 cURL 一键导入")
        dialog.geometry("820x520")
        dialog.configure(bg=CARD)
        dialog.transient(self.root)

        tips = (
            "操作步骤：\n"
            "1. 浏览器打开 https://scys.com/meeting 并登录，城市筛选切到「成都」\n"
            "2. 按 F12 打开开发者工具，切到 Network（网络）标签，筛选 Fetch/XHR\n"
            "3. 刷新页面，在列表里找到名为 list（地址是 .../search/party/list）的请求\n"
            "4. 右键该请求 → Copy → Copy as cURL (bash)\n"
            "5. 把整段内容粘贴到下面的输入框，点「解析并导入」"
        )
        tk.Label(dialog, text=tips, bg=CARD, fg=FG, font=FONT, justify="left").pack(
            anchor="w", padx=16, pady=(14, 8))

        box = scrolledtext.ScrolledText(dialog, height=14, font=("Consolas", 9), wrap="char",
                                        relief="solid", borderwidth=1)
        box.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        def do_import():
            text = box.get("1.0", "end").strip()
            if not text:
                messagebox.showwarning("提示", "请先粘贴 cURL 内容。", parent=dialog)
                return
            try:
                summary = curl_import.apply_to_config(self.cfg, text)
            except ValueError as exc:
                messagebox.showerror("解析失败", str(exc), parent=dialog)
                return
            config_mod.save_config(self.cfg)
            self._load_into_widgets()
            lines = [
                f"接口地址：{summary['url']}",
                f"Cookie：{'已导入' if summary['cookie'] else '未找到'}",
                f"X-TOKEN：{'已导入' if summary['x_token'] else '未找到'}",
            ]
            if summary.get("city"):
                lines.append(f"城市参数：{summary['city']}")
            self.log("cURL 导入完成：" + " / ".join(lines))
            messagebox.showinfo("导入成功", "\n".join(lines), parent=dialog)
            dialog.destroy()

        ttk.Button(dialog, text="解析并导入", style="Accent.TButton", command=do_import).pack(pady=(0, 14))


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
