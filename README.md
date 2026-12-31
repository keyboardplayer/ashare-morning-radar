# A 股盘前雷达 · ashare-morning-radar

每个交易日早上自动跑两次，把"昨夜消息 → 受益板块 → 候选票 → 集合竞价兑现情况"整理成一份报告，提交回仓库。

- **08:30（北京时间）A 阶段**：抓 overnight 快讯 → 去重打分 → 映射板块 → 建候选股池
- **09:25:05 B 阶段**：抓集合竞价快照 → 判定超预期/符合/不及 → 排龙一/龙二/龙三 → 算性价比
- 结果落在 `reports/latest.am.md`、`reports/latest.md`，直接看这两个文件

> 仅信息整理 + 规则打分，不构成投资建议。

## 一、每天的时间线

| 时间（北京） | 触发 | 做什么 |
|---|---|---|
| 08:30 | Actions cron 首个槽位 | A 阶段：抓取、打分、建池 |
| 08:35 / 08:40 / 08:45 / 08:50 / 08:55 / 09:10 | 兜底槽位 | 若当天 A 还没成功就重跑，成功过则立刻退出 |
| 09:20 | cron | 启动 B 阶段脚本，内部 sleep 到 09:25:05 抓竞价 |
| 09:26 / 09:31 / 09:36 | 兜底槽位 | 同上，B 已成功则跳过 |

失败重试靠两条腿：**cron 多槽位** + **脚本内幂等标记**（`state/YYYY-MM-DD.A.json` 存在就退出）。
另外建议配一个外部定时器直接打 `workflow_dispatch`，见第四节。

## 二、目录

```
ashare-morning-radar/
├─ .github/workflows/premarket.yml   # 定时与触发
├─ config.yaml                       # 所有阈值：打分权重、板块别名、竞价判定
├─ data/concept_boards.json          # 东财概念板块快照（主源挂了时的兜底）
├─ src/run_a.py / run_b.py           # 两个阶段入口
├─ src/radar/                        # net(限速重试) / sources(数据源) / engine(打分映射) / pipeline / report
├─ scripts/run.py                    # 按触发时间自动决定跑 A 还是 B
├─ scripts/dispatch.sh               # 外部定时器触发的示例
├─ state/                            # 当天产物（候选池、竞价结果），用于幂等与追溯
└─ reports/                          # 给人看的 Markdown 报告
```

## 三、几个关键规则（都在 config.yaml 里）

**1. 新闻打分**

```
基础分 = 信源权重(新浪1.0/东财0.9) + 政策词×2.2 + 产业词×1.4 + 风险词×0.8
时效衰减 = 0.5 ^ (距今天数 / 6小时)
映射加成 = 1 + 0.15 × 命中板块数(最多算3个)
传闻惩罚 ×0.35    转载惩罚 ÷ (1 + 0.08×(转载数-1))
```

**2. 板块映射**：`sector_alias` 里维护「关键词 → 板块名」，运行时先精确匹配再包含匹配。
名字对不上会在日志里留痕，改 config 即可，不用动代码。

**3. 竞价判定**（相对**同板块中位数**，不是相对昨收）

| 条件 | 判定 |
|---|---|
| 高于板块中位 3 个点，且竞价额/昨日成交额 ≥ 3% | 超预期 |
| 低于板块中位 3 个点 | 不及预期 |
| 其他 | 符合预期 |

**4. 龙头梯队**：`连板数 → 昨日是否涨停 → 首封时间 → 昨日成交额` 依次排，前三分列龙一/龙二/龙三。

**5. 性价比分**：`0.45×胜率 + 0.35×赔率 − 0.20×拥挤度`
- 胜率 = 相对板块中位的竞价强度 + 竞价额占比
- 赔率 = 100 − 16×连板数 − 0.9×竞价涨幅（越没兑现、位置越低越高）
- 拥挤度 = 竞价额占比 × 6（越高越挤）

## 四、部署

```bash
# 1. 建仓库并推送（已登录 gh 的情况）
gh repo create ashare-morning-radar --public --source=. --push

# 2. 手动验一次 A 阶段
gh workflow run premarket.yml -f stage=a -f force=true
gh run watch

# 3. 看报告
https://raw.githubusercontent.com/<你的账号>/ashare-morning-radar/main/reports/latest.am.md
```

**外部定时器（推荐，比 Actions cron 准）**：用 cron-job.org 或 Cloudflare Worker，每个交易日 08:30、09:20 各打一次：

```bash
curl -X POST \
  -H "Authorization: Bearer <细粒度 PAT，actions:write>" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/<owner>/<repo>/actions/workflows/premarket.yml/dispatches" \
  -d '{"ref":"main","inputs":{"stage":"auto","force":"false"}}'
```

> 为什么要外部触发：GitHub 的 schedule 是 best-effort，高负载时可能延迟十几分钟或直接丢掉，整点/半点最容易丢；`workflow_dispatch` 走的是另一条队列，几秒内就起。

## 五、数据源与降级

| 用途 | 主源 | 备源 |
|---|---|---|
| 快讯 | 新浪财经 7x24 | 东方财富要闻 |
| 板块清单 | 仓库内快照 `data/*.json`（每周刷新一次） | 新浪概念/行业 221 个 |
| 板块成分 | 东财 push2（每个板块 1 次请求） | 新浪同名/近名板块 |
| 涨停池/连板 | 东财 push2ex | 无（降级时连板显示 `-`） |
| 集合竞价快照 | 新浪 hq.sinajs.cn | 无 |

**为什么板块清单不进每日请求**：实测东财 `push2` 对同一 IP 大约 4~5 次请求后开始返回 502 / 断连，
每天 08:30 拉 11 页板块列表必挂。所以把板块清单当静态元数据，由 `boards-refresh` 这个 workflow 每周日刷一次，
每日只保留 4 次成分股请求（正好卡在额度内），失败了再退到新浪同名板块。

东财 `push2` 对同一 IP 有频率限制，实测连续快速请求十几次会被拒连（表现为 `GET failed ... Remote end closed`）。
代码里已做：**按域名 1 秒限速 + 4 次指数退避重试 + 失败自动切新浪**。日志出现 `板块列表：新浪 ...（降级）` 就说明主源被限流了，不影响当天出报告。

## 六、已知限制

1. 非交易日不判断：节假日只按周末规避，工作日遇假期时 B 阶段会因"今日无行情"自动退出，不会误报。
2. 竞价额占比依赖 A 阶段存下的昨日成交额；A 阶段没跑成时该字段为 0。
3. 09:25:05 抓的数在新浪可能有几秒延迟，脚本会重试 5 次等 `open` 落位。
4. 板块映射靠 config 里的别名表，冷门题材可能匹配不上，属于维护成本。
5. 9:30 后的走势没有纳入，竞价只是"开盘那一刻的投票"，不代表全天。
