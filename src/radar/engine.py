"""核心逻辑：新闻打分、聚类、板块映射、候选池、竞价判定、龙头与性价比排序。"""
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo

    BJ = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001
    BJ = timezone(timedelta(hours=8))


# ---------------------------------------------------------------- 基础工具

def now_bj() -> datetime:
    """北京时间，统一用 naive datetime，避免与数据源的时间戳比较时报错。"""
    return datetime.now(BJ).replace(tzinfo=None)


def load_config(path: str) -> dict:
    import yaml

    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def prev_trade_close(now: datetime) -> datetime:
    """上一个交易日的 15:00 收盘时刻。

    盘前（<15:00，常规 08:30 跑）取前一个工作日；收盘后手动跑则取当天 15:00，
    保证窗口永远是「上一个交易日收盘之后 → 现在」。
    节假日不做判断，遇假期窗口会自然变长（新闻照常取，只是没有竞价数据）。
    """
    if now.hour >= 15:
        d = now.date()
    else:
        d = now.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return datetime(d.year, d.month, d.day, 15, 0, 0)


def json_dump(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def json_load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- 新闻打分

def _norm_text(t: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", t)


def _shingles(t: str, n=4):
    if len(t) < n:
        return {t} if t else set()
    return {t[i:i + n] for i in range(len(t) - n + 1)}


def cluster_news(items, thresh=0.45):
    """同一事件多家转载合并，保留最早的一条，dup=转载数。"""
    items = sorted(items, key=lambda x: x["time"], reverse=True)
    reps = []
    for it in items:
        s = _shingles(_norm_text(it["text"]))
        merged = False
        for r in reps:
            if abs(len(s) - len(r["sh"])) > 40:
                continue
            union = len(s | r["sh"])
            if union and len(s & r["sh"]) / union >= thresh:
                r["dup"] += 1
                if it["weight"] > r["weight"]:
                    r["source"] = it["source"]
                    r["weight"] = it["weight"]
                    r["text"] = it["text"]
                if it["time"] < r["time"]:
                    r["time"] = it["time"]
                merged = True
                break
        if not merged:
            reps.append({"text": it["text"], "time": it["time"], "source": it["source"],
                         "weight": it["weight"], "dup": 1, "sh": s})
    return reps


def _count_hits(text, words):
    return sum(1 for w in words if w in text)


def score_news(cl, cfg, now, matched_board_cnt=0):
    sc = cfg["scoring"]
    n = cfg["news"]
    text = cl["text"]
    policy = min(_count_hits(text, n["policy_keywords"]), 3) * sc["w_policy"]
    catalyst = min(_count_hits(text, n["catalyst_keywords"]), 3) * sc["w_catalyst"]
    negative = min(_count_hits(text, n["negative_keywords"]), 2) * sc["w_negative"]
    rumor = _count_hits(text, n["rumor_keywords"]) > 0
    hours = max((now - cl["time"]).total_seconds() / 3600.0, 0.0)
    recency = 0.5 ** (hours / max(n["half_life_hours"], 0.1))
    base = cl["weight"] * sc["w_source"] + policy + catalyst + negative
    if rumor:
        base *= sc["rumor_penalty"]
    base *= (1 + sc["mapping_bonus"] * min(matched_board_cnt, 3))
    # 转载多的反而降一点权：说明信息已被充分扩散
    base *= 1.0 / (1.0 + 0.08 * (cl.get("dup", 1) - 1))
    tags = []
    if policy > 0:
        tags.append("政策")
    if catalyst > 0:
        tags.append("产业")
    if negative > 0:
        tags.append("风险")
    if rumor:
        tags.append("未证实")
    return round(base * recency + 1.0, 2), tags


# ---------------------------------------------------------------- 板块映射

def is_junk_board(name: str, cfg) -> bool:
    return any(p in name for p in cfg["sector"]["junk_patterns"])


def _strip_suffix(name: str) -> str:
    s = re.sub(r"(概念|Ⅲ|Ⅱ|Ⅰ)$", "", name)
    s = re.sub(r"[（(].*?[)）]", "", s)
    return s.strip()


class BoardIndex:
    def __init__(self, boards, cfg):
        self.cfg = cfg
        self.boards = {b["name"]: b for b in boards}
        self.names = [b["name"] for b in boards if not is_junk_board(b["name"], cfg)]
        self.by_core = {}
        for n in self.names:
            core = _strip_suffix(n)
            if len(core) >= 3:
                self.by_core.setdefault(core, n)

    def resolve(self, name: str):
        if name in self.boards:
            return name
        cands = [n for n in self.names if name in n]
        if cands:
            return sorted(cands, key=len)[0]
        cands = [n for n in self.names if n in name]
        if cands:
            return sorted(cands, key=len)[0]
        return None

    def match(self, text: str):
        """返回 [(板块名, 权重)]"""
        hits = {}
        for kw, targets in (self.cfg["sector"].get("sector_alias") or {}).items():
            if kw and kw in text:
                for t in targets:
                    b = self.resolve(t)
                    if b:
                        hits[b] = max(hits.get(b, 0), 1.6)
        for core, name in self.by_core.items():
            if core in text and name not in hits:
                hits[name] = 1.0
        return list(hits.items())


# ---------------------------------------------------------------- 阶段 A

def build_stage_a(cfg, cli, now, news_items, boards):
    idx = BoardIndex(boards, cfg)

    clusters = cluster_news(news_items)
    for c in clusters:
        c["board_hits"] = idx.match(c["text"])
    for c in clusters:
        c["score"], c["tags"] = score_news(c, cfg, now, len(c["board_hits"]))
    clusters.sort(key=lambda x: -x["score"])
    top = clusters[: cfg["news"]["top_n"]]

    # 板块得分 = 命中的要闻分 × 权重 累加
    sec = {}
    for rank, c in enumerate(top, 1):
        # 一条要闻命中越多板块，说明越"泛"，按 sqrt 稀释，避免综合类表态霸榜
        dilute = 1.0 / math.sqrt(max(len(c["board_hits"]), 1))
        for bname, w in c["board_hits"]:
            d = sec.setdefault(bname, {"name": bname, "score": 0.0, "news_rank": []})
            d["score"] += c["score"] * w * dilute
            d["news_rank"].append(rank)
    for bname, d in sec.items():
        b = idx.boards.get(bname, {})
        d["code"] = b.get("code")
        d["src"] = b.get("src", "em")
        d["pct"] = b.get("pct")
        d["main_inflow"] = b.get("main_inflow")
        d["score"] = round(d["score"], 2)

    sectors = sorted(sec.values(), key=lambda x: -x["score"])
    sectors = [s for s in sectors if s["score"] >= cfg["sector"]["min_score"] and s["code"]]
    sectors = sectors[: cfg["sector"]["top_n"]]

    news_out = [{
        "rank": i, "time": c["time"].strftime("%m-%d %H:%M"), "source": c["source"],
        "score": c["score"], "dup": c["dup"], "text": c["text"][:120],
        "boards": [b for b, _ in c["board_hits"]], "tags": c["tags"],
    } for i, c in enumerate(top, 1)]

    stats = {"clusters": len(clusters)}
    return clusters, top, sectors, news_out, stats
