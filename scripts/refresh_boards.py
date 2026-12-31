"""刷新板块快照（东财概念+行业）。每周跑一次，结果写回 data/*.json。

之所以单独拆出来：东财 push2 对单 IP 限流很紧（实测 4~5 次请求后开始 502），
每天 08:30 去拉 11 页板块列表必然失败，所以把"板块清单"当静态元数据，按周更新。
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/../src")
from radar.net import HttpClient  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def fetch(cli, fs):
    rows = []
    for pn in range(1, 8):
        url = ("https://push2.eastmoney.com/api/qt/clist/get"
               f"?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3&fs={fs}"
               "&fields=f12,f14,f3,f62,f104,f105")
        d = cli.json(url)
        diff = ((d or {}).get("data") or {}).get("diff") or []
        if not diff:
            break
        rows += diff
        time.sleep(1.5)
    return rows


def main():
    cli = HttpClient(gap=1.5, retries=3, backoff=3.0)
    ok = False
    for spec, name in (("m:90+t:3", "concept_boards.json"), ("m:90+t:2", "industry_boards.json")):
        try:
            rows = fetch(cli, spec)
        except Exception as e:  # noqa: BLE001
            print(f"[refresh] {name} 失败: {e}")
            continue
        if len(rows) < 50:
            print(f"[refresh] {name} 只有 {len(rows)} 条，放弃")
            continue
        path = os.path.join(ROOT, "data", name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
        print(f"[refresh] {name} <- {len(rows)} 条")
        ok = True
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
