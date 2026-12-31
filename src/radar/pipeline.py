"""两个阶段的编排：08:30 建池（A），09:25 竞价验证（B）。"""
import math
import os
import statistics
import time
from datetime import datetime, timedelta

from . import sources
from .engine import BJ, BoardIndex, build_stage_a, json_dump, json_load, now_bj, prev_trade_close
from .report import render_a, render_b, render_c


def _market_of(code: str) -> int:
    return 1 if code.startswith(("6", "9")) else 0


def _is_a_share(code: str) -> bool:
    return code.startswith(("60", "000", "001", "002", "003", "300", "301", "688", "689", "605", "603", "601"))


# ---------------------------------------------------------------- 阶段 A

def stage_a(cfg, cli, root, cutoff_override=None):
    now = now_bj()
    date = now.strftime("%Y-%m-%d")
    cutoff = cutoff_override or prev_trade_close(now)

    print(f"[A] {date} 抓取窗口 {cutoff:%m-%d %H:%M} -> {now:%H:%M}")
    items = sources.fetch_sina_flash(cli, cutoff, max_pages=30)
    print(f"[A] 新浪7x24 {len(items)} 条")
    items += sources.fetch_em_news(cli, cutoff)
    print(f"[A] 合计 {len(items)} 条")

    if len(items) < 20:
        print("[A][warn] 条数偏少，可能窗口太窄")

    boards, bsrc = sources.load_boards(cli, os.path.join(root, "data"))
    print(f"[A] 板块 {len(boards)} 个（来源 {bsrc}）")

    clusters, top, sectors, news_out, stats = build_stage_a(cfg, cli, now, items, boards)
    print(f"[A] 去重后 {stats['clusters']} 条（窗口内全部消息，不做跨日过滤）")

    # 昨日涨停池
    zt_date, zt = sources.fetch_limit_up_pool(cli, now, back_days=8)
    print(f"[A] 涨停池日期 {zt_date} 共 {len(zt)} 只")

    pool = {}
    for s in sectors:
        try:
            members = sources.fetch_members(cli, {"code": s["code"], "src": s.get("src", "em"), "name": s["name"]}, size=60)
        except Exception as e:  # noqa: BLE001
            print(f"[A][warn] 成分股拉取失败 {s['name']}: {e}")
            members = []
        valid = []
        for m in members:
            code = str(m.get("code") or "")
            name = str(m.get("name") or "")
            if not _is_a_share(code) or "ST" in name or "退" in name:
                continue
            if not isinstance(m.get("amount"), (int, float)):
                continue
            z = zt.get(code, {})
            valid.append({
                "code": code, "name": name, "market": _market_of(code),
                "price": m.get("price"), "pct": m.get("pct"), "amount": m.get("amount"),
                "turnover": m.get("turnover"), "float_mv": m.get("float_mv"),
                "lianban": z.get("lianban", 0), "first_time": z.get("first_time", ""),
                "seal_amount": z.get("seal_amount", 0), "is_limit_up": bool(z),
            })
        vals = [v["pct"] for v in valid if isinstance(v.get("pct"), (int, float))]
        s["pct"] = round(statistics.median(vals), 2) if vals else None
        s["pct_basis"] = "板块成分中位"
        picked = valid[: cfg["sector"]["members_per_sector"]]
        s["stocks"] = picked
        for p in picked:
            pool.setdefault(p["code"], {**p, "sector": s["name"]})

    out = {
        "date": date, "generated_at": now.isoformat(timespec="seconds"),
        "window": {"from": cutoff.isoformat(timespec="minutes"), "to": now.isoformat(timespec="seconds")},
        "news": news_out, "sectors": sectors,
        "pool": list(pool.values()),
        "zt_date": zt_date, "counts": {"news_raw": len(items), "clusters": len(clusters)},
    }
    json_dump(out, os.path.join(root, cfg["report"]["state_dir"], f"{date}.A.json"))
    md = render_a(out, cfg)
    os.makedirs(os.path.join(root, cfg["report"]["out_dir"]), exist_ok=True)
    for name in (f"{date}.am.md", "latest.am.md"):
        with open(os.path.join(root, cfg["report"]["out_dir"], name), "w", encoding="utf-8") as f:
            f.write(md)
    print(md)
    return out


# ---------------------------------------------------------------- 阶段 B

def _verdict(pct, median, amount_ratio, cfg):
    a = cfg["auction"]
    if pct is None or median is None:
        return "无数据"
    diff = pct - median
    if diff >= a["beat_pct"] and amount_ratio >= a["min_amount_ratio"]:
        return "超预期"
    if diff <= a["miss_pct"]:
        return "不及预期"
    return "符合预期"


def _leader_rank(stocks):
    order = sorted(stocks, key=lambda x: (-x["lianban"], -int(bool(x["is_limit_up"])),
                                          x["first_time"] or "99:99:99",
                                          -(x["amount"] or 0)))
    labels = {s["code"]: i + 1 for i, s in enumerate(order)}
    out = []
    for s in stocks:
        r = labels[s["code"]]
        s["rank_no"] = r
        s["rank_label"] = {1: "龙一", 2: "龙二", 3: "龙三"}.get(r, f"跟风{r - 3}" if r > 3 else "")
        out.append(s)
    return out


def _value_score(s):
    """性价比 = 0.45*胜率 + 0.35*赔率 - 0.20*拥挤度（均为 0-100）"""
    win = s.get("_win", 0.0)
    odds = max(0.0, 100.0 - 16.0 * s.get("lianban", 0) - 0.9 * max(s.get("auction_pct") or 0.0, 0.0))
    crowd = min(100.0, (s.get("amount_ratio") or 0.0) * 100 * 6.0)
    return round(0.45 * win + 0.35 * odds - 0.20 * crowd, 1)


def stage_b(cfg, cli, root):
    now = now_bj()
    date = now.strftime("%Y-%m-%d")
    path_a = os.path.join(root, cfg["report"]["state_dir"], f"{date}.A.json")
    if not os.path.exists(path_a):
        msg = f"# 盘前池缺失\n\n未找到 {date} 的 A 阶段数据（{path_a}），本次不做竞价判定。\n"
        print(msg)
        return None
    data_a = json_load(path_a)

    target = now.replace(hour=9, minute=25, second=5, microsecond=0)
    if now < target:
        wait = (target - now).total_seconds()
        print(f"[B] 等待集合竞价结束，sleep {wait:.0f}s")
        time.sleep(wait)

    pool = data_a.get("pool") or []
    if not pool:
        print("[B][warn] 池子为空")
        return None

    pairs = [(p["market"], p["code"]) for p in pool]
    quotes = sources.fetch_sina_quotes(cli, pairs)
    # 竞价刚结束的几秒内，新浪的开盘价可能还没写进去：等到有 open 再算
    for attempt in range(5):
        if quotes and all((q.get("open") or 0) > 0 for q in quotes.values()):
            break
        print(f"[B] 部分开盘价为空，3 秒后重试（第 {attempt + 1} 次）")
        time.sleep(3)
        quotes = sources.fetch_sina_quotes(cli, pairs)
    print(f"[B] 行情 {len(quotes)}/{len(pool)}")

    # 交易日判定：行情日期必须是今天
    today_str = now.strftime("%Y-%m-%d")
    dates = {q.get("date") for q in quotes.values()}
    if today_str not in dates:
        print(f"[B] 今日无行情（日期={dates}），判定为非交易日，退出")
        return {"trading": False, "date": date}

    rows = []
    for p in pool:
        q = quotes.get(p["code"])
        if not q:
            continue
        prev_close = q["prev_close"] or p.get("price") or 0
        open_px = q["open"]
        auction_pct = (open_px / prev_close - 1) * 100 if prev_close and open_px > 0 else None
        prev_amount = p.get("amount") or 0
        amount_ratio = (q["amount"] / prev_amount) if prev_amount else 0.0
        rows.append({**p, "auction_price": open_px, "prev_close": prev_close,
                     "auction_pct": round(auction_pct, 2) if auction_pct is not None else None,
                     "auction_amount": q["amount"], "amount_ratio": round(amount_ratio, 4),
                     "quote_time": q.get("time")})

    by_sec = {}
    for r in rows:
        by_sec.setdefault(r["sector"], []).append(r)

    sec_out = []
    for sec_name, arr in by_sec.items():
        vals = [x["auction_pct"] for x in arr if x["auction_pct"] is not None]
        median = statistics.median(vals) if vals else None
        for x in arr:
            x["verdict"] = _verdict(x["auction_pct"], median, x["amount_ratio"], cfg)
            # 胜率：相对板块中位的偏离，映射到 0-100
            diff = (x["auction_pct"] - median) if (x["auction_pct"] is not None and median is not None) else 0.0
            x["_win"] = max(0.0, min(100.0, 50 + 8.0 * diff + 300.0 * x["amount_ratio"]))
        _leader_rank(arr)
        for x in arr:
            x["value_score"] = _value_score(x)
        beat = sum(1 for x in arr if x["verdict"] == "超预期")
        sec_out.append({"name": sec_name, "median_pct": round(median, 2) if median is not None else None,
                        "count": len(arr), "beat": beat,
                        "verdict": "超预期" if beat >= max(1, len(arr) // 3) else ("不及预期" if beat == 0 and (median or 0) < 0 else "符合预期")})
        for x in arr:
            x["sector_median"] = round(median, 2) if median is not None else None

    rows.sort(key=lambda x: -x["value_score"])
    for i, x in enumerate(rows, 1):
        x["pick_rank"] = i

    out = {"date": date, "checked_at": now.isoformat(timespec="seconds"), "trading": True,
           "sectors": sec_out, "stocks": rows,
           "picks": rows[: cfg["report"]["top_pick"]]}
    json_dump(out, os.path.join(root, cfg["report"]["state_dir"], f"{date}.B.json"))
    md = render_b(out, data_a, cfg)
    for name in (f"{date}.md", "latest.md"):
        with open(os.path.join(root, cfg["report"]["out_dir"], name), "w", encoding="utf-8") as f:
            f.write(md)
    print(md)
    return out


# ---------------------------------------------------------------- 阶段 C（09:35 开盘确认）

def stage_c(cfg, cli, root):
    """开盘 5 分钟后回看：竞价的高开/低开有没有被资金认账。"""
    now = now_bj()
    date = now.strftime("%Y-%m-%d")
    st = cfg["report"]["state_dir"]
    path_a = os.path.join(root, st, f"{date}.A.json")
    path_b = os.path.join(root, st, f"{date}.B.json")
    if not os.path.exists(path_a):
        print(f"[C] 缺 {date} 的 A 阶段数据，退出")
        return None
    data_a = json_load(path_a)
    data_b = json_load(path_b) if os.path.exists(path_b) else None
    pool = data_a.get("pool") or []
    if not pool:
        print("[C] 候选池为空")
        return None

    quotes = sources.fetch_sina_quotes(cli, [(p["market"], p["code"]) for p in pool])
    dates = {q.get("date") for q in quotes.values()}
    if date not in dates:
        print(f"[C] 今日无行情（{dates}），判定非交易日")
        return {"trading": False, "date": date}

    bmap = {x["code"]: x for x in (data_b or {}).get("stocks", [])}
    strong = cfg.get("confirm", {}).get("strong_open", 1.5)
    weak = cfg.get("confirm", {}).get("weak_open", -1.5)

    rows = []
    for p in pool:
        q = quotes.get(p["code"])
        if not q:
            continue
        prev_close = q["prev_close"] or p.get("price") or 0
        open_px, price = q["open"], q["price"]
        limit_pct = 20.0 if p["code"].startswith(("300", "301", "688", "689")) else 10.0
        limit_price = round(prev_close * (1 + limit_pct / 100.0), 2)
        auc = round((open_px / prev_close - 1) * 100, 2) if prev_close and open_px > 0 else None
        now_pct = round((price / prev_close - 1) * 100, 2) if prev_close and price > 0 else None
        o2n = round((price / open_px - 1) * 100, 2) if open_px > 0 else None
        is_limit = price >= limit_price - 0.01
        if is_limit:
            verdict = "封板"
        elif o2n is not None and o2n >= strong and (auc is None or now_pct > auc):
            verdict = "确认走强"
        elif o2n is not None and o2n <= weak:
            verdict = "兑现走弱"
        else:
            verdict = "分歧震荡"
        b = bmap.get(p["code"], {})
        rows.append({**p, "auction_pct": auc, "now_pct": now_pct, "open_to_now": o2n,
                     "limit_price": limit_price, "is_limit": is_limit,
                     "high_pct": round((q.get("high") or 0) / prev_close * 100 - 100, 2) if prev_close else None,
                     "amount_now": q["amount"],
                     "day_amount_ratio": round(q["amount"] / p["amount"], 4) if p.get("amount") else 0.0,
                     "auction_verdict": b.get("verdict", "-"), "rank_label": b.get("rank_label", "-"),
                     "value_score": b.get("value_score"), "verdict": verdict})

    sec_out = []
    by_sec = {}
    for r in rows:
        by_sec.setdefault(r["sector"], []).append(r)

    for name, arr in by_sec.items():
        vals = [x["open_to_now"] for x in arr if x["open_to_now"] is not None]
        avg = round(statistics.mean(vals), 2) if vals else None
        n_limit = sum(1 for x in arr if x["is_limit"])
        n_strong = sum(1 for x in arr if x["verdict"] == "确认走强")
        n_weak = sum(1 for x in arr if x["verdict"] == "兑现走弱")
        if n_limit or (avg is not None and avg >= 1.0):
            sec_v = "确认走强"
        elif avg is not None and avg <= -1.0:
            sec_v = "兑现走弱"
        else:
            sec_v = "分歧"
        sec_out.append({"name": name, "avg_open_to_now": avg, "limit": n_limit,
                        "strong": n_strong, "weak": n_weak, "count": len(arr), "verdict": sec_v})

    sec_out.sort(key=lambda x: -(x["avg_open_to_now"] if x["avg_open_to_now"] is not None else -99))
    rows.sort(key=lambda x: -(x["open_to_now"] if x["open_to_now"] is not None else -99))

    out = {"date": date, "checked_at": now.isoformat(timespec="seconds"), "trading": True,
           "sectors": sec_out, "stocks": rows}
    json_dump(out, os.path.join(root, st, f"{date}.C.json"))
    md = render_c(out, cfg)
    for name in (f"{date}.c.md", "latest.c.md"):
        with open(os.path.join(root, cfg["report"]["out_dir"], name), "w", encoding="utf-8") as f:
            f.write(md)
    print(md)
    return out
