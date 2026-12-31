"""阶段 C：09:35 开盘确认。竞价高开有没有被资金认账。"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from radar.engine import load_config, now_bj  # noqa: E402
from radar.net import HttpClient  # noqa: E402
from radar.pipeline import stage_c  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    cfg = load_config(os.path.join(ROOT, "config.yaml"))
    now = now_bj()
    state = os.path.join(ROOT, cfg["report"]["state_dir"], now.strftime("%Y-%m-%d") + ".C.json")
    if os.path.exists(state) and not args.force:
        print(f"[C] 今日已完成（{state}），跳过")
        return 0

    cli = HttpClient(gap=0.8, retries=4)
    stage_c(cfg, cli, ROOT)
    print(f"[C] 完成，API 调用 {cli.calls} 次")
    return 0


if __name__ == "__main__":
    sys.exit(main())
