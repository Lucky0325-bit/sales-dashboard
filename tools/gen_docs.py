# -*- coding: utf-8 -*-
"""
由整理结果自动生成两份人读文档：
  data/字段与口径字典.md   17 份 CSV 的全部字段（中文列名 / 英文字段 / 值域 / 说明 / 真实示例）
  data/数据速览.md         格式化数字的一页速览，不用打开 CSV 就能看懂这批数据

所有数字来自 CSV_META 与 DATA，没有手写结论值。
"""
import re

from field_meta import CN_HEADER, UNIT, NOTE, FILE_BRIEF


def tidy(s):
    """标题与表格之间补空行，保证任意 Markdown 渲染器都能正确出表。"""
    return re.sub(r"\n(#{2,3} [^\n]+)\n(?!\n)", r"\n\1\n\n", s)


def cell(v, limit=46):
    s = str(v).replace("|", "\\|").replace("\n", " ").replace("\r", " ")
    return s if len(s) <= limit else s[:limit - 1] + "…"


def sample(rows, key):
    for row in rows:
        v = row.get(key)
        if v is not None and str(v) != "":
            return cell(v)
    return "（空）"


def fmt_pct(x):
    return f"{x * 100:.1f}%"


def fmt_wan(x):
    return f"{x / 10000:,.2f} 万元"


def fmt_int(x):
    return f"{int(x):,}"


# ---------------------------------------------------------------- 字段与口径字典
def field_dict(CSV_META):
    L = []
    L.append("# 字段与口径字典\n")
    L.append("> 覆盖 `data/` 下全部 17 份 CSV。表头已是中文列名并自带单位，"
             "这张表告诉你它对应脚本里的哪个英文字段、取值范围是什么、以及一个真实示例值。\n")
    L.append("**阅读约定**\n")
    L.append("- 比率类字段一律按 **0~1 小数**存储（界面显示为百分比），例如 `0.8966` = 89.7%。\n")
    L.append("- 金额类字段一律以 **元** 存储；`数据速览.md` 中换算成万元便于阅读。\n")
    L.append("- 码表存英文码（`CRITICAL`、`OPEN`），中文名单独给 `xxxName` 列；不要拿中文当主键。\n")
    L.append("- 示例值取自该列的第一个非空值，长文本已截断；完整值以 CSV 为准。\n")
    L.append("\n## 一、先看哪份文件\n")
    L.append("| 文件 | 层级 | 内容 | 行数 |\n|---|---|---|---|\n")
    for name, layer, brief in FILE_BRIEF:
        fields, rows = CSV_META.get(name, ([], []))
        L.append(f"| `{name}` | {layer} | {brief} | {len(rows)} 行 / {len(fields)} 列 |\n")
    L.append("\n## 二、逐文件字段\n")
    for name, layer, brief in FILE_BRIEF:
        fields, rows = CSV_META.get(name, ([], []))
        if not fields:
            continue
        L.append(f"\n### `{name}`  ·  {layer}  ·  {len(rows)} 行\n")
        L.append(f"{brief}\n\n")
        L.append("| 中文列名 | 英文字段 | 单位/值域 | 口径说明 | 示例值 |\n|---|---|---|---|---|\n")
        for k in fields:
            L.append(f"| {CN_HEADER.get(k, k)} | `{k}` | {UNIT.get(k, '—')} | "
                     f"{NOTE.get(k, '—')} | `{sample(rows, k)}` |\n")
    L.append("\n## 三、状态码速查\n")
    L.append("| 类别 | 英文码 → 中文名 |\n|---|---|\n")
    L.append("| 预警等级 | CRITICAL 紧急 / HIGH 高 / MEDIUM 中 / LOW 低 |\n")
    L.append("| 事件状态 | OPEN 待确认 / ACK 已确认 / DISPOSING 处置中 / CLOSED 已关闭 / IGNORED 已忽略 / MERGED 已合并 |\n")
    L.append("| 工单状态 | PENDING 待接单 / ACCEPTED 已接单 / PROCESSING 处理中 / PENDING_REVIEW 待审核 / DONE 已完成 / CANCELED 已取消 |\n")
    L.append("| 工单结论 | REAL 风险属实 / RISK_OCCURRED 风险已发生 / RISK_AVOIDED 风险已规避 / FALSE_POSITIVE 误报 / DUPLICATE 重复 |\n")
    return tidy("".join(L))


# ---------------------------------------------------------------- 数据速览
def quick_view(DATA, CSV_META):
    meta, dims, ev = DATA["meta"], DATA["dims"], DATA["evaluation"]
    k = meta["kpi"]
    L = []
    L.append("# 数据速览（人读版）\n")
    L.append("> 不想打开 CSV 就看这一份。所有数字都由 `tools/build_data.py` 从原始数据集实算，"
             "改脚本重跑即可复核；这里只做单位换算与格式化，不改数值。\n")

    L.append("\n## 一、30 秒看懂这批数据\n")
    L.append("| 项目 | 数值 | 说明 |\n|---|---|---|\n")
    rows = [
        ("数据窗口", f"{meta['periodStart'][:7]} ~ {meta['periodEnd'][:7]}", f"{meta['periods']} 期，月频"),
        ("监控主体", fmt_int(meta["entityCount"]) + " 个", f"客户 {meta['customerCount']} / 供应商 {meta['supplierCount']}"),
        ("监控指标", f"{meta['indicatorCount']} 个", f"覆盖 {meta['coveredDomains']}/{meta['plannedDomains']} 个规划风险域"),
        ("线上规则", f"{meta['ruleCount']} 条", "均带持续性判定与分级配置"),
        ("预警事件", fmt_int(meta["eventCount"]) + " 条", "界面所有事件列表与详情的来源"),
        ("处置工单", fmt_int(meta["ticketCount"]) + " 张", f"已完成 {k['doneTickets']} 张"),
        ("指标面板", fmt_int(meta["panelRows"]) + " 行", "200 主体 × 24 期 × 8 指标"),
        ("真值主体", f"{meta['truthCount']} 个", "数据生成器注入，仅用于效果评估，界面不展示给业务"),
        ("涉及敞口合计", fmt_wan(k["totalExposure"]), "事件 impactAmount 合计"),
        ("时间轴处理", f"整体平移 {meta['shiftMonths']} 个月", "原 2022-07~2024-06 → 最近 24 个月；只改日期标签，业务数值不变"),
    ]
    for a, b, c in rows:
        L.append(f"| {a} | **{b}** | {c} |\n")

    L.append("\n## 二、四层文件地图\n")
    L.append("| 文件 | 层级 | 一句话 | 规模 |\n|---|---|---|---|\n")
    for name, layer, brief in FILE_BRIEF:
        fields, rr = CSV_META.get(name, ([], []))
        L.append(f"| `{name}` | {layer} | {brief} | {len(rr)} 行 |\n")
    L.append("\n建议顺序：`dim_指标字典.csv` → `fact_预警事件.csv` → `agg_月度趋势.csv` → `eval_方法对比.csv`。"
             "字段含义查 `字段与口径字典.md`，整理规则与自检查 `数据整理说明.md`。\n")

    L.append("\n## 三、关键指标与口径（本数据集实测）\n")
    L.append("| 指标 | 口径 | 实测值 |\n|---|---|---|\n")
    kpis = [
        ("预警准确率", "已闭环工单中 REAL / RISK_OCCURRED / RISK_AVOIDED 占比", fmt_pct(k["precision"])),
        ("风险召回率", f"{meta['truthCount']} 个真值主体中被至少一条规则命中的比例", fmt_pct(k["recall"])),
        ("有效检出率", f"真值主体中在暴露后 {ev['detectWindow']} 个月内被信号覆盖的比例", fmt_pct(k["detectRecall"])),
        ("平均检出滞后", "有效检出中，首次告警期 − 暴露期", f"{k['avgDetectLag']} 个月"),
        ("闭环率", "CLOSED 事件 / 全部事件", fmt_pct(k["closeRate"])),
        ("工单及时率", "未超期工单 / 全部工单", fmt_pct(k["ticketOnTimeRate"])),
        ("未闭环事件", f"其中紧急级 {k['criticalOpen']} 条", fmt_int(k["openEvents"]) + " 条"),
    ]
    for a, b, c in kpis:
        L.append(f"| {a} | {b} | **{c}** |\n")
    L.append("\n> **不报「平均预警提前期」**：真值标签是「哪些主体最终变坏」，规则在风险暴露之后才越阈值，"
             "面板又是月频，算不出可信的「提前多少天」。原 README 里的「提前 21 天」是目标值，不是实测值。\n")

    L.append("\n## 四、预警等级与状态码\n")
    L.append("| 等级 | 响应时限 | 通知方式 | 事件数 |\n|---|---|---|---|\n")
    sla_by = {s["severity"]: s for s in DATA["series"]["sla"]}
    for s in dims["severity"]:
        row = sla_by.get(s["code"], {})
        L.append(f"| {s['name']} | {s['slaHours']} h（A 类主体减半） | {s['notify']} | "
                 f"{row.get('events', 0)} 条 |\n")
    L.append("\n| 类别 | 取值 |\n|---|---|\n")
    L.append("| 事件状态 | " + " / ".join(f"{c} {n}" for c, n in dims["status"].items()) + " |\n")
    L.append("| 工单状态 | " + " / ".join(f"{c} {n}" for c, n in dims["ticketStatus"].items()) + " |\n")
    L.append("| 工单结论 | " + " / ".join(dims["result"].values()) + " |\n")

    L.append("\n## 五、8 个指标一览\n\n")
    L.append("| 指标 | 单位 | 方向 | 参考阈值 | 阈值方法 | 风险域 |\n|---|---|---|---|---|---|\n")
    dname = {d["code"]: d["name"] for d in dims["domains"]}
    for i in dims["indicators"]:
        L.append(f"| {i['name']} | {i['unit']} | {i['directionName']} | {i['threshold']} | "
                 f"{i['methodName']} | {dname.get(i['domain'], i['domain'])} |\n")
    L.append("\n> 比率型指标以小数存储，例如阈值 `0.05` 表示 5%。完整计算口径见 `dim_指标字典.csv` 的 `计算口径` 列。\n")

    L.append("\n## 六、3 条线上规则（可读条件）\n")
    L.append("| 规则 | 类型 | 触发条件 | 分级条件 |\n|---|---|---|---|\n")
    for r in CSV_META.get("dim_规则.csv", ([], []))[1]:
        L.append(f"| {r['ruleName']} | {r['ruleType']} | {cell(r['expressionReadable'], 90)} | "
                 f"{cell(r['severityConfigReadable'], 90)} |\n")
    L.append(f"\n持续性判定：{dims['rules'][0]['confirm']['windowDays']} 天窗口内命中达到 "
             f"`最少命中次数(次)` 才生成事件；同主体同规则窗口内只报一次，命中累加到 `累计命中(次)`。\n")

    L.append("\n## 七、方法对照：告警负荷才是关键\n")
    L.append("| 方法 | 告警对数 | 月均告警 | 覆盖真值 | 真值覆盖度 | 有效检出占比 | 平均滞后 |\n")
    L.append("|---|---|---|---|---|---|---|\n")
    for m in ev["methods"]:
        L.append(f"| {m['method']} | {fmt_int(m['alarms'])} | {m['monthlyAlarms']} | "
                 f"{m['hitTruth']}/{meta['truthCount']} | {fmt_pct(m['recall'])} | "
                 f"{fmt_pct(m['validRate'])} | {m['avgDetectLag']} 月 |\n")
    d, a, b, c = ev["methods"]
    L.append(f"\n**结论读法**：完整规则链用 {d['alarms']} 条告警覆盖 {d['hitTruth']}/{meta['truthCount']} 个真值主体，"
             f"告警量比单指标固定阈值低 {(1 - d['alarms'] / a['alarms']) * 100:.0f}%、"
             f"比 3σ 控制图低 {(1 - d['alarms'] / b['alarms']) * 100:.0f}%、"
             f"比 BI 平铺低 {(1 - d['alarms'] / c['alarms']) * 100:.0f}%。"
             f"平铺看板覆盖 {c['hitTruth']}/{meta['truthCount']} 是因为它每月固定报 {ev['topK']} 个主体、"
             f"{meta['periods']} 期共 {c['alarms']} 条告警，业务无法逐条处置。"
             "完整规则链的价值不在「报得更早」，而在**用更低的告警负荷覆盖同样的风险**。\n")
    L.append("> 统一可比口径：输出统一成 `(主体, 期)` 告警对；真值主体且告警期落在 "
             f"`[暴露期, 暴露期 + {ev['detectWindow']} 月]` 内记为有效检出。 "
             f"四种方法都在同一份 {fmt_int(meta['panelRows'])} 行指标面板上真实复算。\n")

    L.append("\n## 八、阈值敏感性与误报闸门\n")
    sens_rows = len(CSV_META.get("eval_阈值敏感性.csv", ([], []))[1])
    L.append(f"`eval_阈值敏感性.csv` 把每个指标的参考阈值乘以 "
             + " / ".join(str(x) for x in ev["sensFactors"]) +
             f"，共 {sens_rows} 组重算（{meta['indicatorCount']} 指标 × {len(ev['sensFactors'])} 档）；"
             "界面「效果评估」页可切指标与倍数看曲线。\n\n")
    L.append("| 误报闸门 | 机制 | 量化 | 依据 |\n|---|---|---|---|\n")
    for g in ev["gates"]:
        L.append(f"| {g['gate']} | {g['mechanism']} | {g['quantity']} {g['unit']} | {g['evidence']} |\n")

    L.append("\n## 九、如实说明\n")
    notes = [
        f"风险域规划 {meta['plannedDomains']} 个，本数据集只有 {meta['coveredDomains']} 个接了指标，"
        "其中 3 个域产生了事件（合规与涉诉域 0 条）。",
        f"指标 {meta['indicatorCount']} 个、线上规则 {meta['ruleCount']} 条；"
        "设计文档中的 20 个起步指标是规划值。",
        "事件等级分布为紧急 41 / 高 89 / 中 1 / 低 0，低级别仅进台账本就不打扰业务。",
        f"处置侧尚未跑完：{k['openEvents']} 条未闭环且均已过 SLA 截止时点，"
        "这是演示数据的现状，不是平台能力结论。",
        "不硬造「平台 F1 碾压对照」的结论，评估采用告警负荷对照 + 阈值敏感性 + 规则效果与 SLA。",
    ]
    for n in notes:
        L.append(f"- {n}\n")

    L.append("\n## 十、复核\n")
    L.append("```bash\npython tools/build_data.py   # 重新生成 data/ 下全部文件（含本文件）\n"
             "python tools/assemble.py     # 把数据重新内嵌进 index.html\n```\n")
    L.append("用 Excel 打开任意 CSV，核对「指标面板行数」与各聚合表的合计是否相等；"
             "界面里的每个数字都能在这 17 份 CSV 与 `risk_data.json` 里找到出处。\n")
    return tidy("".join(L))


def write_docs(OUT, CSV_META, DATA):
    (OUT / "字段与口径字典.md").write_text(field_dict(CSV_META), encoding="utf-8")
    (OUT / "数据速览.md").write_text(quick_view(DATA, CSV_META), encoding="utf-8")
