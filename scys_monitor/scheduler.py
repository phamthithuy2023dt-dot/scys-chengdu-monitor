"""Windows 任务计划程序封装。

用「导入 XML」的方式创建任务，比拼 schtasks 命令行参数更可靠，
也能正确处理路径里的中文和空格。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Tuple

from .paths import ROOT

TASK_NAME = "SCYS_Chengdu_Meeting_Monitor"
TASK_DISPLAY = "生财成都聚会监控"

TASK_NAME_DAILY = "SCYS_Daily_Summary"
TASK_DISPLAY_DAILY = "生财成都聚会每日早报"

XML_TEMPLATE = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{description}</Description>
    <URI>\\{task_name}</URI>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Repetition>
        <Interval>PT{interval}M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </LogonTrigger>
    <TimeTrigger>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
      <Repetition>
        <Interval>PT{interval}M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
      <WorkingDirectory>{workdir}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _run(args: list[str]) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            creationflags=_NO_WINDOW,
        )
    except FileNotFoundError:
        return 1, "找不到 schtasks 命令，当前系统可能不是 Windows。"
    out = (proc.stdout or b"") + (proc.stderr or b"")
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            text = out.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        text = repr(out)
    return proc.returncode, text.strip()


def pythonw_path() -> str:
    """优先用 pythonw.exe，定时运行时不会弹出黑窗口。"""
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    if candidate.exists():
        return str(candidate)
    return str(exe)


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def install(interval_minutes: int = 12, python_exe: Optional[str] = None) -> Tuple[bool, str]:
    interval = max(1, int(interval_minutes))
    command = python_exe or pythonw_path()
    script = ROOT / "monitor.py"
    start = (datetime.now() + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S")

    xml = XML_TEMPLATE.format(
        description=_xml_escape(f"{TASK_DISPLAY}：每 {interval} 分钟检查一次 scys.com 成都新聚会并推送微信"),
        task_name=TASK_NAME,
        interval=interval,
        start=start,
        command=_xml_escape(command),
        arguments=_xml_escape(f'"{script}" --once'),
        workdir=_xml_escape(str(ROOT)),
    )

    tmp = Path(tempfile.gettempdir()) / f"{TASK_NAME}.xml"
    tmp.write_text(xml, encoding="utf-16")
    try:
        code, out = _run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(tmp), "/F"])
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass

    if code == 0:
        return True, f"定时任务已创建：每 {interval} 分钟自动检查一次。\n{out}"
    return False, f"创建定时任务失败（退出码 {code}）：\n{out}"


def uninstall() -> Tuple[bool, str]:
    code, out = _run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
    if code == 0:
        return True, "定时任务已删除，自动监控已停止。"
    return False, f"删除失败（退出码 {code}）：\n{out}"


def status() -> Tuple[bool, str]:
    code, out = _run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"])
    if code == 0:
        return True, out
    return False, "尚未创建定时任务。"


def run_now() -> Tuple[bool, str]:
    code, out = _run(["schtasks", "/Run", "/TN", TASK_NAME])
    if code == 0:
        return True, "已手动触发一次定时任务。"
    return False, f"触发失败：{out}"


# ---------------- 每日早报（每天固定时刻） ----------------

DAILY_XML_TEMPLATE = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{description}</Description>
    <URI>\\{task_name}</URI>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
      <WorkingDirectory>{workdir}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def install_daily(hour: int = 9, python_exe: Optional[str] = None) -> Tuple[bool, str]:
    command = python_exe or pythonw_path()
    script = ROOT / "monitor.py"
    now = datetime.now()
    start = now.replace(hour=int(hour), minute=0, second=0, microsecond=0)
    if start <= now:
        start = start + timedelta(days=1)
    start_str = start.strftime("%Y-%m-%dT%H:%M:%S")

    xml = DAILY_XML_TEMPLATE.format(
        description=_xml_escape(f"{TASK_DISPLAY_DAILY}：每天 {hour}:00 推送成都聚会每日汇总到微信"),
        task_name=TASK_NAME_DAILY,
        start=start_str,
        command=_xml_escape(command),
        arguments=_xml_escape(f'"{script}" --daily'),
        workdir=_xml_escape(str(ROOT)),
    )

    tmp = Path(tempfile.gettempdir()) / f"{TASK_NAME_DAILY}.xml"
    tmp.write_text(xml, encoding="utf-16")
    try:
        code, out = _run(["schtasks", "/Create", "/TN", TASK_NAME_DAILY, "/XML", str(tmp), "/F"])
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass

    if code == 0:
        return True, f"每日早报定时任务已创建：每天 {hour}:00 自动推送。\n{out}"
    return False, f"创建每日早报任务失败（退出码 {code}）：\n{out}"


def uninstall_daily() -> Tuple[bool, str]:
    code, out = _run(["schtasks", "/Delete", "/TN", TASK_NAME_DAILY, "/F"])
    if code == 0:
        return True, "每日早报定时任务已删除。"
    return False, f"删除失败（退出码 {code}）：\n{out}"


def daily_status() -> Tuple[bool, str]:
    code, out = _run(["schtasks", "/Query", "/TN", TASK_NAME_DAILY, "/FO", "LIST"])
    if code == 0:
        return True, out
    return False, "尚未创建每日早报定时任务。"


def run_daily() -> Tuple[bool, str]:
    code, out = _run(["schtasks", "/Run", "/TN", TASK_NAME_DAILY])
    if code == 0:
        return True, "已手动触发每日早报任务。"
    return False, f"触发失败：{out}"
