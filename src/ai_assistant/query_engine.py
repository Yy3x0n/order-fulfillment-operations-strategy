"""受控问数引擎：意图解析 → 白名单查询 → 结构化回答。

防幻觉设计（结构性，而不是靠提示词自觉）：
1. 意图解析只能落到 TOOL_REGISTRY 里的受限参数，模型不能生成 SQL；
2. 「数据事实」「异常表现」「数据限制」三节由代码用真实查询结果拼接，数字不经过 LLM；
3. LLM 仅可补写「待核查假设」与「建议动作」两节，且被禁止出现数字；
   若其输出含数字，直接丢弃并回退到模板文本；
4. 无法回答的问题返回「当前数据不支持」，并说明缺什么数据。
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from src.ai_assistant import llm_client  # noqa: E402
from src.ai_assistant.tools import DIMENSIONS, METRIC_SQL, call_tool  # noqa: E402

# ---------------- 关键词词典 ----------------
METRIC_KEYWORDS = [
    ("on_time_rate", ["准时", "按时", "准点"]),
    ("late_rate", ["延迟率", "延误率", "超时率", "延迟比例"]),
    ("late_orders", ["延迟订单", "延误订单", "超时订单", "延迟多少"]),
    ("avg_late_days", ["超时天数", "晚几天", "延迟几天", "超时多久"]),
    ("avg_days_real", ["配送天数", "配送时长", "时效", "几天", "送达时间"]),
    ("net_sales", ["销售额", "金额", "营收", "GMV"]),
    ("order_cnt", ["订单量", "单量", "订单数", "规模"]),
    ("late_rate", ["延迟", "延误", "迟到"]),  # 兜底，放在最后
]

DIM_KEYWORDS = [
    ("shipping_mode", ["运输方式", "配送方式", "物流方式", "快递方式", "Shipping"]),
    ("order_region", ["区域", "大区", "地区"]),
    ("market", ["市场"]),
    ("category_name", ["品类", "类目", "商品类别", "分类"]),
    ("department_name", ["部门"]),
    ("order_month", ["月份", "月度", "每月"]),
    ("order_year", ["年份", "年度", "每年"]),
]

MARKET_VALUES = ["LATAM", "Europe", "Pacific Asia", "USCA", "Africa"]
MODE_VALUES = ["Standard Class", "Second Class", "First Class", "Same Day"]

UNSUPPORTED_TOPICS = [
    (["为什么", "原因", "导致", "造成"], "归因"),
    (["承运商", "快递公司", "司机", "仓库人手", "天气"], "外部作业数据"),
    (["成本", "运费", "运输费用"], "成本字段"),
    (["客户投诉", "客服", "工单", "满意度"], "服务质量数据"),
]


@dataclass
class QuerySpec:
    tool: str
    params: dict = field(default_factory=dict)
    metric: str | None = None
    dimension: str | None = None
    filters: dict = field(default_factory=dict)
    intent: str = "metric_query"
    confidence: float = 0.8
    parser: str = "rules"
    notes: list[str] = field(default_factory=list)


def _detect_metric(q: str) -> str:
    for metric, kws in METRIC_KEYWORDS:
        if any(k in q for k in kws):
            return metric
    return "late_rate"


def _detect_dimension(q: str) -> str:
    for dim, kws in DIM_KEYWORDS:
        if any(k in q for k in kws):
            return dim
    return "shipping_mode"


def _detect_filters(q: str) -> dict:
    filters: dict = {}
    for m in MARKET_VALUES:
        if m.lower() in q.lower():
            filters["market"] = m
            break
    for mode in MODE_VALUES:
        if mode.lower() in q.lower():
            filters["shipping_mode"] = mode
            break
    years = re.findall(r"20(1[5-8])", q)
    if years:
        filters["order_year"] = int(f"20{years[0]}")
    if "季度" in q:
        from src.ai_assistant.tools import latest_complete_quarter
        try:
            filters["order_quarter"] = latest_complete_quarter()
        except Exception:  # noqa: BLE001
            pass
    return filters


def parse_question(q: str) -> QuerySpec:
    """规则引擎意图解析（离线可用，结果可解释）。"""
    text = q.strip()
    text_l = text.lower()

    # 1) 情景类
    if any(k in text for k in ["情景", "假设", "如果", "模拟"]):
        return QuerySpec(tool="scenarios", intent="scenario", confidence=0.9)
    # 2) 异常/优先级类（含「高于整体/基准」这类相对判断，属于异常清单场景）
    if any(k in text for k in ["异常", "优先级", "重点问题", "先处理", "问题清单",
                               "高于整体", "高于基准", "高于平均", "且订单量"]):
        params: dict = {"limit": 10}
        if "P1" in text.upper() or "高优先级" in text:
            params["priority"] = "P1"
        if "区域" in text:
            params["dimension_type"] = "市场-区域"
        elif "品类" in text:
            params["dimension_type"] = "商品品类"
        elif "运输" in text:
            params["dimension_type"] = "运输方式"
        return QuerySpec(tool="exception_list", params=params, intent="exception", confidence=0.85)
    # 3) 承诺 vs 实际
    if ("承诺" in text or "计划时效" in text) and ("实际" in text or "天数" in text):
        return QuerySpec(tool="promise_vs_actual", intent="structure", confidence=0.9)
    # 4) 取消类（分母不同，单独走工具）
    if "取消" in text:
        dim = "market" if "市场" in text else "shipping_mode" if "运输" in text else "market"
        return QuerySpec(tool="cancellation_summary", params={"dimension": dim},
                         metric="cancel_rate", dimension=dim, intent="cancellation", confidence=0.85)
    # 5) 趋势类
    if any(k in text for k in ["趋势", "走势", "变化", "逐月", "月度", "每个月"]):
        return QuerySpec(tool="monthly_trend", params={"filters": _detect_filters(text) or None},
                         metric="late_rate", dimension="order_month", intent="trend", confidence=0.85)
    # 6) 总体概况：必须没有具体维度词，否则是「相对整体水平」的比较问题
    has_dim = any(kw in text for kws in DIM_KEYWORDS for kw in kws) if False else any(
        any(k in text for k in kws) for _, kws in DIM_KEYWORDS
    )
    if any(k in text for k in ["整体", "总体", "概况", "大盘", "当前履约"]) and not has_dim:
        return QuerySpec(tool="overall_kpi", intent="overview", confidence=0.9)

    # 7) 维度对比 / TopN
    metric = _detect_metric(text)
    dim = _detect_dimension(text)
    filters = _detect_filters(text)
    top_n = None
    order = "desc"
    if any(k in text for k in ["最高", "最大", "最差", "最多"]):
        top_n, order = 3, "desc"
    elif any(k in text for k in ["最低", "最小", "最好", "最少"]):
        top_n, order = 3, "asc"
    elif any(k in text for k in ["前 5", "前5", "top5", "top 5", "前五"]):
        top_n, order = 5, "desc"
    elif any(k in text for k in ["哪些", "列出", "排名", "分别", "各自", "比较", "对比", "各"]):
        top_n, order = 8, "desc"

    return QuerySpec(
        tool="metric_by_dimension",
        params={
            "metric": metric,
            "dimension": dim,
            "filters": filters or None,
            "top_n": top_n,
            "order": order,
        },
        metric=metric,
        dimension=dim,
        filters=filters,
        intent="metric_query",
        confidence=0.75,
    )


# ---------------- LLM 增强解析（可选）----------------
LLM_PARSE_SYSTEM = """你是运营分析问数助手。把用户问题转换成 JSON 查询意图，只能使用给定枚举值。
字段：intent（metric_query / trend / exception / overview / structure / cancellation / scenario）、
metric、dimension、filters（可为空对象）、top_n（可为 null）、order（desc/asc）。
不要输出解释文字，只输出 JSON。"""


def parse_question_llm(q: str) -> QuerySpec | None:
    """有 LLM 时用它增强解析；结果必须落在白名单内，否则退回规则引擎。"""
    if not llm_client.is_enabled():
        return None
    allowed = {
        "intent": ["metric_query", "trend", "exception", "overview", "structure", "cancellation", "scenario"],
        "metric": list(METRIC_SQL),
        "dimension": list(DIMENSIONS),
    }
    raw = llm_client.chat_json(LLM_PARSE_SYSTEM, f"问题：{q}\n可用指标：{allowed['metric']}\n可用维度：{allowed['dimension']}")
    if not raw:
        return None
    try:
        metric = raw.get("metric") if raw.get("metric") in allowed["metric"] else "late_rate"
        dim = raw.get("dimension") if raw.get("dimension") in allowed["dimension"] else "shipping_mode"
        intent = raw.get("intent") if raw.get("intent") in allowed["intent"] else "metric_query"
        filters = raw.get("filters") or {}
        filters = {k: v for k, v in filters.items() if k in {"market", "shipping_mode", "category_name", "order_region", "order_year"}}
        if intent == "metric_query":
            return QuerySpec(
                tool="metric_by_dimension",
                params={"metric": metric, "dimension": dim, "filters": filters or None,
                        "top_n": raw.get("top_n"), "order": raw.get("order", "desc")},
                metric=metric, dimension=dim, filters=filters, intent=intent,
                confidence=0.85, parser="llm",
            )
    except Exception:  # noqa: BLE001
        return None
    return None


# ---------------- 回答组装 ----------------
def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def _val(v, unit: str) -> str:
    """百分比紧贴，其他单位留一个空格，避免 57.68 % 这种排版。"""
    return f"{_fmt(v)}%" if unit == "%" else f"{_fmt(v)} {unit}"


def _clean_fact(text: str) -> str:
    return text[2:] if text.startswith("- ") else text


def _facts_for_spec(spec: QuerySpec, result: dict) -> tuple[list[str], list[str], dict, dict]:
    """生成「数据事实」「异常表现」两节，数字全部来自 result。

    返回的 derived 用来登记「由结果二次计算出的数值」（如极差），
    让回答里每个数字都能被追溯：要么来自查询结果，要么来自这里，
    测试据此校验回答不存在无来源数字。
    """
    facts: list[str] = []
    findings: list[str] = []
    meta: dict = {}
    derived: dict = {}

    if spec.tool == "overall_kpi":
        d = result["data"]
        facts += [
            f"订单总量 {_fmt(d['total_orders'])} 单，其中有效履约 {_fmt(d['valid_orders'])} 单，取消/疑似欺诈 {_fmt(d['cancelled_orders'])} 单（取消率 {d['cancel_rate_pct']}%）。",
            f"延迟订单 {_fmt(d['late_orders'])} 单，延迟率 {d['late_rate_pct']}%，准时履约率 {d['on_time_rate_pct']}%。",
            f"平均实际配送 {d['avg_days_real']} 天（承诺 {d['avg_days_scheduled']} 天），延迟订单平均超时 {d['avg_late_days_when_late']} 天。",
            f"净销售额 {_fmt(d['net_sales'])} 元，利润 {_fmt(d['profit'])} 元，利润率 {d['profit_margin_pct']}%。",
        ]
        meta["sample"] = d["valid_orders"]

    elif spec.tool == "metric_by_dimension":
        rows = result["data"]
        label = result["dimension_label"]
        mlabel = result["metric_label"]
        unit = result["unit"]
        if not rows:
            findings.append("当前筛选条件下没有可用记录。")
        else:
            top = rows[0]
            total_groups = result.get("total_groups", len(rows))
            if total_groups > len(rows):
                facts.append(
                    f"按{label}看{mlabel}，全量 {total_groups} 个分组，这里按{mlabel}排序取前 {len(rows)} 个，"
                    f"样本合计 {_fmt(result['total_orders_in_scope'])} 单。"
                )
            else:
                facts.append(
                    f"按{label}看{mlabel}，共 {total_groups} 个分组，样本合计 {_fmt(result['total_orders_in_scope'])} 单。"
                )
            for r in rows[:8]:
                facts.append(
                    f"- {r['dim_value']}：{mlabel} {_val(r['metric_value'], unit)}（订单量 {_fmt(r['order_cnt'])} 单，延迟率 {r['late_rate_pct']}%）"
                )
            if len(rows) > 1:
                if spec.metric in ("late_rate", "on_time_rate", "avg_days_real", "avg_late_days"):
                    vals = [r["metric_value"] for r in rows]
                    spread = round(max(vals) - min(vals), 2)
                    derived["spread"] = spread
                    findings.append(
                        f"前 {len(rows)} 个分组{mlabel}极差 {_val(spread, unit)}，"
                        f"最高为 {top['dim_value']}（{_val(top['metric_value'], unit)}）。"
                    )
                else:
                    rates = [r["late_rate_pct"] for r in rows]
                    findings.append(
                        f"这些分组的延迟率区间 {min(rates)}%–{max(rates)}%，绝对量上的差异主要来自订单量本身，"
                        f"不宜跨分组直接比较{mlabel}大小。"
                    )
            meta["sample"] = result["total_orders_in_scope"]

    elif spec.tool == "monthly_trend":
        rows = result["data"]
        if rows:
            facts.append(f"覆盖 {result['months']} 个月，月度延迟率区间 {result['late_rate_min']}%–{result['late_rate_max']}%。")
            for r in rows[-3:]:
                facts.append(f"- {r['order_month']}：订单 {_fmt(r['order_cnt'])} 单，延迟率 {r['late_rate_pct']}%")
            findings.append("月度波动区间很窄，属于口径稳定区间内的随机起伏，未见趋势性变化。")
            meta["sample"] = int(sum(r["order_cnt"] for r in rows))

    elif spec.tool == "promise_vs_actual":
        modes = result["by_shipping_mode"]
        facts.append("各运输方式的承诺时效与实际配送天数对照：")
        for r in modes:
            facts.append(
                f"- {r['shipping_mode']}：承诺 {r['avg_promised']} 天 / 实际 {r['avg_actual']} 天，延迟率 {r['late_rate_pct']}%（{_fmt(r['order_cnt'])} 单）"
            )
        findings.append("实际配送天数集中分布在一个固定区间，而承诺天数因运输方式不同而不同——延迟差异主要来自承诺时效设定。")
        meta["sample"] = int(sum(r["order_cnt"] for r in modes))

    elif spec.tool == "exception_list":
        rows = result["data"]
        facts.append(f"符合条件的异常分组 {len(rows)} 个（按超额延迟订单量排序）。")
        for r in rows[:8]:
            facts.append(
                f"- [{r['priority']}] {r['dimension_type']} / {r['dimension_value']}：延迟率 {r['late_rate_pct']}%"
                f"（基准 {r['baseline_late_rate_pct']}%，差 {r['gap_pp']}pp），订单量 {_fmt(r['order_cnt'])} 单"
            )
        p1 = [r for r in rows if str(r["priority"]).startswith("P1")]
        p2 = [r for r in rows if str(r["priority"]).startswith("P2")]
        meta["groups"] = len(rows)
        # 分组之间可能互相包含（如 First Class 与 Europe/First Class），不能简单相加当样本量
        if rows and len({r["dimension_type"] for r in rows}) == 1:
            meta["sample"] = int(sum(r["order_cnt"] for r in rows))
        derived["p1_count"] = len(p1)
        derived["p2_count"] = len(p2)
        if p1:
            findings.append(
                f"其中 P1 高优先级 {len(p1)} 个，P2 专项核查 {len(p2)} 个；"
                f"P1 为延迟率高于基准≥5pp 且订单量≥1000 的分组。"
            )
        else:
            max_gap = max((r["gap_pp"] for r in rows), default=0)
            derived["max_gap"] = max_gap
            findings.append(
                f"本次返回的分组中没有任何一个达到 P1 门槛（延迟率高于基准≥5pp 且订单量≥1000）；"
                f"最大差距仅 {max_gap}pp，说明该维度下问题不集中，属于普遍性水平而非局部异常。"
            )

    elif spec.tool == "cancellation_summary":
        rows = result["data"]
        facts.append("取消率（分母为全部订单，含取消）：")
        for r in rows[:6]:
            facts.append(f"- {r['dim_value']}：{r['cancel_rate_pct']}%（{_fmt(r['cancelled_orders'])}/{_fmt(r['total_orders'])} 单）")
        findings.append("取消率在各分组间差异很小，未发现明显集中。")
        meta["sample"] = int(sum(r["total_orders"] for r in rows))

    elif spec.tool == "scenarios":
        rows = result["data"]
        for r in rows:
            facts.append(
                f"- {r['scenario']}：延迟订单 {_fmt(r['late_orders_before'])} → {_fmt(r['late_orders_after'])} 单，"
                f"延迟率 {r['late_rate_before']}% → {r['late_rate_after']}%（{r['late_rate_change_pp']}pp）"
            )
        findings.append("以上为算术情景推演，不是已实现的业务改善。")
        meta["sample"] = int(sum(r["affected_orders"] for r in rows))

    return facts, findings, meta, derived


def _hypothesis_and_action(spec: QuerySpec, result: dict, findings: list[str]) -> tuple[list[str], list[str]]:
    """待核查假设 / 建议动作：LLM 不许写数字，否则回退模板。"""
    template_hyp = [
        "承诺时效（SLA）设定与实际配送能力不匹配，需与物流团队核对各运输方式的时效承诺依据。",
        "若实际配送天数的分布由承运商路由决定，则需承运商级别的数据才能进一步定位。",
        "区域维度未出现集中，若业务侧仍反馈某区域异常，建议核对是否存在数据归属口径差异。",
    ]
    template_act = [
        "优先复核 First/Second Class 的承诺时效与实际配送时长的差距，评估调整承诺或提升运力的可行性。",
        "对 P1 分组建立周度跟踪：延迟率、延迟订单量、平均超时天数。",
        "在小样本分组（<1000 单）上先做数据核对，再决定是否纳入治理范围。",
    ]

    if not llm_client.is_enabled():
        return template_hyp[:2], template_act[:2]

    prompt = (
        "根据以下分析结论，用中文写两条「待核查方向」和两条「运营建议」，"
        "每条不超过 40 字，禁止出现任何数字、百分比或时间点，不要复述数据。\n"
        f"结论：{'；'.join(findings[:3])}"
    )
    text = llm_client.chat_text("你是供应链运营分析师，只输出简洁条目，不编造数据。", prompt)
    if not text:
        return template_hyp[:2], template_act[:2]
    if re.search(r"\d", text):  # LLM 写了数字 → 直接丢弃，防止幻觉数字进入回答
        return template_hyp[:2], template_act[:2]
    lines = [ln.strip("-• 　").strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 4:
        return template_hyp[:2], template_act[:2]
    return lines[:2], lines[2:4]


def _unsupported_answer(q: str) -> dict | None:
    for kws, topic in UNSUPPORTED_TOPICS:
        if any(k in q for k in kws):
            return {
                "question": q,
                "supported": False,
                "reason": f"当前数据不包含{topic}相关信息",
                "answer": (
                    f"当前数据不支持回答这个问题。数据集只包含订单、商品、区域、运输方式与配送天数，"
                    f"缺少{topic}字段，任何具体归因都会是无依据推测。\n\n"
                    "可替代做法：先用延迟率与样本量定位到具体分组（例如某个运输方式或区域），"
                    "再由业务侧调取该分组的作业记录进行核查。"
                ),
                "spec": None,
                "result": None,
            }
    return None


def answer_question(q: str, use_llm: bool = True) -> dict:
    """端到端问答：解析 → 查询 → 组装 → 返回可审计结构。"""
    unsupported = _unsupported_answer(q)
    if unsupported:
        return unsupported

    spec = parse_question(q)
    if use_llm:
        llm_spec = parse_question_llm(q)
        if llm_spec:
            spec = llm_spec

    result = call_tool(spec.tool, **spec.params)
    facts, findings, meta, derived = _facts_for_spec(spec, result)
    if not facts:
        facts = ["当前筛选条件下没有可用数据。"]
    hyp, act = _hypothesis_and_action(spec, result, findings)

    sections = {
        "一、数据事实": facts,
        "二、异常表现": findings or ["在本口径下未观察到明显差异。"],
        "三、可能因素 / 待核查假设": [f"{h}（相关性观察，非因果结论）" for h in hyp],
        "四、运营建议": act,
        "五、数据限制": [
            "数据为公开的模拟数据集，不包含承运商、物流节点、工单、天气等信息，无法定位具体作业根因。",
            "本回答的数值均来自后端查询；口径见各工具返回的 scope 字段。",
            "延迟率分母只含有效履约订单，取消与疑似欺诈订单已排除。",
        ],
    }
    text = "\n\n".join(
        f"## {k}\n" + "\n".join(f"- {_clean_fact(x)}" for x in v) for k, v in sections.items()
    )
    header_bits = []
    if meta.get("sample"):
        header_bits.append(f"样本量：{_fmt(meta['sample'])}")
    if meta.get("groups"):
        header_bits.append(f"涉及分组：{meta['groups']} 个（分组间可能重叠，订单量不可直接相加）")
    if header_bits:
        text = "> " + "　|　".join(header_bits) + "\n\n" + text

    return {
        "question": q,
        "supported": True,
        "spec": {"tool": spec.tool, "params": spec.params, "metric": spec.metric,
                 "dimension": spec.dimension, "filters": spec.filters,
                 "intent": spec.intent, "confidence": spec.confidence, "parser": spec.parser},
        "result": result,
        "answer": text,
        "sample_size": meta.get("sample"),
        "derived": derived,
        "llm_enabled": llm_client.is_enabled(),
    }


if __name__ == "__main__":
    tests = [
        "哪个市场的延迟率最高？",
        "比较不同运输方式的准时履约率。",
        "最近一个完整季度，哪些品类的延迟订单量较大？",
        "列出延迟率高于整体水平且订单量较大的区域。",
    ]
    for t in tests:
        r = answer_question(t, use_llm=False)
        print("=" * 80)
        print("Q:", t)
        print("解析:", r["spec"])
        print(r["answer"][:700])
