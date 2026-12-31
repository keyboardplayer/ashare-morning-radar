"""数据源层。

主源：东方财富（push2 / push2ex / np-listapi），信息最全但会限流。
备源：新浪财经（行业/概念板块 + 行情快照），限流宽松。
任一主源不可用时自动降级，保证 09:25 那一枪打得出去。
"""
import json
import re
import time
from datetime import datetime, timedelta

SINA_BOARD_URL = "http://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=class"
SINA_IND_URL = "http://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"
SINA_MEMBER_URL = ("http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                   "Market_Center.getHQNodeData?page=1&num={size}&sort=amount&asc=0&node={node}")


# ---------------------------------------------------------------- 清洗工具

def _clean_html(t: str) -> str:
    t = re.sub(r"<[^>]+>", "", t or "")
    t = t.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    return re.sub(r"\s+", " ", t).strip()


def _parse_dt(s: str) -> datetime:
    return datetime.strptime(s.strip()[:19], "%Y-%m-%d %H:%M:%S")


def _fmt_time(v):
    """92500 -> 09:25:00"""
    try:
        n = int(v)
        return f"{n // 10000:02d}:{(n % 10000) // 100:02d}:{n % 100:02d}"
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------- 新闻

def fetch_sina_flash(cli, cutoff: datetime, max_pages=30, page_size=100):
    out = []
    for page in range(1, max_pages + 1):
        url = ("https://zhibo.sina.com.cn/api/zhibo/feed"
               f"?page={page}&page_size={page_size}&zhibo_id=152&tag_id=0&dire=f&dpc=1")
        data = cli.json(url)
        lst = (((data or {}).get("result") or {}).get("data") or {}).get("feed", {}).get("list") or []
        if not lst:
            break
        stop = False
        for it in lst:
            ts = it.get("create_time") or ""
            if not ts:
                continue
            dt = _parse_dt(ts)
            if dt < cutoff:
                stop = True
                continue
            text = _clean_html(it.get("rich_text"))
            if len(text) < 8:
                continue
            out.append({"time": dt, "text": text, "source": "新浪7x24", "weight": 1.0})
        if stop:
            break
        time.sleep(0.25)
    return out


def fetch_em_news(cli, cutoff: datetime, pages=2, page_size=50):
    out = []
    try:
        for page in range(1, pages + 1):
            url = ("https://np-listapi.eastmoney.com/comm/web/getNewsByColumns"
                   f"?client=web&biz=web_news_col&column=345&order=1&needInteractData=0"
                   f"&page_index={page}&page_size={page_size}&req_trace=1")
            data = cli.json(url)
            rows = (((data or {}).get("data") or {}).get("list")) or []
            if not rows:
                break
            for r in rows:
                ts = (r.get("showTime") or "")[:19]
                if not ts:
                    continue
                try:
                    dt = _parse_dt(ts)
                except ValueError:
                    continue
                if dt < cutoff:
                    continue
                title = _clean_html(r.get("title"))
                summary = _clean_html(r.get("summary"))
                text = title if len(title) >= 12 else f"{title} {summary}".strip()
                out.append({"time": dt, "text": text, "source": "东财要闻", "weight": 0.9})
            time.sleep(0.4)
    except Exception as e:  # noqa: BLE001
        print(f"[warn] 东财要闻拉取失败，跳过: {e}")
    return out


# ---------------------------------------------------------------- 板块（主：东财）

def _em_board_page(cli, fs: str, pn: int):
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           f"?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3&fs={fs}"
           "&fields=f12,f14,f3,f62,f104,f105")
    return cli.json(url)


def _em_boards(cli):
    out = []
    for fs in ("m:90+t:3", "m:90+t:2"):
        got = []
        for pn in range(1, 8):
            d = _em_board_page(cli, fs, pn)
            diff = ((d or {}).get("data") or {}).get("diff") or []
            if not diff:
                break
            got += diff
            time.sleep(0.4)
        for b in got:
            out.append({"code": b.get("f12"), "name": b.get("f14"),
                        "pct": b.get("f3") if isinstance(b.get("f3"), (int, float)) else None,
                        "main_inflow": b.get("f62") if isinstance(b.get("f62"), (int, float)) else None,
                        "src": "em"})
    return out


# ---------------------------------------------------------------- 板块（备：新浪）

def _sina_boards(cli):
    out = []
    for url in (SINA_BOARD_URL, SINA_IND_URL):
        try:
            raw = cli.get(url, encoding="gbk")
        except Exception as e:  # noqa: BLE001
            print(f"[warn] 新浪板块列表失败: {e}")
            continue
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            continue
        try:
            obj = json.loads(m.group(0))
        except Exception:  # noqa: BLE001
            continue
        for v in obj.values():
            f = str(v).split(",")
            if len(f) < 6:
                continue
            try:
                pct = float(f[5])
            except ValueError:
                pct = None
            out.append({"code": f[0], "name": f[1], "pct": pct, "main_inflow": None, "src": "sina"})
    return out


def load_boards(cli, data_dir="data"):
    """优先级：东财（概念+行业，字段最全）→ 新浪（含成分股，可完整降级）→ 本地快照（仅名称）。"""
    import os

    try:
        boards = _em_boards(cli)
        if len(boards) > 100:
            print(f"[src] 板块列表：东财 {len(boards)} 个")
            return boards, "em"
    except Exception as e:  # noqa: BLE001
        print(f"[warn] 东财板块列表不可用: {e}")

    sina = _sina_boards(cli)
    if len(sina) > 50:
        print(f"[src] 板块列表：新浪 {len(sina)} 个（降级）")
        return sina, "sina"

    snap = []
    if data_dir and os.path.isdir(data_dir):
        for fn in ("concept_boards.json", "industry_boards.json"):
            p = os.path.join(data_dir, fn)
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8") as f:
                    for b in json.load(f):
                        snap.append({"code": b.get("f12"), "name": b.get("f14"),
                                     "pct": None, "main_inflow": None, "src": "em"})
    print(f"[warn] 板块列表：本地快照 {len(snap)} 个（成分股不可用）")
    return snap, "em"


# ---------------------------------------------------------------- 板块成分股

def _em_members(cli, board_code, size):
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           f"?pn=1&pz={size}&po=1&np=1&fltt=2&invt=2&fid=f6&fs=b:{board_code}"
           "&fields=f2,f3,f5,f6,f8,f12,f13,f14,f21")
    d = cli.json(url)
    diff = ((d or {}).get("data") or {}).get("diff") or []
    out = []
    for x in diff:
        out.append({"code": str(x.get("f12")), "name": x.get("f14"),
                    "price": x.get("f2"), "pct": x.get("f3"),
                    "amount": x.get("f6"),
                    "turnover": x.get("f8"), "float_mv": x.get("f21"),
                    "market": x.get("f13")})
    return out


def _sina_members(cli, node, size):
    url = SINA_MEMBER_URL.format(size=size, node=node)
    raw = cli.get(url)
    raw = raw.strip()
    if not raw or raw in ("null", "[]"):
        return []
    rows = json.loads(raw)
    out = []
    for x in rows:
        try:
            sym = str(x.get("symbol") or "")
            out.append({"code": str(x.get("code")), "name": x.get("name"),
                        "price": float(x.get("trade")), "pct": float(x.get("changepercent")),
                        "amount": float(x.get("amount")),
                        "turnover": float(x.get("turnoverratio") or 0),
                        "float_mv": float(x.get("nmc") or 0) * 1e4,
                        "market": 1 if sym.startswith("sh") else 0})
        except (TypeError, ValueError):
            continue
    return out


def fetch_members(cli, board, size=60):
    if board.get("src") == "sina":
        return _sina_members(cli, board["code"], size)
    return _em_members(cli, board["code"], size)


# ---------------------------------------------------------------- 涨停池（东财）

def fetch_limit_up_pool(cli, day: datetime, back_days=7):
    """返回 (日期, {code: {lianban, first_time, seal_amount}})。失败返回 (None, {})。"""
    for k in range(back_days):
        d = (day - timedelta(days=k)).strftime("%Y%m%d")
        url = ("https://push2ex.eastmoney.com/getTopicZTPool"
               f"?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0"
               f"&pagesize=300&sort=fbt:asc&date={d}")
        try:
            data = cli.json(url)
        except Exception as e:  # noqa: BLE001
            print(f"[warn] 涨停池 {d} 拉取失败: {e}")
            continue
        pool = (((data or {}).get("data") or {}).get("pool")) or []
        if pool:
            out = {}
            for p in pool:
                out[str(p.get("c"))] = {
                    "lianban": int(p.get("lbc") or 1),
                    "first_time": _fmt_time(p.get("fbt")),
                    "seal_amount": p.get("fund"),
                }
            return d, out
    return None, {}


# ---------------------------------------------------------------- 行情快照（新浪）

def fetch_sina_quotes(cli, codes_with_market):
    """codes_with_market: [(market, code)], market 0=深 1=沪"""
    out = {}
    BATCH = 60
    for i in range(0, len(codes_with_market), BATCH):
        chunk = codes_with_market[i:i + BATCH]
        syms = ",".join(("sh" if m == 1 else "sz") + c for m, c in chunk)
        raw = cli.get("https://hq.sinajs.cn/list=" + syms,
                      headers={"Referer": "https://finance.sina.com.cn"}, encoding="gbk")
        for line in raw.strip().split("\n"):
            m = re.search(r'hq_str_(?:sh|sz)(\w+)="(.*?)"', line)
            if not m:
                continue
            code, body = m.group(1), m.group(2)
            f = body.split(",")
            if len(f) < 32:
                continue
            try:
                out[code] = {"name": f[0], "open": float(f[1]), "prev_close": float(f[2]),
                             "price": float(f[3]), "volume": float(f[8]), "amount": float(f[9]),
                             "date": f[30], "time": f[31]}
            except ValueError:
                continue
        time.sleep(0.25)
    return out
