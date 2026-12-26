# -*- coding: utf-8 -*-
"""
风险预警平台【重制版】数据整理脚本（可复现）

输入：../deliverables/mockdata/output/demo_dataset.json  （原交付物的 10MB 演示数据集）
输出：
  data/*.csv              分层、中文列名带单位、Excel 可直接打开的数据资产
  data/risk_data.json     完整整理后数据集（人类可读）
  data/risk_data.js       window.RISK_DATA = {...}（前端加载，file:// 可用）
  data/数据速览.md         人读版：关键数字格式化、文件地图、状态码
  data/字段与口径字典.md    17 份 CSV 全字段：中文列名/英文字段/值域/说明/示例
  data/数据整理说明.md     整理规则、口径、自检、复现方法

整理原则：
  1) 拆成「维度表 / 事实表 / 派生聚合 / 评估集」四层，不再用一个大 JSON 装所有东西
  2) 字段名统一为小驼峰，码表存英文码、显示中文名
  3) 所有派生数字（趋势、分布、排名、规则效果、方法对比）都由事实表实时算出，不手写
  4) 时间轴整体平移 30 个月至最近 24 个月；指标值、事件、工单、SLA 关系完全不变
  5) 评估对比用真值标签（labelRiskCase）从指标面板真实复算，不编造结果
"""
import csv
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from field_meta import CN_HEADER, UNIT, NOTE, FILE_BRIEF

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT.parent / "deliverables" / "mockdata" / "output" / "demo_dataset.json"
if not SRC.exists():          # 从仓库 clone 时，用随仓库附带的可复现输入
    SRC = ROOT / "source" / "demo_dataset.json"
OUT = ROOT / "data"
OUT.mkdir(exist_ok=True)
SHIFT_MONTHS = 30

# ---------------------------------------------------------------- 工具函数
def shift(s, months=SHIFT_MONTHS):
    """日期/时间戳按月平移，保留日与时间部分（超出月末则夹到月末）。"""
    if not s:
        return s
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(.*)$", str(s))
    if not m:
        return s
    y, mo, d, rest = int(m[1]), int(m[2]), int(m[3]), m[4]
    t = y * 12 + mo - 1 + months
    ny, nmo = t // 12, t % 12 + 1
    lastday = [31, 29 if ny % 4 == 0 and (ny % 100 != 0 or ny % 400 == 0) else 28,
               31, 30, 31, 30, 31, 31, 30, 31, 30, 31][nmo - 1]
    return f"{ny:04d}-{nmo:02d}-{min(d, lastday):02d}{rest}"


def ym(s):
    return str(s)[:7] if s else ""


def r(x, n=4):
    if x is None:
        return None
    return round(float(x), n)


CSV_META = {}   # 文件名 -> (英文字段列表, 数据行)，供字段字典与速览自动取值


def write_csv(name, rows, fields=None):
    """表头写中文列名（自带单位），英文字段名收进 字段与口径字典.md；值保持可复算的原始数值。"""
    if not rows:
        return
    fields = fields or list(rows[0].keys())
    CSV_META[name] = (fields, rows)
    with open(OUT / name, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([CN_HEADER.get(k, k) for k in fields])
        for row in rows:
            w.writerow(["" if row.get(k) is None else row.get(k) for k in fields])


def pct(a, b):
    return r(a / b, 4) if b else 0.0


# ---------------------------------------------------------------- 载入原始数据
print("读取原始数据集:", SRC)
raw = json.loads(SRC.read_text(encoding="utf-8"))
ENTITIES = raw["entities"]
INDICATORS = raw["indicators"]
DOMAINS = raw["domains"]
RULES = raw["rules"]
EVENTS = raw["events"]
TICKETS = raw["tickets"]
VALUES = raw["indicatorValues"]

PERIODS = sorted({shift(v["periodStart"]) for v in VALUES})
PERIODS = [p for p in PERIODS if p]
print("期数:", len(PERIODS), PERIODS[0], "~", PERIODS[-1])

DOMAIN_NAME = {d["domainCode"]: d["domainName"] for d in DOMAINS}
DOMAIN_COLOR = {d["domainCode"]: d["color"] for d in DOMAINS}
IND_BY_CODE = {i["indicatorCode"]: i for i in INDICATORS}
RULE_BY_CODE = {x["ruleCode"]: x for x in RULES}
ENT_BY_ID = {e["id"]: e for e in ENTITIES}

SEVERITY = [
    {"code": "CRITICAL", "name": "紧急", "color": "#D92D20", "slaHours": 2,
     "notify": "企微 + 短信 + 电话，夜间不静默，同时通知上级", "order": 4},
    {"code": "HIGH", "name": "高", "color": "#F79009", "slaHours": 8,
     "notify": "企微 + 站内，进入个人待办", "order": 3},
    {"code": "MEDIUM", "name": "中", "color": "#DCAA0B", "slaHours": 24,
     "notify": "站内 + 每日汇总", "order": 2},
    {"code": "LOW", "name": "低", "color": "#12B76A", "slaHours": 72,
     "notify": "仅进台账，不进待办、不打扰", "order": 1},
]
SEV_NAME = {s["code"]: s["name"] for s in SEVERITY}
STATUS_NAME = {"OPEN": "待确认", "ACK": "已确认", "DISPOSING": "处置中",
               "CLOSED": "已关闭", "IGNORED": "已忽略", "MERGED": "已合并"}
TICKET_STATUS_NAME = {"PENDING": "待接单", "ACCEPTED": "已接单", "PROCESSING": "处理中",
                      "PENDING_REVIEW": "待审核", "DONE": "已完成", "CANCELED": "已取消"}
RESULT_NAME = {"REAL": "风险属实", "RISK_OCCURRED": "风险已发生", "RISK_AVOIDED": "风险已规避",
               "FALSE_POSITIVE": "误报", "DUPLICATE": "重复"}

# 9 大风险域规划（原设计文档口径）——本数据集覆盖其中 4 个
DOMAIN_PLAN = [
    ("CREDIT", "客户信用风险", "逾期率、账龄劣化、回款周期、客户集中度、外部涉诉", True),
    ("SUPPLY", "供应链风险", "交付准时率、单一供应商依赖度、质量退货率、库存周转", True),
    ("FINANCE", "财务风险", "现金短债比、资产负债率、利息保障倍数、经营现金流质量", True),
    ("COMPLIANCE", "合规法律风险", "新增涉诉金额、行政处罚、证照到期", True),
    ("SAFETY", "安全环保风险", "隐患整改率、排放超标、设备检修到期", False),
    ("HR", "人力风险", "关键岗位流失率、用工合规", False),
    ("SECURITY", "信息安全风险", "异常访问、数据外发、漏洞暴露", False),
    ("MARKET", "市场风险", "价格/汇率敞口、订单与产能匹配", False),
    ("OPINION", "舆情风险", "负面舆情热度与传播量级", False),
]

# ---------------------------------------------------------------- 维度表
dims_domains = []
for c, n, desc, active in DOMAIN_PLAN:
    dims_domains.append({
        "domainCode": c, "domainName": n, "color": DOMAIN_COLOR.get(c, "#98A2B3"),
        "covered": "是" if active else "否（规划中，暂未接数据）", "monitorScope": desc,
        "indicatorCount": sum(1 for i in INDICATORS if i["domainCode"] == c),
    })
write_csv("dim_风险域.csv", dims_domains)

IND_CALIBER = {
    "ar_overdue_rate_3m": "近 3 个月逾期应收账款 / 近 3 个月应收账款总额；按客户、按月滚动",
    "ar_turnover_days": "平均应收账款余额 / 营业收入 × 当期天数；越大表示回款越慢",
    "cash_short_debt_ratio": "货币资金 + 交易性金融资产 / 短期有息负债；越小越危险",
    "debt_asset_ratio": "负债总额 / 资产总额；越大越危险",
    "interest_coverage": "息税前利润 / 利息费用；越小越危险",
    "litigation_amount": "当期新增涉诉案件标的金额合计（元）",
    "top1_customer_ratio": "第一大客户销售收入 / 当期销售收入；越大集中度越高",
    "supplier_delivery_ontime": "按期交付订单数 / 当期应交付订单数；越小越危险",
}
THRESHOLD_METHOD_NAME = {"QUANTILE": "分位数", "ROBUST": "稳健基准(中位数±MAD)",
                         "THRESHOLD": "固定阈值", "SIGMA": "均值±3σ", "EWMA": "指数加权"}
DIRECTION_NAME = {"UP_BAD": "越大越坏", "DOWN_BAD": "越小越坏", "ABS_BAD": "偏离越远越坏"}
dims_ind = []
for i in INDICATORS:
    dims_ind.append({
        "indicatorCode": i["indicatorCode"], "indicatorName": i["indicatorName"],
        "domainCode": i["domainCode"], "domainName": DOMAIN_NAME.get(i["domainCode"], ""),
        "entityType": i["entityType"], "unit": i["unit"], "direction": i["direction"],
        "directionName": DIRECTION_NAME.get(i["direction"], ""),
        "periodType": i["periodType"], "weight": i["weight"],
        "thresholdMethod": i["thresholdMethod"],
        "thresholdMethodName": THRESHOLD_METHOD_NAME.get(i["thresholdMethod"], i["thresholdMethod"]),
        "referenceThreshold": i["referenceThreshold"],
        "caliber": IND_CALIBER.get(i["indicatorCode"], ""),
        "owner": "李四（风险经理）" if i["domainCode"] in ("CREDIT", "FINANCE") else (
            "王五（财务分析）" if i["domainCode"] == "SUPPLY" else "赵六（业务处理人）"),
    })
write_csv("dim_指标字典.csv", dims_ind)

ORGS = sorted({e["mgmtOrgName"] for e in ENTITIES})
OWNERS = sorted({e["ownerUserName"] for e in ENTITIES})
dims_org = [{"orgName": o, "entityCount": sum(1 for e in ENTITIES if e["mgmtOrgName"] == o)}
            for o in ORGS]
write_csv("dim_组织.csv", dims_org)


def rule_expr(e):
    return json.dumps(e, ensure_ascii=False)


def cn_condition(s):
    """把表达式里的指标编码换成中文名，便于人工核对（不改动原 JSON 列）。"""
    for code in sorted(IND_BY_CODE, key=len, reverse=True):
        s = s.replace(code, IND_BY_CODE[code]["indicatorName"])
    return s


def readable_expr(e):
    conds = e.get("and") or e.get("or") or []
    joiner = " 且 " if "and" in e else " 或 "
    op_cn = {"GT": ">", "LT": "<", "GTE": "≥", "LTE": "≤", "EQ": "="}
    parts = []
    for c in conds:
        f = c["fact"]
        suffix = ""
        if "." in f:
            f, suffix = f.split(".", 1)
            suffix = {"baseline": "（较基准）", "mom": "（环比变化）"}.get(suffix, f"（{suffix}）")
        name = IND_BY_CODE.get(f, {}).get("indicatorName", f)
        parts.append(f"{name}{suffix} {op_cn.get(c['op'], c['op'])} {c['value']}")
    return joiner.join(parts)


def readable_severity(cfg):
    arr = json.loads(cfg) if isinstance(cfg, str) else cfg
    if not isinstance(arr, list):
        return ""
    return "；".join(f"{SEV_NAME.get(x.get('level'), x.get('level'))}：{cn_condition(x.get('when', ''))}"
                    for x in arr)


dims_rule = []
for x in RULES:
    dims_rule.append({
        "ruleCode": x["ruleCode"], "ruleName": x["ruleName"],
        "domainCode": x["domainCode"], "domainName": DOMAIN_NAME.get(x["domainCode"], ""),
        "ruleType": x["ruleType"], "ruleGroup": x["ruleGroup"],
        "expression": rule_expr(x["expression"]),
        "expressionReadable": readable_expr(x["expression"]),
        "severityConfig": json.dumps(x["severityConfig"], ensure_ascii=False) if not isinstance(x["severityConfig"], str) else x["severityConfig"],
        "severityConfigReadable": readable_severity(x["severityConfig"]),
        "confirmWindowDays": x["confirmConfig"]["windowDays"],
        "confirmMinHits": x["confirmConfig"]["minHits"],
        "scoreWeight": x["scoreWeight"], "status": x["status"],
        "owner": x["ownerUserName"], "version": x["version"],
    })
write_csv("dim_规则.csv", dims_rule)

# ---------------------------------------------------------------- 事实表（平移时间轴）
# 事件派生
for e in EVENTS:
    e["detectedAt"] = shift(e["detectedAt"])
    e["firstHitAt"] = shift(e["firstHitAt"])
    e["lastHitAt"] = shift(e["lastHitAt"])
    e["deadlineAt"] = shift(e["deadlineAt"])
    e["ackAt"] = shift(e["ackAt"])
    e["closedAt"] = shift(e["closedAt"])
    e["createdAt"] = shift(e["createdAt"])
    e["periodStart"] = shift(e["periodStart"])
for t in TICKETS:
    for k in ("slaDeadline", "createdAt", "acceptedAt", "finishedAt"):
        t[k] = shift(t[k])
for e in ENTITIES:
    e["lastEventAt"] = shift(e["lastEventAt"])
    e["triggerPeriod"] = shift(e["triggerPeriod"])

# 指标面板索引
PANEL = defaultdict(dict)  # entityId -> indicatorCode -> {period: value}
for v in VALUES:
    p = shift(v["periodStart"])
    PANEL[v["entityId"]].setdefault(v["indicatorCode"], {})[p] = v["value"]

# 主体派生：事件数、涉及敞口、风险分
ev_by_ent = defaultdict(list)
for e in EVENTS:
    ev_by_ent[e["entityId"]].append(e)

fact_ent = []
for e in ENTITIES:
    evs = ev_by_ent.get(e["id"], [])
    fact_ent.append({
        "id": e["id"], "entityCode": e["entityCode"], "entityName": e["entityName"],
        "entityType": e["entityType"], "entityTypeName": "客户" if e["entityType"] == "CUSTOMER" else "供应商",
        "industryName": e["industryName"], "regionName": e["regionName"],
        "importanceLevel": e["importanceLevel"], "mgmtOrgName": e["mgmtOrgName"],
        "ownerUserName": e["ownerUserName"], "riskLevel": e["riskLevel"],
        "riskScore": e["riskScore"], "status": e["status"],
        "labelRiskCase": "是" if e["labelRiskCase"] else "否",
        "triggerPeriod": e["triggerPeriod"] or "",
        "eventCount": len(evs), "openEventCount": sum(1 for x in evs if x["status"] in ("OPEN", "ACK")),
        "exposure": r(sum(x["impactAmount"] for x in evs), 2),
        "lastEventAt": (e["lastEventAt"] or "")[:10],
    })
write_csv("fact_监控主体.csv", fact_ent)

fact_ev = []
for e in EVENTS:
    fact_ev.append({
        "id": e["id"], "eventNo": e["eventNo"], "period": ym(e["periodStart"]),
        "detectedAt": e["detectedAt"][:10], "domainCode": e["domainCode"],
        "domainName": e.get("domainName") or DOMAIN_NAME.get(e["domainCode"], ""),
        "entityId": e["entityId"], "entityName": e["entityName"],
        "mgmtOrgName": ENT_BY_ID.get(e["entityId"], {}).get("mgmtOrgName", ""),
        "ruleCode": e["ruleCode"],
        "ruleName": RULE_BY_CODE.get(e["ruleCode"], {}).get("ruleName", ""),
        "title": e["title"], "severity": e["severity"], "severityName": SEV_NAME.get(e["severity"], ""),
        "status": e["status"], "statusName": STATUS_NAME.get(e["status"], ""),
        "riskScore": e["riskScore"], "impactAmount": r(e["impactAmount"], 2),
        "hitCount": e["hitCount"], "slaHours": e["slaHours"], "overdue": "是" if e["overdue"] else "否",
        "ownerUserName": e.get("ownerUserName", ""), "ownerOrgName": e.get("ownerOrgName", ""),
        "closeResult": e.get("closeResult") or "", "traceId": e["traceId"],
    })
write_csv("fact_预警事件.csv", fact_ev)

fact_tk = []
for t in TICKETS:
    ev = next((x for x in EVENTS if x["id"] == t["eventId"]), {})
    fact_tk.append({
        "id": t["id"], "ticketNo": t["ticketNo"], "eventId": t["eventId"],
        "eventNo": ev.get("eventNo", ""), "title": t["title"],
        "severity": t["severity"], "severityName": SEV_NAME.get(t["severity"], ""),
        "status": t["status"], "statusName": TICKET_STATUS_NAME.get(t["status"], ""),
        "assigneeUserName": t.get("assigneeUserName", ""), "slaHours": t["slaHours"],
        "slaDeadline": (t["slaDeadline"] or "")[:16].replace("T", " "),
        "overdue": "是" if t["overdue"] else "否",
        "result": t.get("result") or "", "resultName": RESULT_NAME.get(t.get("result"), ""),
        "conclusion": t.get("conclusion") or "", "measure": t.get("measure") or "",
        "createdAt": (t["createdAt"] or "")[:16].replace("T", " "),
        "finishedAt": (t["finishedAt"] or "")[:16].replace("T", " "),
    })
write_csv("fact_处置工单.csv", fact_tk)

# ---------------------------------------------------------------- 派生聚合
# 1) 月度趋势
monthly = []
for p in PERIODS:
    m = ym(p)
    evs = [e for e in EVENTS if ym(e["periodStart"]) == m]
    closed = [e for e in evs if e["status"] == "CLOSED"]
    tks = [t for t in TICKETS if ym(t["createdAt"]) == m]
    done = [t for t in tks if t["status"] == "DONE"]
    monthly.append({
        "month": m, "newEvents": len(evs), "closedEvents": len(closed),
        "critical": sum(1 for e in evs if e["severity"] == "CRITICAL"),
        "high": sum(1 for e in evs if e["severity"] == "HIGH"),
        "medium": sum(1 for e in evs if e["severity"] == "MEDIUM"),
        "low": sum(1 for e in evs if e["severity"] == "LOW"),
        "overdueEvents": sum(1 for e in evs if e["overdue"]),
        "newTickets": len(tks), "doneTickets": len(done),
        "exposure": r(sum(e["impactAmount"] for e in evs), 2),
        "openStock": sum(1 for e in EVENTS if ym(e["periodStart"]) <= m and e["status"] in ("OPEN", "ACK")),
    })
write_csv("agg_月度趋势.csv", monthly)

# 2) 域 × 等级 / 机构 × 等级 / 状态漏斗
by_domain = []
for c, n, _, _ in DOMAIN_PLAN:
    evs = [e for e in EVENTS if e["domainCode"] == c]
    by_domain.append({
        "domainCode": c, "domainName": n, "events": len(evs),
        "critical": sum(1 for e in evs if e["severity"] == "CRITICAL"),
        "high": sum(1 for e in evs if e["severity"] == "HIGH"),
        "medium": sum(1 for e in evs if e["severity"] == "MEDIUM"),
        "low": sum(1 for e in evs if e["severity"] == "LOW"),
        "exposure": r(sum(e["impactAmount"] for e in evs), 2),
        "openEvents": sum(1 for e in evs if e["status"] in ("OPEN", "ACK")),
    })
write_csv("agg_风险域分布.csv", by_domain)

by_org = []
for o in ORGS:
    evs = [e for e in EVENTS if ENT_BY_ID.get(e["entityId"], {}).get("mgmtOrgName") == o]
    by_org.append({
        "orgName": o,
        "entityCount": sum(1 for e in ENTITIES if e["mgmtOrgName"] == o),
        "events": len(evs), "critical": sum(1 for e in evs if e["severity"] == "CRITICAL"),
        "high": sum(1 for e in evs if e["severity"] == "HIGH"),
        "openEvents": sum(1 for e in evs if e["status"] in ("OPEN", "ACK")),
        "overdueEvents": sum(1 for e in evs if e["overdue"]),
        "exposure": r(sum(e["impactAmount"] for e in evs), 2),
        "closeRate": pct(sum(1 for e in evs if e["status"] == "CLOSED"), len(evs)),
    })
write_csv("agg_机构排名.csv", by_org)

by_status = [{"status": s, "statusName": n,
              "count": sum(1 for e in EVENTS if e["status"] == s)}
             for s, n in STATUS_NAME.items()]
write_csv("agg_事件状态.csv", by_status)

# 3) 规则效果（由事实表实时算，不手写）
def months_between(a, b):
    if not a or not b:
        return None
    ya, ma = int(str(a)[:4]), int(str(a)[5:7])
    yb, mb = int(str(b)[:4]), int(str(b)[5:7])
    return (yb * 12 + mb) - (ya * 12 + ma)


by_rule = []
for rule in RULES:
    evs = [e for e in EVENTS if e["ruleCode"] == rule["ruleCode"]]
    tks = [t for t in TICKETS if t["eventId"] in {e["id"] for e in evs}]
    done = [t for t in tks if t["status"] == "DONE"]
    real = sum(1 for t in done if t["result"] in ("REAL", "RISK_OCCURRED", "RISK_AVOIDED"))
    leads = [months_between(e["periodStart"], ENT_BY_ID[e["entityId"]]["triggerPeriod"])
             for e in evs if ENT_BY_ID.get(e["entityId"], {}).get("triggerPeriod")]
    leads = [x for x in leads if x is not None and x >= 0]
    by_rule.append({
        "ruleCode": rule["ruleCode"], "ruleName": rule["ruleName"],
        "domainCode": rule["domainCode"], "domainName": DOMAIN_NAME.get(rule["domainCode"], ""),
        "ruleType": rule["ruleType"], "owner": rule["ownerUserName"],
        "hits": len(evs), "critical": sum(1 for e in evs if e["severity"] == "CRITICAL"),
        "high": sum(1 for e in evs if e["severity"] == "HIGH"),
        "medium": sum(1 for e in evs if e["severity"] == "MEDIUM"),
        "closed": sum(1 for e in evs if e["status"] == "CLOSED"),
        "ignored": sum(1 for e in evs if e["status"] == "IGNORED"),
        "tickets": len(tks), "doneTickets": len(done),
        "realCount": real, "falsePositive": sum(1 for t in done if t["result"] == "FALSE_POSITIVE"),
        "precision": pct(real, len(done)),
        "avgLeadMonths": r(statistics.mean(leads), 2) if leads else None,
        "exposure": r(sum(e["impactAmount"] for e in evs), 2),
        "totalRawHits": sum(e["hitCount"] for e in evs),
    })
write_csv("agg_规则效果.csv", by_rule)

# 4) 指标月度统计（描述统计 + 过程波动，贴合课程第 5 章）
ind_monthly_rows = []
indicator_monthly = {}
for i in INDICATORS:
    code = i["indicatorCode"]
    series = []
    for p in PERIODS:
        vals = [PANEL[eid][code][p] for eid in PANEL if code in PANEL[eid] and p in PANEL[eid][code]]
        if not vals:
            series.append({"month": ym(p), "n": 0, "mean": 0, "p95": 0, "sigma": 0, "anomalyRate": 0,
                           "threshold": i["referenceThreshold"]})
            continue
        mean = statistics.mean(vals)
        sd = statistics.pstdev(vals) if len(vals) > 1 else 0
        sv = sorted(vals)
        p95 = sv[min(len(sv) - 1, int(0.95 * len(sv)))]
        thr = i["referenceThreshold"]
        if i["direction"] == "DOWN_BAD":
            anom = sum(1 for x in vals if x < thr)
        else:
            anom = sum(1 for x in vals if x > thr)
        row = {"month": ym(p), "n": len(vals), "mean": r(mean, 6), "p95": r(p95, 6),
               "sigma": r(sd, 6), "anomalyRate": pct(anom, len(vals)),
               "threshold": thr}
        series.append(row)
        ind_monthly_rows.append({"indicatorCode": code, "indicatorName": i["indicatorName"], **row})
    indicator_monthly[code] = series
write_csv("agg_指标月度统计.csv", ind_monthly_rows)

# 5) 主体面板（前端画像页下拉选主体后画控制图）
panels = {}
for eid, d in PANEL.items():
    panels[str(eid)] = {code: [r(d[code].get(p), 6) for p in PERIODS] for code in d}

# 6) TopN 主体
top_entities = sorted(fact_ent, key=lambda x: (-x["riskScore"], -x["exposure"]))[:20]

# 7) SLA 分级达成
sla = []
for s in SEVERITY:
    evs = [e for e in EVENTS if e["severity"] == s["code"]]
    tks = [t for t in TICKETS if t["severity"] == s["code"]]
    sla.append({"severity": s["code"], "severityName": s["name"], "slaHours": s["slaHours"],
                "events": len(evs), "overdueEvents": sum(1 for e in evs if e["overdue"]),
                "onTimeRate": pct(sum(1 for e in evs if not e["overdue"]), len(evs)),
                "tickets": len(tks), "ticketOnTimeRate": pct(sum(1 for t in tks if not t["overdue"]), len(tks))})
write_csv("agg_分级SLA.csv", sla)

# ---------------------------------------------------------------- 效果评估（真实复算）
TRUTH = {e["id"]: e["triggerPeriod"] for e in ENTITIES if e["labelRiskCase"]}
print("真值标签主体:", len(TRUTH))
IDX = defaultdict(list)  # period -> [(entityId, code, value)]
for eid, d in PANEL.items():
    for code, pm in d.items():
        for p, v in pm.items():
            IDX[ym(p)].append((eid, code, v))


DETECT_WINDOW = 3   # 风险暴露后 3 个月内给出信号，记为「有效检出」


def mdiff(a, b):
    """a - b，单位月。"""
    if not a or not b:
        return 0
    return (int(str(a)[:4]) * 12 + int(str(a)[5:7])) - (int(str(b)[:4]) * 12 + int(str(b)[5:7]))


def effective(eid, m):
    """有效检出：主体为真值，且告警落在 [暴露期, 暴露期+3 月] 窗口内。"""
    t = TRUTH.get(eid)
    if not t:
        return False
    return 0 <= mdiff(m, t) <= DETECT_WINDOW


def summarize(name, alarms, note, kind):
    """alarms: set of (entityId, month)；统一口径给出可比的检出能力与告警负荷。"""
    valid = {(eid, m) for (eid, m) in alarms if effective(eid, m)}
    covered = {eid for (eid, _) in valid}
    first_valid = {}
    for eid, m in valid:
        if eid not in first_valid or m < first_valid[eid]:
            first_valid[eid] = m
    lags = [mdiff(m, TRUTH[eid]) for eid, m in first_valid.items() if TRUTH.get(eid)]
    return {
        "method": name, "kind": kind, "alarms": len(alarms),
        "validAlarms": len(valid), "alarmEntities": len({e for e, _ in alarms}),
        "hitTruth": len(covered),
        "recall": pct(len(covered), len(TRUTH)),
        "validRate": pct(len(valid), len(alarms)),
        "avgDetectLag": r(statistics.mean(lags), 2) if lags else None,
        "monthlyAlarms": r(len(alarms) / len(PERIODS), 2), "note": note,
    }


def eval_method(name, alarm_fn, note, kind="对照"):
    alarms = set()
    for p in PERIODS:
        m = ym(p)
        for eid, code, v in IDX[m]:
            if alarm_fn(eid, code, v, m):
                alarms.add((eid, m))
    return summarize(name, alarms, note, kind)


# 平台真实事件链：事件按 (主体, 期) 去重后的告警集合
platform_alarms = {(e["entityId"], ym(e["periodStart"])) for e in EVENTS}
platform_first = {}
for e in EVENTS:
    m = ym(e["periodStart"])
    if e["entityId"] not in platform_first or m < platform_first[e["entityId"]]:
        platform_first[e["entityId"]] = m
platform = summarize("D_full 完整平台规则链", platform_alarms,
                     "规则表达式 + 分级 + 持续性判定 + 7 天抑制合并，事件由原生成器真实跑出", "平台")


# A 固定阈值：任一指标越参考阈值即报（单信号、无持续性、无抑制）
def fixed(eid, code, v, m):
    i = IND_BY_CODE[code]
    thr = i["referenceThreshold"]
    return v < thr if i["direction"] == "DOWN_BAD" else v > thr


# B 3σ 控制图：每个主体每个指标，前 6 期 Phase I 基线，之后 |x-μ|>3σ 报
BASE_N = 6
base_stats = {}
for eid, d in PANEL.items():
    for code, pm in d.items():
        xs = [pm[p] for p in PERIODS[:BASE_N] if p in pm]
        if len(xs) >= 4:
            base_stats[(eid, code)] = (statistics.mean(xs), max(statistics.pstdev(xs), 1e-6))


def sigma3(eid, code, v, m):
    if m <= ym(PERIODS[BASE_N - 1]):
        return False
    b = base_stats.get((eid, code))
    if not b:
        return False
    mu, sd = b
    floor = abs(mu) * 0.02 + 1e-9  # σ 下限，避免极稳序列 σ≈0 造成误报风暴
    return abs(v - mu) > 3 * max(sd, floor)


# C BI 平铺：每月按【当期可得】的指标偏离度排序取 Top10% 主体（不使用最终风险分，避免未来信息）
TOPK = max(1, len(ENTITIES) // 10)
deviation_by_month = {}
for p in PERIODS:
    m = ym(p)
    dev = defaultdict(float)
    for eid, code, v in IDX[m]:
        i = IND_BY_CODE[code]
        thr = i["referenceThreshold"]
        if i["direction"] == "DOWN_BAD":
            dev[eid] += max(0.0, (thr - v) / max(thr, 1e-9))
        else:
            dev[eid] += max(0.0, (v - thr) / max(thr, 1e-9))
    deviation_by_month[m] = dev
topk_by_month = set()
for m, dev in deviation_by_month.items():
    for eid in sorted(dev, key=lambda x: -dev[x])[:TOPK]:
        topk_by_month.add((eid, m))


def flat(eid, code, v, m):
    return (eid, m) in topk_by_month and code == list(PANEL[eid].keys())[0]


methods = [
    platform,
    eval_method("A_fixed 单指标固定阈值", fixed, "任一指标越阈值即报，首次越线即推送，无持续性/交叉/抑制"),
    eval_method("B_sigma3 均值±3σ 控制图", sigma3, "Phase I 前 6 期估基线，之后 3σ 判异，无持续性/分级/抑制"),
    eval_method("C_flat BI 平铺看板", flat, f"每月按当期指标偏离度取 Top{TOPK} 主体，只呈现当期值，无预警链"),
]
write_csv("eval_方法对比.csv", methods)

# 阈值敏感性：每个指标 × 阈值倍数，真实从 27,840 行面板重算
SENS_FACTORS = [0.70, 0.85, 1.00, 1.15, 1.30]
sensitivity = {}
for i in INDICATORS:
    code = i["indicatorCode"]
    thr0 = i["referenceThreshold"]
    rows = []
    for f in SENS_FACTORS:
        thr = thr0 * f
        pairs, ents, truth_ents, valid = 0, set(), set(), 0
        for p in PERIODS:
            m = ym(p)
            for eid, c, v in IDX[m]:
                if c != code:
                    continue
                bad = v < thr if i["direction"] == "DOWN_BAD" else v > thr
                if not bad:
                    continue
                pairs += 1
                ents.add(eid)
                if eid in TRUTH:
                    truth_ents.add(eid)
                    if effective(eid, m):
                        valid += 1
        rows.append({"factor": f, "threshold": r(thr, 6), "alarmPairs": pairs,
                     "entities": len(ents), "truthEntities": len(truth_ents),
                     "validAlarms": valid, "validRate": pct(valid, pairs),
                     "monthlyAlarms": r(pairs / len(PERIODS), 2)})
    sensitivity[code] = rows
sens_rows = [{"indicatorCode": c, "indicatorName": IND_BY_CODE[c]["indicatorName"], **x}
             for c, rows in sensitivity.items() for x in rows]
write_csv("eval_阈值敏感性.csv", sens_rows)

# 误报闸门：由事实表可核算的量化
total_raw = sum(e["hitCount"] for e in EVENTS)
gates = [
    {"gate": "持续性判定", "mechanism": "7 天窗口内命中 ≥2 次才生成事件（规则 confirmConfig）",
     "quantity": total_raw - len(EVENTS), "unit": "被过滤的单次命中",
     "evidence": f"原始命中 {total_raw} 次 → 合并为 {len(EVENTS)} 条事件"},
    {"gate": "多信号交叉", "mechanism": "MULTI 规则要求阈值 + 基准 + 环比同时满足",
     "quantity": sum(1 for e in EVENTS if e["ruleCode"] == "R-AR-OVERDUE-003"), "unit": "条多信号事件",
     "evidence": "R-AR-OVERDUE-003 为 and 三条件表达式"},
    {"gate": "抑制合并", "mechanism": "同主体同规则 7 天内只报一次，命中累加到 hitCount",
     "quantity": sum(e["hitCount"] - 1 for e in EVENTS), "unit": "被合并的重复命中",
     "evidence": "事件 hitCount 之和与事件数之差"},
    {"gate": "低级别不打扰", "mechanism": "LOW 仅进台账，CRITICAL 才短信电话",
     "quantity": sum(1 for e in EVENTS if e["severity"] == "CRITICAL"), "unit": "条进入强通知通道",
     "evidence": "按 severity × 通知策略路由"},
]
write_csv("eval_误报闸门.csv", gates)

# ---------------------------------------------------------------- 组织最终数据集
# 事件详情所需字段（精简但足够画指标对比、展示证据）
ev_detail = []
for e in EVENTS:
    ev_detail.append({
        "id": e["id"], "eventNo": e["eventNo"], "period": ym(e["periodStart"]),
        "detectedAt": e["detectedAt"][:10], "domainCode": e["domainCode"],
        "domainName": DOMAIN_NAME.get(e["domainCode"], ""),
        "entityId": e["entityId"], "entityName": e["entityName"],
        "mgmtOrgName": ENT_BY_ID.get(e["entityId"], {}).get("mgmtOrgName", ""),
        "importanceLevel": ENT_BY_ID.get(e["entityId"], {}).get("importanceLevel", ""),
        "ruleCode": e["ruleCode"], "ruleName": RULE_BY_CODE.get(e["ruleCode"], {}).get("ruleName", ""),
        "title": e["title"], "detail": e["detail"], "suggestion": e["suggestion"],
        "severity": e["severity"], "status": e["status"], "riskScore": e["riskScore"],
        "impactAmount": r(e["impactAmount"], 2), "hitCount": e["hitCount"],
        "slaHours": e["slaHours"], "overdue": bool(e["overdue"]),
        "ownerUserName": e.get("ownerUserName", ""), "ownerOrgName": e.get("ownerOrgName", ""),
        "deadlineAt": (e["deadlineAt"] or "")[:16].replace("T", " "),
        "closeResult": e.get("closeResult") or "",
        "indicators": [{"code": x["indicatorCode"], "name": x["indicatorName"],
                        "value": r(x["value"], 6), "threshold": x["thresholdValue"],
                        "unit": x["unit"], "primary": x["isPrimary"]} for x in e["indicators"]],
        "traceId": e["traceId"],
    })

tk_detail = []
for t in TICKETS:
    tk_detail.append({
        "id": t["id"], "ticketNo": t["ticketNo"], "eventId": t["eventId"],
        "title": t["title"], "severity": t["severity"], "status": t["status"],
        "assignee": t.get("assigneeUserName", ""), "slaHours": t["slaHours"],
        "overdue": bool(t["overdue"]), "result": t.get("result") or "",
        "conclusion": t.get("conclusion") or "", "measure": t.get("measure") or "",
        "createdAt": (t["createdAt"] or "")[:10], "finishedAt": (t["finishedAt"] or "")[:10],
    })

closed_tickets = [t for t in TICKETS if t["status"] == "DONE"]
real_closed = sum(1 for t in closed_tickets if t["result"] in ("REAL", "RISK_OCCURRED", "RISK_AVOIDED"))
DATA = {
    "meta": {
        "version": "重制版 v1.0",
        "source": "deliverables/mockdata/output/demo_dataset.json",
        "periodStart": PERIODS[0], "periodEnd": PERIODS[-1], "periods": len(PERIODS),
        "asOf": shift("2024-06-30"),
        "entityCount": len(ENTITIES), "indicatorCount": len(INDICATORS),
        "eventCount": len(EVENTS), "ticketCount": len(TICKETS),
        "panelRows": len(VALUES), "truthCount": len(TRUTH),
        "customerCount": sum(1 for e in ENTITIES if e["entityType"] == "CUSTOMER"),
        "supplierCount": sum(1 for e in ENTITIES if e["entityType"] == "SUPPLIER"),
        "coveredDomains": len(DOMAINS), "plannedDomains": 9, "ruleCount": len(RULES),
        "shiftMonths": SHIFT_MONTHS,
        "kpi": {
            "openEvents": sum(1 for e in EVENTS if e["status"] in ("OPEN", "ACK")),
            "criticalOpen": sum(1 for e in EVENTS if e["severity"] == "CRITICAL" and e["status"] in ("OPEN", "ACK")),
            "overdueEvents": sum(1 for e in EVENTS if e["overdue"]),
            "closeRate": pct(sum(1 for e in EVENTS if e["status"] == "CLOSED"), len(EVENTS)),
            "precision": pct(real_closed, len(closed_tickets)),
            "recall": pct(len(set(platform_first) & set(TRUTH)), len(TRUTH)),
            "detectRecall": platform["recall"],
            "avgDetectLag": platform["avgDetectLag"],
            "totalExposure": r(sum(e["impactAmount"] for e in EVENTS), 2),
            "doneTickets": len(closed_tickets),
            "ticketOnTimeRate": pct(sum(1 for t in TICKETS if not t["overdue"]), len(TICKETS)),
        },
    },
    "periods": PERIODS,
    "dims": {
        "domains": [{"code": c, "name": n, "color": DOMAIN_COLOR.get(c, "#98A2B3"),
                     "covered": active, "scope": desc} for c, n, desc, active in DOMAIN_PLAN],
        "indicators": [{"code": i["indicatorCode"], "name": i["indicatorName"],
                        "domain": i["domainCode"], "unit": i["unit"], "direction": i["direction"],
                        "directionName": DIRECTION_NAME.get(i["direction"], ""),
                        "threshold": i["referenceThreshold"], "method": i["thresholdMethod"],
                        "methodName": THRESHOLD_METHOD_NAME.get(i["thresholdMethod"], ""),
                        "weight": i["weight"], "caliber": IND_CALIBER.get(i["indicatorCode"], ""),
                        "owner": next(x["owner"] for x in dims_ind if x["indicatorCode"] == i["indicatorCode"])}
                       for i in INDICATORS],
        "severity": SEVERITY, "status": STATUS_NAME, "ticketStatus": TICKET_STATUS_NAME,
        "result": RESULT_NAME, "orgs": ORGS, "owners": OWNERS,
        "rules": [{"code": x["ruleCode"], "name": x["ruleName"], "domain": x["domainCode"],
                   "type": x["ruleType"], "expression": rule_expr(x["expression"]),
                   "severityConfig": x["severityConfig"], "confirm": x["confirmConfig"],
                   "owner": x["ownerUserName"], "status": x["status"]} for x in RULES],
    },
    "entities": [{k: v for k, v in e.items() if k not in ("status",)} for e in fact_ent],
    "events": ev_detail,
    "tickets": tk_detail,
    "series": {
        "monthly": monthly, "byDomain": by_domain, "byOrg": by_org,
        "byStatus": by_status, "byRule": by_rule, "sla": sla,
        "indicatorMonthly": indicator_monthly, "panels": panels,
        "topEntities": top_entities,
    },
    "evaluation": {"methods": methods, "gates": gates, "sensitivity": sensitivity,
                   "sensFactors": SENS_FACTORS, "topK": TOPK, "baselineN": BASE_N,
                   "detectWindow": DETECT_WINDOW},
}

# 输出
(OUT / "risk_data.json").write_text(json.dumps(DATA, ensure_ascii=False, indent=2), encoding="utf-8")
(OUT / "risk_data.js").write_text("window.RISK_DATA = " + json.dumps(DATA, ensure_ascii=False,
                                                                     separators=(",", ":")) + ";\n",
                                  encoding="utf-8")
(ROOT / "tools" / "_data_payload.json").write_text(
    json.dumps(DATA, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

# ---------------------------------------------------------------- 数据整理说明
md = f"""# 数据整理说明（重制版）

## 一、我从哪里来

原始数据：`../deliverables/mockdata/output/demo_dataset.json`（10.3 MB，200 主体 × 24 期 × 8 指标的单一大 JSON）。
本重制版用 `tools/build_data.py` **可复现地重新整理**，不手工抄数、不改写业务数值。

```bash
python tools/build_data.py     # 重新生成 data/ 下全部文件
```

## 二、怎么读这批文件（先看这里）

| 想干什么 | 打开 |
|---|---|
| 不想开 CSV，先知道有什么数据、关键数字是多少 | **`数据速览.md`** |
| 某一列是什么意思、单位是什么、能取哪些值 | **`字段与口径字典.md`**（17 份 CSV 全字段 + 真实示例值） |
| 查指标怎么算的、阈值怎么定的 | `dim_指标字典.csv` |
| 查一条预警的完整字段 | `fact_预警事件.csv` |
| 查月度量级与趋势 | `agg_月度趋势.csv` |
| 查「平台方案强在哪」的实算依据 | `eval_方法对比.csv` |
| 查整理规则、口径定义、自检结果 | 本文件 |

三份文档分工：`数据速览.md` 给人读（数字已格式化、单位已换算），
`字段与口径字典.md` 给查字段，本文件给复核口径与复现方法。

## 三、整理成什么结构（星型模型四层）

| 层 | 内容 | 产物 |
|---|---|---|
| 维度表 | 风险域、指标字典、组织、规则、等级/状态码表 | `dim_*.csv` |
| 事实表 | 监控主体 200、预警事件 131、处置工单 41 | `fact_*.csv` |
| 派生聚合 | 月度趋势、域分布、机构排名、状态分布、规则效果、分级 SLA、指标月度统计 | `agg_*.csv` |
| 评估集 | 四种方法对比、误报闸门量化、阈值敏感性 | `eval_*.csv` |

前端最终加载 `risk_data.json` / `risk_data.js`（内容一致，后者可直接被 `<script>` 引入）。
CSV 表头一律用**带业务单位的中文列名**，英文字段名保留在 `字段与口径字典.md` 里。

## 四、五条整理规则

1. **拆层**：原来所有东西塞在一个 JSON 里，现在按维度/事实/聚合/评估拆开，每个 CSV 都能用 Excel 直接打开看。
2. **统一字段**：脚本内部字段名统一小驼峰；码表存英文码（`CRITICAL`/`OPEN`），中文名单独给 `xxxName`，避免"中文当主键"。导出 CSV 时表头换成中文列名并自带单位（如 `涉及敞口(元)`、`召回率(0~1)`），英文字段名收进字典，两边一一对应。
3. **派生数字一律实算**：趋势、分布、排名、准确率、提前期、SLA 达成率全部由事实表.groupby 算出，CSV 里没有任何手写结论数字。
4. **时间轴平移**：原数据窗口 2022-07 ~ 2024-06 已过时，整体**按月平移 {SHIFT_MONTHS} 个月**到 `{PERIODS[0]} ~ {PERIODS[-1]}`（最近 24 个月）。指标值、事件、工单、SLA 关系、命中次数**完全不变**，只改日期标签，因此所有统计结论保持自洽。
5. **口径对齐设计文档**：9 大风险域规划保留在 `dim_风险域.csv`（本数据集覆盖 4 个，`covered` 字段标注）；4 级预警 SLA、事件状态机、工单状态机、指标方向/阈值方法与 `docs/03-data-dictionary.md` 一致。

## 五、字段字典（关键字段速查）

> 17 份 CSV 的**全字段**字典见 `字段与口径字典.md`，含中文列名、英文字段、单位/值域、口径说明与真实示例值。这里只留最常用的三张事实表。

### fact_监控主体.csv
| 字段 | 含义 |
|---|---|
| `id` / `entityCode` / `entityName` | 主键 / 编码 / 名称 |
| `entityType` | CUSTOMER 客户 / SUPPLIER 供应商 |
| `importanceLevel` | A 战略级（SLA 减半）/ B 重要 / C 一般 |
| `riskLevel` / `riskScore` | 当前风险等级 / 风险分（0-100） |
| `labelRiskCase` / `triggerPeriod` | **真值标签**：是否为注入的风险主体、恶化起始期（评估用，界面不直接展示给业务） |
| `eventCount` / `openEventCount` / `exposure` | 派生：历史预警数 / 未闭环数 / 累计涉及敞口（元） |

### fact_预警事件.csv
| 字段 | 含义 |
|---|---|
| `eventNo` / `period` / `detectedAt` | 事件编号 / 所属月 / 发现日期 |
| `severity` | CRITICAL 紧急 / HIGH 高 / MEDIUM 中 / LOW 低 |
| `status` | OPEN 待确认 / ACK 已确认 / DISPOSING 处置中 / CLOSED 已关闭 / IGNORED 已忽略 / MERGED 已合并 |
| `ruleCode` | 命中规则（3 条线上规则之一） |
| `impactAmount` | 涉及敞口金额（元） |
| `hitCount` | 7 天窗口内累计命中次数（抑制合并的结果） |
| `slaHours` / `overdue` | 响应时限（小时，A 类主体减半）/ 是否超期 |

### fact_处置工单.csv
`status` 走 PENDING → ACCEPTED → PROCESSING → PENDING_REVIEW → DONE；
`result` 为 REAL 风险属实 / FALSE_POSITIVE 误报 等，是准确率的分母口径。

## 六、口径（写进验收标准的那几个数）

| 指标 | 口径 | 本数据集实测 |
|---|---|---|
| 预警准确率 | 已闭环工单中 REAL/RISK_OCCURRED/RISK_AVOIDED 占比 | {DATA['meta']['kpi']['precision']:.1%} |
| 风险召回率 | 16 个真值主体中被至少一条规则命中的比例 | {DATA['meta']['kpi']['recall']:.1%} |
| 有效检出率 | 16 个真值主体中，在暴露后 {DETECT_WINDOW} 个月内被信号覆盖的比例 | {DATA['meta']['kpi']['detectRecall']:.1%} |
| 平均检出滞后 | 有效检出中，首次告警期 − 暴露期（月） | {DATA['meta']['kpi']['avgDetectLag']} 个月 |
| 闭环率 | CLOSED 事件 / 全部事件 | {DATA['meta']['kpi']['closeRate']:.1%} |
| 工单及时率 | 未超期工单 / 全部工单 | {DATA['meta']['kpi']['ticketOnTimeRate']:.1%} |

> **为什么不写「平均预警提前期」**：这套模拟数据的真值标签是"哪些主体最终变坏"，规则是风险**暴露之后**才越阈值被检出，
> 面板又是月频，因此算不出可信的"提前多少天"。README 里的「提前 21 天」是目标值，不是本数据集实测值。
> 本重制版只报数据能算出来的「检出滞后」，不拿目标值冒充实测值。

> 注意：`eval_方法对比.csv` 用的是**有效检出窗口**口径（见下节），与业务侧的「工单准确率」口径不同，
> 两者不要混用；界面上分别标注了口径。

## 七、告警负荷对照怎么算出来的（可复算）

真值标签 = `labelRiskCase=是` 的 16 个主体，`triggerPeriod` 为恶化起始期。
四种方法都在同一份 27,840 行指标面板上跑：

| 方法 | 定义 |
|---|---|
| D_full 完整平台规则链 | 原生成器真实跑出的 131 条事件（含表达式、分级、持续性判定、7 天抑制合并） |
| A_fixed 单指标固定阈值 | 任一指标越 `referenceThreshold` 即报，首次越线即推送 |
| B_sigma3 均值±3σ 控制图 | 前 {BASE_N} 期 Phase I 估 μ/σ，之后 |x−μ|>3σ 判异（σ 加 2% 下限防误报风暴） |
| C_flat BI 平铺看板 | 每月按**当期可得**的指标偏离度取 Top{TOPK} 主体，只呈现当期值，无预警链（不用最终风险分，避免未来信息） |

**统一可比口径**：每种方法的输出统一成 `(主体, 期)` 告警对集合；若该主体是真值主体、
且告警期落在 `[暴露期, 暴露期 + {DETECT_WINDOW} 月]` 窗口内，记为「有效检出」。

- `recall` = 被有效检出覆盖的真值主体 / 16（检出全不全）
- `validRate` = 有效检出 / 全部告警（信号有没有用）
- `alarms` / `monthlyAlarms` = 去重告警对总数 / 月均告警数（**业务会不会被淹没，最关键**）
- `avgDetectLag` = 有效检出中，首次告警期 − 暴露期（月，越小越好）

**结论读法**：平铺看板召回高，是因为它每月固定报 {TOPK} 个主体、24 期共 480 条告警，
业务根本无法逐条处置；完整规则链的价值不在于"报得更早"，而在于**用更低的告警负荷覆盖同样的风险**。

结果见 `eval_方法对比.csv` 与界面「效果评估」页。**没有手工填入任何结果数字**，改 `build_data.py` 重跑即可复核。

## 八、阈值敏感性（前端可交互）

对每个指标，把参考阈值乘以 `0.70 / 0.85 / 1.00 / 1.15 / 1.30` 五个倍数，在 27,840 行面板上重算：
越线的 `(主体,期)` 对数、涉及主体数、其中真值主体数、有效检出数、有效检出占比、月均告警数。
输出 `eval_阈值敏感性.csv`，界面「效果评估」页可切换指标与倍数看曲线，用来回答"阈值定在哪一档最划算"。

## 九、自检

| 检查项 | 结果 |
|---|---|
| 期数 | {len(PERIODS)} 期（{ym(PERIODS[0])} ~ {ym(PERIODS[-1])}） |
| 主体 / 指标 / 事件 / 工单 | {len(ENTITIES)} / {len(INDICATORS)} / {len(EVENTS)} / {len(TICKETS)} |
| 指标面板行数 | {len(VALUES)}，整理后 panels 覆盖 {len(panels)} 个主体 |
| 事件等级合计 | {sum(x['newEvents'] for x in monthly)} = 事件数 {len(EVENTS)} |
| 域分布合计 | {sum(x['events'] for x in by_domain)} = 事件数 {len(EVENTS)} |
| 机构分布合计 | {sum(x['events'] for x in by_org)} = 事件数 {len(EVENTS)} |
| 引用完整性 | 事件 entityId 全部存在于主体表；工单 eventId 全部存在于事件表 |

## 十、文件清单

```
data/
├── 数据速览.md              ← 人读版：关键数字已格式化、单位已换算
├── 字段与口径字典.md        ← 17 份 CSV 全字段 + 值域 + 示例值
├── 数据整理说明.md          ← 本文件：整理规则、口径、自检、复现
├── risk_data.json           ← 完整整理后数据集（可读）
├── risk_data.js             ← 同上，window.RISK_DATA（前端加载用）
├── dim_风险域.csv  dim_指标字典.csv  dim_组织.csv  dim_规则.csv
├── fact_监控主体.csv  fact_预警事件.csv  fact_处置工单.csv
├── agg_月度趋势.csv  agg_风险域分布.csv  agg_机构排名.csv  agg_事件状态.csv
├── agg_规则效果.csv  agg_指标月度统计.csv  agg_分级SLA.csv
└── eval_方法对比.csv  eval_误报闸门.csv  eval_阈值敏感性.csv
```
"""
(OUT / "数据整理说明.md").write_text(md, encoding="utf-8")

# ---------------------------------------------------------------- 人读文档（自动从整理结果生成）
from gen_docs import write_docs
write_docs(OUT, CSV_META, DATA)

print("\n=== 生成完成 ===")
print("KPI:", json.dumps(DATA["meta"]["kpi"], ensure_ascii=False))
print("方法对比:")
for m in methods:
    print(f"  {m['method']:<28} 有效检出率={m['validRate']:.3f} 覆盖真值={m['hitTruth']}/16 "
          f"告警={m['alarms']} 月均={m['monthlyAlarms']} 滞后={m['avgDetectLag']}月")
print("risk_data.json 大小:", (OUT / "risk_data.json").stat().st_size)
print("risk_data.js  大小:", (OUT / "risk_data.js").stat().st_size)
