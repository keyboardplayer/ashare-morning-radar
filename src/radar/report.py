"""把结果渲染成 Markdown，供仓库提交 / 会话里直接看。"""
import os

DISCLAIMER = "以上为公开信息整理与规则化打分，不构成投资建议，据此操作风险自担。"


def _yi(v):
    if not isinstance(v, (int, float)):
        return "-"
    return f"{v / 1e8:.2f}"


def _pct(v):
    if not isinstance(v, (int, float)):
        return "-"
    return f"{v:+.2f}%"


def render_a(data, cfg):
    d = data["date"]
    ts = data["generated_at"][11:16]
    L = []
    L.append(f"# A股盘前雷达 · {d} 盘前")
    L.append("")
    L.append(f"> 生成时间 {ts}（北京时间）｜窗口 {data['window']['from'][5:16].replace('T', ' ')} → {data['window']['to'][11:16]}"
             f"｜原始快讯 {data['counts']['news_raw']} 条 → 去重后 {data['counts']['clusters']} 条")
    L.append("> 信源：新浪财经 7x24、东方财富要闻｜板块：东财（主源）/ 新浪（降级）")
    L.append("")
    L.append("## 一、盘前要闻")
    L.append("")
    L.append("| # | 时间 | 分 | 标签 | 要闻 | 映射板块 |")
    L.append("|---|---|---|---|---|---|")
    for n in data["news"]:
        text = n["text"].replace("|", "｜").replace("\n", " ")
        L.append(f"| {n['rank']} | {n['time']} | {n['score']} | {'/'.join(n['tags']) or '-'} | {text} | "
                 f"{'、'.join(n['boards'][:3]) or '-'} |")
    L.append("")
    L.append("## 二、受影响最大的板块")
    L.append("")
    if not data["sectors"]:
        L.append("_今日盘前没有板块达到阈值，不输出。_")
    else:
        L.append("| 板块 | 综合分 | 昨日成分中位涨幅 | 候选数 | 关联要闻 |")
        L.append("|---|---|---|---|---|")
        for s in data["sectors"]:
            L.append(f"| {s['name']} | {s['score']} | {_pct(s.get('pct'))} | {len(s.get('stocks') or [])} | "
                     f"{'、'.join('#' + str(i) for i in s['news_rank'])} |")
    L.append("")
    L.append("## 三、板块梯队（昨日涨停/连板已标注）")
    for s in data["sectors"]:
        L.append("")
        L.append(f"### {s['name']}（{len(s['stocks'])} 只候选）")
        L.append("")
        if not s["stocks"]:
            L.append("_概念成分股未取到（东财接口限流或板块名未匹配），本板块只保留要闻映射。_")
            continue
        L.append("| 代码 | 名称 | 昨日涨幅 | 成交额(亿) | 换手 | 流通市值(亿) | 连板 | 首封 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for k in s["stocks"]:
            lb = k["lianban"] if k["lianban"] else "-"
            L.append(f"| {k['code']} | {k['name']} | {_pct(k.get('pct'))} | {_yi(k.get('amount'))} | "
                     f"{(str(k.get('turnover')) + '%') if k.get('turnover') is not None else '-'} | "
                     f"{_yi(k.get('float_mv'))} | {lb} | {k['first_time'] or '-'} |")
    L.append("")
    L.append("## 四、下一步")
    L.append("")
    L.append("- 09:25:05 自动抓集合竞价快照，按板块中位涨跌幅判定 超预期/符合/不及。")
    L.append(f"- 候选池共 {len(data['pool'])} 只，竞价阶段按「身位 → 首封时间 → 成交额」排龙一/龙二/龙三。")
    L.append("")
    L.append(f"_{DISCLAIMER}_")
    return "\n".join(L)


def render_b(out, data_a, cfg):
    L = []
    L.append(f"# A股盘前雷达 · {out['date']} 竞价验证")
    L.append("")
    if not out.get("trading"):
        L.append("> 今日非交易日（行情日期不是今天），流程自动跳过。")
        return "\n".join(L)
    L.append(f"> 检查时间 {out['checked_at'][11:19]}（北京时间）｜集合竞价 09:25 快照")
    L.append("")
    L.append("## 一、板块整体竞价")
    L.append("")
    L.append("| 板块 | 中位涨幅 | 候选数 | 超预期数 | 结论 |")
    L.append("|---|---|---|---|---|")
    for s in out["sectors"]:
        L.append(f"| {s['name']} | {_pct(s['median_pct'])} | {s['count']} | {s['beat']} | {s['verdict']} |")
    L.append("")
    L.append("## 二、个股竞价明细")
    L.append("")
    L.append("| 板块 | 梯队 | 代码 | 名称 | 连板 | 竞价涨幅 | 竞价额占比 | 判定 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for x in out["stocks"]:
        L.append(f"| {x['sector']} | {x.get('rank_label', '-')} | {x['code']} | {x['name']} | "
                 f"{x['lianban'] or '-'} | {_pct(x.get('auction_pct'))} | "
                 f"{(x.get('amount_ratio') or 0) * 100:.2f}% | {x['verdict']} |")
    L.append("")
    L.append("## 三、性价比排序（规则打分，非预测）")
    L.append("")
    L.append("| 名次 | 代码 | 名称 | 板块 | 梯队 | 性价比分 | 竞价判定 |")
    L.append("|---|---|---|---|---|---|---|")
    for x in out["picks"]:
        L.append(f"| {x['pick_rank']} | {x['code']} | {x['name']} | {x['sector']} | "
                 f"{x.get('rank_label', '-')} | {x['value_score']} | {x['verdict']} |")
    L.append("")
    L.append("_打分明细：0.45×胜率（相对板块中位的竞价强度）+ 0.35×赔率（连板越少、高开越少越高）- 0.20×拥挤度（竞价额占比越高越挤）。_")
    L.append("")
    L.append(f"_{DISCLAIMER}_")
    return "\n".join(L)


def render_c(out, cfg):
    L = []
    L.append(f"# A股盘前雷达 · {out['date']} 开盘确认（09:35）")
    L.append("")
    if not out.get("trading"):
        L.append("> 今日非交易日（行情日期不是今天），流程自动跳过。")
        return "\n".join(L)
    L.append(f"> 检查时间 {out['checked_at'][11:19]}（北京时间）｜比较基准：今日开盘价")
    L.append("> 开盘后涨跌 =（现价 ÷ 今开 − 1）；「封板」按主板 10%、创业板/科创板 20% 的涨停价判定。")
    L.append("")
    L.append("## 一、板块开盘 5 分钟")
    L.append("")
    L.append("| 板块 | 开盘后均值 | 封板 | 走强 | 走弱 | 结论 |")
    L.append("|---|---|---|---|---|---|")
    for s in out["sectors"]:
        L.append(f"| {s['name']} | {_pct(s['avg_open_to_now'])} | {s['limit']} | {s['strong']} | {s['weak']} | {s['verdict']} |")
    L.append("")
    L.append("## 二、个股开盘表现")
    L.append("")
    L.append("| 板块 | 梯队 | 代码 | 名称 | 竞价涨幅 | 现价涨幅 | 开盘后 | 最高 | 成交额/昨日 | 竞价判定 | 开盘判定 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for x in out["stocks"]:
        L.append(f"| {x['sector']} | {x.get('rank_label', '-')} | {x['code']} | {x['name']} | "
                 f"{_pct(x.get('auction_pct'))} | {_pct(x.get('now_pct'))} | {_pct(x.get('open_to_now'))} | "
                 f"{_pct(x.get('high_pct'))} | {(x.get('day_amount_ratio') or 0) * 100:.1f}% | "
                 f"{x.get('auction_verdict', '-')} | {x['verdict']} |")
    L.append("")
    L.append("## 三、怎么看这张表")
    L.append("")
    L.append("- **竞价判定 → 开盘判定** 两列对照着看：竞价「超预期」且开盘「确认走强」= 市场认账；")
    L.append("  竞价「超预期」但开盘「兑现走弱」= 高开就是出货，属典型的预期兑现。")
    L.append("- 竞价「不及预期」但开盘「确认走强」= 低开被抢筹，属于分歧转一致。")
    L.append("")
    L.append(f"_{DISCLAIMER}_")
    return "\n".join(L)


def write_latest_json(root, obj, name="latest.json"):
    import json
    path = os.path.join(root, "reports", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
