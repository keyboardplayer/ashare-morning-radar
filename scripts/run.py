"""入口：按触发时刻自动决定跑 A（盘前）还是 B（竞价）。"""
import os
import subprocess
import sys
from datetime import datetime

try:
    from zoneinfo import ZoneInfo
    BJ = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001
    from datetime import timedelta, timezone
    BJ = timezone(timedelta(hours=8))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORCE = ["--force"] if os.environ.get("FORCE", "").lower() == "true" else []


def run(script):
    cmd = [sys.executable, os.path.join(ROOT, "src", script)] + FORCE
    print(">>", " ".join(cmd), flush=True)
    return subprocess.run(cmd).returncode


def main():
    stage = os.environ.get("STAGE", "auto").lower()
    now = datetime.now(BJ)
    if stage == "auto":
        hm = now.hour * 100 + now.minute
        if hm < 915:
            stage = "a"
        elif hm < 933:
            stage = "b"
        else:
            stage = "c"
    print(f"[run] 北京时间 {now:%Y-%m-%d %H:%M:%S} stage={stage} force={bool(FORCE)}", flush=True)

    if stage == "a":
        return run("run_a.py")
    if stage == "b":
        return run("run_b.py")
    if stage == "c":
        return run("run_c.py")
    if stage == "both":
        return run("run_a.py") or run("run_b.py")
    if stage == "all":
        return run("run_a.py") or run("run_b.py") or run("run_c.py")
    print("unknown stage", stage)
    return 2


if __name__ == "__main__":
    sys.exit(main())
