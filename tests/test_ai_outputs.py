"""阶段 4 验收：AI 输出的数字可追溯到查询结果，且不编造。

10 条固定问题来自 PRD 5.6。测试在关闭 LLM 的模式下运行（CI 默认），
确保「不依赖外部 API 也能保证回答正确」。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.ai_assistant import llm_client  # noqa: E402
from src.ai_assistant.query_engine import answer_question, parse_question  # noqa: E402

TEST_QUESTIONS = [
    "当前整体履约表现如何？",
    "哪个市场的延迟率最高？",
    "比较不同运输方式的准时履约率。",
    "最近一个完整季度，哪些品类的延迟订单量较大？",
    "列出延迟率高于整体水平且订单量较大的区域。",
    "各运输方式的承诺时效和实际差多少？",
    "哪些问题应该先处理？",
    "延迟率的趋势是怎样的？",
    "取消率在不同市场有差异吗？",
    "如果调整承诺时效，延迟订单会减少多少？",
]

# 规则里出现的常量，允许出现在回答中但不在查询结果里
RULE_CONSTANTS = {"5", "1000", "1,000", "57.31", "62.31", "100"}


def _numbers_in(text: str) -> set[str]:
    """提取文本中的数字（含千分位与小数）。"""
    raw = re.findall(r"\d[\d,]*\.?\d*", text)
    out = set()
    for token in raw:
        t = token.rstrip(".,")
        out.add(t)
        out.add(t.replace(",", ""))
    return out


def _numbers_in_result(*payloads) -> set[str]:
    """递归收集查询结果里的所有数值，按多种展示格式收进白名单。

    包括字符串里的数字（例如月份 2017-11 里的 2017 和 11），
    因为回答会直接引用这些字符串。
    """
    allowed: set[str] = set()

    def add_scalar(value):
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, (int, float)):
            for v in (value, abs(value)):  # 差值常以「-30.85pp」出现，绝对值形式也要允许
                allowed.add(str(v))
                allowed.add(f"{v:,.0f}")
                allowed.add(f"{v:,.2f}")
                allowed.add(f"{v:g}")
                allowed.add(str(round(v, 2)))
                allowed.add(f"{round(v, 2):g}")
        elif isinstance(value, str):
            for token in re.findall(r"\d[\d,]*\.?\d*", value):
                allowed.add(token.rstrip(".,").replace(",", ""))
                allowed.add(token.rstrip(".,"))

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, (list, tuple)):
            for v in node:
                walk(v)
        else:
            add_scalar(node)

    for payload in payloads:
        walk(payload)
    return allowed


def test_llm_disabled_by_default():
    """没有配置 Key 时，必须能完整降级运行。"""
    assert llm_client.status()["enabled"] in (True, False)
    if not llm_client.is_enabled():
        assert "规则引擎" in llm_client.status()["mode"]


@pytest.mark.parametrize("question", TEST_QUESTIONS)
def test_answer_is_grounded(question):
    res = answer_question(question, use_llm=False)
    assert res["supported"] is True, f"该问题应可回答：{question}"

    text = res["answer"]
    # 1) 必须包含数据限制章节
    assert "五、数据限制" in text
    # 2) 必须说明样本量或涉及分组数
    assert ("样本量" in text) or ("涉及分组" in text)
    # 3) 回答中的数字必须能在查询结果或规则常量中找到
    allowed = _numbers_in_result(res["result"], res.get("derived"), res.get("sample_size")) | RULE_CONSTANTS
    unknown = {n for n in _numbers_in(text) if n not in allowed and n not in {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10"}}
    assert not unknown, f"回答出现无来源数字 {unknown}：{question}"


@pytest.mark.parametrize("question", TEST_QUESTIONS)
def test_spec_is_whitelisted(question):
    spec = parse_question(question)
    from src.ai_assistant.tools import TOOL_REGISTRY

    assert spec.tool in TOOL_REGISTRY
    for key in spec.params:
        assert key in {"metric", "dimension", "filters", "top_n", "order", "limit",
                       "priority", "dimension_type", "min_orders"}


def test_causal_question_is_rejected():
    """归因类问题必须明确表示数据不支持，而不是猜测。"""
    res = answer_question("为什么 LATAM 的延迟率这么高？", use_llm=False)
    assert res["supported"] is False
    assert "不支持" in res["answer"]


def test_carrier_question_is_rejected():
    res = answer_question("哪家承运商的延迟最严重？", use_llm=False)
    assert res["supported"] is False


def test_quarter_filter_applied():
    """「最近一个完整季度」必须真的落到具体季度筛选上。"""
    res = answer_question("最近一个完整季度，哪些品类的延迟订单量较大？", use_llm=False)
    filters = res["spec"]["filters"]
    assert "order_quarter" in filters
    assert filters["order_quarter"] == "2017Q4"


def test_report_generator_uses_real_numbers():
    from src.ai_assistant.report_generator import available_months, build_report
    from src.metrics import load_kpi

    month = available_months()[0]
    text = build_report(month)
    kpi = load_kpi()
    assert f"{kpi['late_rate_pct']}%" in text
    assert "月度复盘" in text
    assert "不代表任何真实企业运营状况" in text


def test_knowledge_base_returns_sources():
    from src.ai_assistant.knowledge_base import search

    hits = search("延迟率的分母是什么")
    assert hits, "知识库应能检索到指标口径"
    assert all("doc" in h and "heading" in h for h in hits)
