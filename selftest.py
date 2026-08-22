#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""离线自测：用模拟数据跑通全链路，不需要真实 Cookie / PushPlus token。

    python selftest.py

覆盖 PRD 验收标准：
    · 新增判断（未见过的聚会才推送）
    · 未来时间过滤（已开始的不推送）
    · 去重（推送过的不再重复推送）
    · 推送字段完整（聚会名 / 开始时间 / 组织者 / 报名人数）
    · 移除一条已见 ID 后能重新识别为新增并推送
    · cURL 解析
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from scys_monitor import api, auth as auth_mod, config as config_mod, core, curl_import, notify  # noqa: E402
from scys_monitor.store import DailyQuota, SeenStore  # noqa: E402

PASS, FAIL = "  [PASS] ", "  [FAIL] "
_failures: list[str] = []
_sent: list[dict] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(PASS + name)
    else:
        print(FAIL + name + (f" -> {detail}" if detail else ""))
        _failures.append(name)


NOW = int(time.time())


def raw_item(mid, name, offset_days, join_cnt, stock, group_number, city="成都市"):
    return {
        "id": mid,
        "name": name,
        "time": NOW + int(offset_days * 86400),
        "join_cnt": join_cnt,
        "stock": stock,
        "province": "四川省",
        "city": city,
        "district": "武侯区",
        "place": "天府三街某咖啡馆",
        "xq_group_number": group_number,
        "type": 1,
        "setting": {"info_form": {"gmt_end": NOW + int(offset_days * 86400) - 3600}},
    }


MOCK_PAYLOAD = {
    "total": 4,
    "items": [
        raw_item(9001, "成都AI变现实战聚会", 5, 16, 30, 11111),
        raw_item(9002, "成都小红书出海夜话", 2, 28, 30, 22222),
        raw_item(9003, "成都往期已开始的聚会", -3, 30, 30, 33333),
        raw_item(9004, "北京不该出现的聚会", 4, 5, 20, 44444, city="北京市"),
    ],
    "extra": {
        "user": {
            "11111": {"name": "亦仁", "user_id": 1},
            "22222": {"name": "鱼丸", "user_id": 2},
            "33333": {"name": "老王", "user_id": 3},
            "44444": {"name": "小李", "user_id": 4},
        },
        "top_city": [{"label": "成都市"}, {"label": "杭州市"}],
    },
}


def install_mocks():
    """拦截真实网络请求。"""

    def fake_fetch_page(scys_cfg, page=1, city=None):
        if page > 1:
            return {"total": MOCK_PAYLOAD["total"], "items": [], "extra": MOCK_PAYLOAD["extra"]}
        return copy.deepcopy(MOCK_PAYLOAD)

    def fake_send(cfg, title, content):
        _sent.append({"title": title, "content": content})
        return {"code": 200, "msg": "mock"}

    api.fetch_page = fake_fetch_page  # type: ignore[assignment]
    notify.send = fake_send  # type: ignore[assignment]
    core.notify.send = fake_send  # type: ignore[attr-defined]


def make_cfg(tmp: Path):
    cfg = config_mod.load_config(tmp / "no-such-config.json")
    cfg["scys"]["cookie"] = "mock=1"
    cfg["scys"]["x_token"] = "mock-token"
    cfg["pushplus"]["token"] = "mock-pushplus"
    return cfg


def main() -> int:
    install_mocks()
    tmp = Path(tempfile.mkdtemp(prefix="scys_selftest_"))
    # 把每日额度隔离到临时目录，避免读写真实项目的 data/push_quota.json
    core.DailyQuota = lambda: DailyQuota(path=tmp / "quota_main.json")  # type: ignore[assignment]
    seen_path = tmp / "seen.json"
    cfg = make_cfg(tmp)

    print("\n=== 1. 接口解析与城市过滤 ===")
    meetings, debug = api.fetch_meetings(cfg["scys"])
    ids = sorted(m["id"] for m in meetings)
    check("只保留成都的聚会（过滤掉北京）", ids == ["9001", "9002", "9003"], str(ids))
    m1 = next(m for m in meetings if m["id"] == "9001")
    check("聚会名称解析正确", m1["name"] == "成都AI变现实战聚会", m1["name"])
    check("组织者从 extra.user 映射正确", m1["organizer"] == "亦仁", m1["organizer"])
    check("报名人数解析正确", (m1["join_cnt"], m1["stock"]) == (16, 30), str((m1["join_cnt"], m1["stock"])))
    check("开始时间为 Unix 秒且在未来", m1["start_ts"] > NOW, str(m1["start_ts"]))
    check("详情链接生成正确", m1["url"].endswith("id=9001"), m1["url"])

    print("\n=== 2. 首次运行：只建基线不推送 ===")
    store = SeenStore(path=seen_path)
    _sent.clear()
    r = core.run_once(cfg, logger=lambda s: None, store=store)
    check("首轮标记为基线", r["baseline"] is True)
    check("首轮不推送", len(_sent) == 0, f"实际推送 {len(_sent)} 条")
    check("基线写入 3 条成都聚会", len(store.seen) == 3, str(sorted(store.seen)))

    print("\n=== 3. 无新增时不推送 ===")
    _sent.clear()
    store = SeenStore(path=seen_path)
    r = core.run_once(cfg, logger=lambda s: None, store=store)
    check("没有新增就不推送", len(_sent) == 0 and len(r["new"]) == 0)

    print("\n=== 4. 验收场景：移除一条已见 ID 后应重新推送 ===")
    store = SeenStore(path=seen_path)
    store.forget(["9001"])
    store.save()
    _sent.clear()
    store = SeenStore(path=seen_path)
    r = core.run_once(cfg, logger=lambda s: None, store=store)
    check("识别出 1 条新增", [m["id"] for m in r["new"]] == ["9001"], str([m["id"] for m in r["new"]]))
    check("实际推送 1 条", len(_sent) == 1, f"实际 {len(_sent)}")
    if _sent:
        content = _sent[0]["content"]
        title = _sent[0]["title"]
        check("推送标题含聚会名", "成都AI变现实战聚会" in title, title)
        check("推送内容含【聚会名称】", "成都AI变现实战聚会" in content)
        check("推送内容含【开始时间】", "开始时间" in content and "周" in content)
        check("推送内容含【组织者】亦仁", "亦仁" in content)
        check("推送内容含【报名人数】16/30", "16/30" in content)
        check("推送内容含报名链接", "meeting/detail?id=9001" in content)
    check("推送后写回已见记录", SeenStore(path=seen_path).has("9001"))

    print("\n=== 5. 去重：再跑一次不重复推送 ===")
    _sent.clear()
    store = SeenStore(path=seen_path)
    core.run_once(cfg, logger=lambda s: None, store=store)
    check("同一条聚会不会重复推送", len(_sent) == 0, f"实际 {len(_sent)}")

    print("\n=== 6. 过期过滤：已开始的聚会不推送 ===")
    store = SeenStore(path=seen_path)
    store.forget(["9003"])  # 9003 的开始时间在 3 天前
    store.save()
    _sent.clear()
    store = SeenStore(path=seen_path)
    r = core.run_once(cfg, logger=lambda s: None, store=store)
    check("识别为新增但被过期过滤", [m["id"] for m in r["expired_skipped"]] == ["9003"],
          str([m["id"] for m in r["expired_skipped"]]))
    check("过期聚会不推送", len(_sent) == 0, f"实际 {len(_sent)}")
    check("过期聚会也写入已见记录，避免反复计算", SeenStore(path=seen_path).has("9003"))

    print("\n=== 7. 多条新增合并推送 ===")
    store = SeenStore(path=seen_path)
    store.forget(["9001", "9002"])
    store.save()
    _sent.clear()
    store = SeenStore(path=seen_path)
    core.run_once(cfg, logger=lambda s: None, store=store)
    check("两条新增合并为 1 条推送", len(_sent) == 1, f"实际 {len(_sent)}")
    if _sent:
        check("合并推送包含两条聚会",
              "成都AI变现实战聚会" in _sent[0]["content"] and "成都小红书出海夜话" in _sent[0]["content"])
        check("合并推送标题体现数量", "2" in _sent[0]["title"], _sent[0]["title"])

    print("\n=== 8. 推送失败时不写入已见记录（下轮会重试）===")
    store = SeenStore(path=seen_path)
    store.forget(["9002"])
    store.save()
    original_send = notify.send

    def boom(cfg_, title, content):
        raise notify.PushError("模拟网络异常")

    notify.send = boom  # type: ignore[assignment]
    core.notify.send = boom  # type: ignore[attr-defined]
    store = SeenStore(path=seen_path)
    r = core.run_once(cfg, logger=lambda s: None, store=store)
    notify.send = original_send  # type: ignore[assignment]
    core.notify.send = original_send  # type: ignore[attr-defined]
    check("推送失败被捕获并记录错误", bool(r["error"]), str(r["error"]))
    check("失败的聚会没有写入已见记录", not SeenStore(path=seen_path).has("9002"))

    print("\n=== 9. cURL 解析 ===")
    curl_text = (
        "curl 'https://scys.com/search/party/list' \\\n"
        "  -H 'accept: application/json, text/plain, */*' \\\n"
        "  -H 'content-type: application/json' \\\n"
        "  -H 'cookie: sc_sid=abc123; other=xyz' \\\n"
        "  -H 'x-token: TOKEN-FROM-CURL' \\\n"
        "  -H 'x-device-type: pc' \\\n"
        '  --data-raw \'{"form":{"province":"","city":"成都市","district":"","time":"",'
        '"not_type":"8"},"orderBy":"default","page":1,"perPage":10}\' \\\n'
        "  --compressed"
    )
    cfg2 = make_cfg(tmp)
    summary = curl_import.apply_to_config(cfg2, curl_text)
    check("解析出接口地址", summary["url"] == "https://scys.com/search/party/list", summary["url"])
    check("解析出 Cookie", cfg2["scys"]["cookie"] == "sc_sid=abc123; other=xyz", cfg2["scys"]["cookie"])
    check("解析出 X-TOKEN", cfg2["scys"]["x_token"] == "TOKEN-FROM-CURL", cfg2["scys"]["x_token"])
    check("解析出城市参数", cfg2["scys"]["city"] == "成都市", cfg2["scys"]["city"])
    check("解析出 not_type", cfg2["scys"]["not_type"] == "8", cfg2["scys"]["not_type"])

    print("\n=== 10. 配置读写 ===")
    cfg_path = tmp / "config.json"
    config_mod.save_config(cfg2, cfg_path)
    reloaded = config_mod.load_config(cfg_path)
    check("配置能正确回读", reloaded["scys"]["x_token"] == "TOKEN-FROM-CURL")
    check("缺失字段用默认值补齐", reloaded["monitor"]["interval_minutes"] == 12)
    problems = config_mod.validate(reloaded)
    check("完整配置校验通过", problems == [], str(problems))
    empty_cfg = config_mod.load_config(tmp / "nope.json")
    check("空配置能报出缺失项", len(config_mod.validate(empty_cfg)) == 2)

    print("\n=== 11. 存储健壮性 ===")
    bad = tmp / "bad.json"
    bad.write_text("{ 这不是合法 json", encoding="utf-8")
    s = SeenStore(path=bad)
    check("损坏的记录文件不会导致崩溃", s.seen == {})

    print("\n=== 12. 每日推送额度 DailyQuota ===")
    quota_path = tmp / "quota.json"
    q = DailyQuota(path=quota_path)
    check("新实例已用额度为 0", q.used() == 0)
    q.record(2)
    check("record 后已用额度增加", q.used() == 2)
    q_reload = DailyQuota(path=quota_path)
    check("重新加载后持久化生效", q_reload.used() == 2)
    check("can_push(5,3) 在剩余 3 时允许", q_reload.can_push(5, 3) is True)
    check("can_push(5,4) 在剩余 3 时拒绝", q_reload.can_push(5, 4) is False)
    # 模拟跨天：写入一个旧日期，used() 应在调用时归零
    stale = DailyQuota(path=quota_path)
    stale.data = {"date": "2000-01-01", "count": 99}
    stale.save()
    stale_reload = DailyQuota(path=quota_path)
    check("跨天日期变化后已用额度归零", stale_reload.used() == 0, str(stale_reload.used()))

    print("\n=== 13. 每日早报排版（列出全部未开始，不截断）===")
    sample = [
        {"id": f"s{i}", "name": f"样例聚会{i}", "start_ts": NOW + i * 3600,
         "join_cnt": i, "stock": 10, "organizer": f"组织者{i}",
         "region": "四川省 成都市", "place": "地点" + str(i),
         "signup_end_ts": NOW + i * 3600, "url": f"https://scys.com/meeting/detail?id=s{i}"}
        for i in range(1, 6)
    ]
    daily_msg = notify.build_daily_summary(cfg, sample)
    check("早报标题含「每日汇总」", "每日汇总" in daily_msg["title"], daily_msg["title"])
    check("早报列出全部 5 场（不因 UI 截断）",
          all(f"样例聚会{i}" in daily_msg["content"] for i in range(1, 6)),
          "未全部出现")
    # Server酱 渠道也应有 Markdown 版
    cfg_md = config_mod.load_config(tmp / "no-such-config.json")
    cfg_md["push"]["channel"] = "serverchan"
    cfg_md["serverchan"]["sendkey"] = "SCTx"
    md_msg = notify.build_daily_summary(cfg_md, sample)
    check("Server酱 早报为 Markdown（含 # 标题）", md_msg["content"].lstrip().startswith("#"),
          md_msg["content"][:30])

    print("\n=== 14. 每日额度：超额部分直接丢弃 ===")
    # 让 run_once 使用临时目录的额度文件，避免污染真实项目
    qa = DailyQuota(path=tmp / "quota_run.json")
    qa.record(4)  # 已用 4，上限 5 -> 剩余 1
    core.DailyQuota = lambda: DailyQuota(path=tmp / "quota_run.json")  # type: ignore[assignment]

    seen_d = tmp / "seen_d.json"
    core.run_once(cfg, logger=lambda s: None, store=SeenStore(path=seen_d))  # 建基线
    store_d = SeenStore(path=seen_d)
    store_d.forget(["9001", "9002"])
    store_d.save()
    _sent.clear()
    core.run_once(cfg, logger=lambda s: None, store=SeenStore(path=seen_d))
    check("额度不足时只推送 1 条（剩余 1）", len(_sent) == 1, f"实际 {len(_sent)}")
    check("超额的聚会标记为已见（直接丢弃、不重试）", SeenStore(path=seen_d).has("9002"))
    check("推送成功已记账，额度用尽（=5）",
          DailyQuota(path=tmp / "quota_run.json").used() == 5,
          str(DailyQuota(path=tmp / "quota_run.json").used()))

    print("\n=== 15. 每日早报额度不足时不发送 ===")
    qb = DailyQuota(path=tmp / "quota_daily.json")
    qb.record(5)  # 已满
    core.DailyQuota = lambda: DailyQuota(path=tmp / "quota_daily.json")  # type: ignore[assignment]
    _sent.clear()
    res = core.daily_summary(cfg, logger=lambda s: None)
    check("额度已满时早报不发送", res.get("sent") is False and res.get("reason") == "quota",
          str(res))
    check("额度已满时不产生推送", len(_sent) == 0, f"实际 {len(_sent)}")

    print("\n=== 16. 登录态自动刷新 auth ===")
    import base64 as _b64

    # 16.1 JWT 解析与过期判断
    seg_ok = _b64.urlsafe_b64encode(json.dumps({"user_id": 123, "token_expire": NOW + 86400}).encode()).decode().rstrip("=")
    jwt_ok = f"h.{seg_ok}.s"
    seg_soon = _b64.urlsafe_b64encode(json.dumps({"token_expire": NOW + 60}).encode()).decode().rstrip("=")
    jwt_soon = f"h.{seg_soon}.s"
    dec = auth_mod.decode_x_token(jwt_ok)
    check("decode_x_token 解析出 payload", dec is not None and dec.get("user_id") == 123)
    check("token_expire_ts 返回秒级时间戳", auth_mod.token_expire_ts(jwt_ok) == NOW + 86400, str(auth_mod.token_expire_ts(jwt_ok)))
    check("needs_refresh 远未过期时为 False", auth_mod.needs_refresh(jwt_ok, 60) is False)
    check("needs_refresh 临近过期时为 True", auth_mod.needs_refresh(jwt_soon, 60) is True)
    check("needs_refresh 空 token 返回 True", auth_mod.needs_refresh("", 60) is True)

    # 16.2 / 16.3 刷新请求（mock urlopen）+ 持久化
    import urllib.request as _ureq

    class _FakeHeaders:
        def __init__(self, d):
            self._d = d

        def get_all(self, k):
            v = self._d.get(k)
            return [v] if v else None

        def get(self, k, d=None):
            return self._d.get(k, d)

    class _FakeResp:
        def __init__(self, body, cookies=""):
            self.headers = _FakeHeaders({"Set-Cookie": cookies})
            self._body = body.encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self._body

    saved = {}
    orig_save = config_mod.save_config

    def fake_save(c, path=None):
        saved["cfg"] = c
        try:
            (tmp / "auth_saved.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    config_mod.save_config = fake_save
    real_urlopen = _ureq.urlopen
    try:
        new_tok = "NEW-TOKEN-XYZ"

        def fake_urlopen_ok(req, timeout=None, context=None):
            return _FakeResp(json.dumps({"code": 0, "data": {"token": new_tok}}),
                             cookies="sc_sid=newsession; Path=/; HttpOnly")

        _ureq.urlopen = fake_urlopen_ok
        cfg_ref = make_cfg(tmp)
        cfg_ref["scys"]["refresh"] = {
            "enabled": True, "token_path": "data.token",
            "curl": "curl 'https://scys.com/refresh' -H 'x-token: OLD-TOKEN'",
        }
        ok = auth_mod.refresh_token(cfg_ref, logger=lambda s: None)
        check("refresh_token 成功返回 True", ok is True)
        check("刷新后 X-TOKEN 更新为新值", cfg_ref["scys"]["x_token"] == new_tok, cfg_ref["scys"]["x_token"])
        check("刷新后 Cookie 合并了 Set-Cookie 新会话",
              "sc_sid=newsession" in cfg_ref["scys"]["cookie"], cfg_ref["scys"]["cookie"])
        check("刷新后写回 config.json（持久化）", saved.get("cfg") is cfg_ref)

        def fake_urlopen_empty(req, timeout=None, context=None):
            return _FakeResp(json.dumps({"code": 0, "data": {}}), cookies="")

        _ureq.urlopen = fake_urlopen_empty
        cfg_ref2 = make_cfg(tmp)
        cfg_ref2["scys"]["refresh"] = {
            "enabled": True, "token_path": "data.token",
            "curl": "curl 'https://scys.com/refresh' -H 'x-token: OLD'",
        }
        ok2 = auth_mod.refresh_token(cfg_ref2, logger=lambda s: None)
        check("响应取不到新 token 时返回 False", ok2 is False)
        check("失败时 X-TOKEN 不被改动", cfg_ref2["scys"]["x_token"] == "mock-token")
    finally:
        _ureq.urlopen = real_urlopen
        config_mod.save_config = orig_save

    # 16.4 未配置刷新 -> 返回 False
    cfg_ref3 = make_cfg(tmp)
    ok3 = auth_mod.refresh_token(cfg_ref3, logger=lambda s: None)
    check("未配置 refresh 时返回 False", ok3 is False)

    # 16.5 core._fetch_with_refresh：401 时自动刷新并重试
    orig_fetch = api.fetch_meetings
    calls = {"n": 0}

    def fake_fetch_side_effect(scys_cfg, logger=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise api.ScysError("登录态失效（HTTP 401）。请重新登录 scys.com 并更新 Cookie / X-TOKEN。")
        return copy.deepcopy(MOCK_PAYLOAD), {"total": 4}

    api.fetch_meetings = fake_fetch_side_effect  # type: ignore[assignment]
    refreshed = {"called": False}
    orig_refresh_fn = auth_mod.refresh_token

    def fake_refresh(c, logger=None):
        refreshed["called"] = True
        c["scys"]["x_token"] = "AFTER-REFRESH"
        return True

    auth_mod.refresh_token = fake_refresh  # type: ignore[assignment]
    try:
        cfg_r = make_cfg(tmp)
        meetings_r, debug_r = core._fetch_with_refresh(cfg_r, logger=lambda s: None)
        check("401 后触发了自动刷新", refreshed["called"] is True)
        check("刷新后重试成功拿到数据", debug_r.get("total") == 4, str(debug_r))
        check("fetch_meetings 被重试调用了两次", calls["n"] == 2, str(calls["n"]))
    finally:
        api.fetch_meetings = orig_fetch  # type: ignore[assignment]
        auth_mod.refresh_token = orig_refresh_fn  # type: ignore[assignment]

    print("\n=== 17. 登录态有效期预警 check_token_expiry ===")
    # 17.1 token_expiry_info 解析
    seg_expired = _b64.urlsafe_b64encode(
        json.dumps({"token_expire": NOW - 100}).encode()).decode().rstrip("=")
    jwt_expired = f"h.{seg_expired}.s"
    seg_ok = _b64.urlsafe_b64encode(
        json.dumps({"token_expire": NOW + 10 * 86400}).encode()).decode().rstrip("=")
    jwt_ok = f"h.{seg_ok}.s"
    seg_soon = _b64.urlsafe_b64encode(
        json.dumps({"token_expire": NOW + int(0.5 * 86400)}).encode()).decode().rstrip("=")
    jwt_soon = f"h.{seg_soon}.s"

    info_ok = auth_mod.token_expiry_info(jwt_ok)
    check("token_expiry_info 正常解析（ok=True）", info_ok["ok"] is True)
    check("未过期时 expired=False", info_ok["expired"] is False)
    check("剩余约 10 天", abs(info_ok["remaining_days"] - 10) < 0.5, str(info_ok["remaining_days"]))
    info_expired = auth_mod.token_expiry_info(jwt_expired)
    check("已过期的 expired=True", info_expired["expired"] is True)
    info_empty = auth_mod.token_expiry_info("")
    check("空 token 时 ok=False 且有 reason", info_empty["ok"] is False and bool(info_empty["reason"]))

    # 17.2 build_token_warning 文案（已过期 vs 即将过期）
    warn_expired = notify.build_token_warning(cfg_md, info_expired, 1)
    check("已过期预警标题含「已失效」", "已失效" in warn_expired["title"], warn_expired["title"])
    warn_soon = notify.build_token_warning(cfg_md, info_ok, 1)
    check("即将过期预警标题含「天内过期」", "天内过期" in warn_soon["title"], warn_soon["title"])

    # 17.3 check_token_expiry：临近过期应推送
    cfg_tok = make_cfg(tmp)
    cfg_tok["scys"]["x_token"] = jwt_soon
    _sent.clear()
    res_soon = core.check_token_expiry(cfg_tok, logger=lambda s: None)
    check("临近过期时 warn=True", res_soon["warn"] is True)
    check("临近过期时实际推送到微信", len(_sent) == 1, f"实际 {len(_sent)}")

    # 17.4 check_token_expiry：有效期正常不应推送
    cfg_tok2 = make_cfg(tmp)
    cfg_tok2["scys"]["x_token"] = jwt_ok
    _sent.clear()
    res_ok = core.check_token_expiry(cfg_tok2, logger=lambda s: None)
    check("有效期正常时 warn=False", res_ok["warn"] is False)
    check("有效期正常时不推送", len(_sent) == 0, f"实际 {len(_sent)}")

    # 17.5 check_token_expiry：已过期应推送
    cfg_tok3 = make_cfg(tmp)
    cfg_tok3["scys"]["x_token"] = jwt_expired
    _sent.clear()
    res_exp = core.check_token_expiry(cfg_tok3, logger=lambda s: None)
    check("已过期时 warn=True", res_exp["warn"] is True)
    check("已过期时实际推送到微信", len(_sent) == 1, f"实际 {len(_sent)}")

    print("\n" + "=" * 56)
    if _failures:
        print(f"自测结果：{len(_failures)} 项失败")
        for f in _failures:
            print("   - " + f)
        return 1
    print("自测结果：全部通过 ✔")
    print(f"（模拟数据目录：{tmp}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
