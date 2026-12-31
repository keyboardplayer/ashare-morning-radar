"""阶段 A：盘前抓取。自带幂等：当天成功过就直接退出。"""
import argparse
import os
import sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from radar.engine import load_config, now_bj  # noqa: E402
from radar.net import HttpClient  # noqa: E402
from radar.pipeline import stage_a  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="忽略当天已完成标记，强制重跑")
    ap.add_argument("--lookback-hours", type=int, default=0, help="不用默认窗口，改为最近 N 小时（自查用）")
    args = ap.parse_args()

    cfg = load_config(os.path.join(ROOT, "config.yaml"))
    now = now_bj()
    state = os.path.join(ROOT, cfg["report"]["state_dir"], now.strftime("%Y-%m-%d") + ".A.json")
    if os.path.exists(state) and not args.force:
        print(f"[A] 今日已完成（{state}），跳过")
        return 0

    cutoff = (now - timedelta(hours=args.lookback_hours)) if args.lookback_hours else None
    cli = HttpClient(gap=1.0, retries=4)
    stage_a(cfg, cli, ROOT, cutoff_override=cutoff)
    print(f"[A] 完成，API 调用 {cli.calls} 次")
    return 0


if __name__ == "__main__":
    sys.exit(main())
