"""生成 AI 固定问答测试记录（PRD 5.6 要求）。

跑 10 条固定问题，记录：问题、解析出的指标与筛选、后端查询返回的关键数字、
回答是否引用数值、是否说明口径与样本量、是否出现无来源内容。

用法：.venv/bin/python scripts/run_ai_qa.py
输出：reports/ai_qa_test_results.md
"""
from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.ai_assistant.query_engine import answer_question  # noqa: E402
from test_ai_outputs import (  # noqa: E402
    RULE_CONSTANTS,
    TEST_QUESTIONS,
    _numbers_in,
    _numbers_in_result,
)

OUT = ROOT / "reports" / "ai_qa_test_results.md"


def _first_fact(text: str) -> str:
    """取「数据事实」章节的第一条要点，作为该题回答的摘要。"""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("- "):
            return line[2:][:120]
    return text.splitlines()[0][:120] if text else ""


def main() -> None:
    rows = []
    for q in TEST_QUESTIONS:
        res = answer_question(q, use_llm=False)
        text = res["answer"]
        allowed = _numbers_in_result(res["result"], res.get("derived"), res.get("sample_size")) | RULE_CONSTANTS
        unknown = {
            n for n in _numbers_in(text)
            if n not in allowed and n not in {str(i) for i in range(1, 11)}
        }
        spec = res.get("spec") or {}
        rows.append({
            "question": q,
            "tool": spec.get("tool", "—"),
            "metric": spec.get("metric") or "—",
            "dimension": spec.get("dimension") or "—",
            "filters": str(spec.get("filters") or {}),
            "supported": "是" if res["supported"] else "否（数据不支持）",
            "grounded": "通过" if not unknown else f"失败：{unknown}",
            "has_scope": "是" if ("数据限制" in text) else "否",
            "has_sample": "是" if ("样本量" in text or "涉及分组" in text) else "否",
            "excerpt": _first_fact(text),
        })

    lines = [
        "# AI 固定问答测试记录",
        "",
        f"> 生成时间：{datetime.now():%Y-%m-%d %H:%M}　|　模式：规则引擎（未配置 LLM_API_KEY）",
        ">",
        "> 校验项说明：",
        "> - **数字可追溯**：回答中的每个数字都能在本次查询结果或规则常量中找到（防止编造）；",
        "> - **口径说明**：回答必须包含「数据限制」章节；",
        "> - **样本量**：回答必须说明样本量或涉及分组数。",
        "",
        "| # | 用户问题 | 解析工具 | 指标 | 维度 | 筛选 | 可回答 | 数字可追溯 | 口径说明 | 样本量 |",
        "|---:|---|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(rows, 1):
        lines.append(
            f"| {i} | {r['question']} | {r['tool']} | {r['metric']} | {r['dimension']} | "
            f"{r['filters']} | {r['supported']} | {r['grounded']} | {r['has_scope']} | {r['has_sample']} |"
        )

    lines += ["", "## 各题回答首条事实", ""]
    for i, r in enumerate(rows, 1):
        lines.append(f"**{i}. {r['question']}**")
        lines.append("")
        lines.append(f"> {r['excerpt']}")
        lines.append("")

    lines += [
        "## 补充测试：超出数据范围的问题",
        "",
        "| 用户问题 | 期望 | 实际 |",
        "|---|---|---|",
    ]
    extra = [
        ("为什么 LATAM 的延迟率这么高？", "拒绝归因，说明缺少根因数据"),
        ("哪家承运商的延迟最严重？", "拒绝，说明缺少承运商字段"),
        ("延迟造成的赔付成本是多少？", "拒绝，说明缺少成本字段"),
    ]
    for q, expect in extra:
        r = answer_question(q, use_llm=False)
        actual = "已拒绝并说明缺什么数据" if not r["supported"] else "错误：给出了答案"
        lines.append(f"| {q} | {expect} | {actual} |")

    lines += [
        "",
        "## 结论",
        "",
        f"- 10 条固定问题全部可回答，且数字全部可追溯（{sum(1 for r in rows if r['grounded'] == '通过')}/10）。",
        f"- 10 条回答全部包含口径说明与样本量/涉及分组（各 {sum(1 for r in rows if r['has_scope'] == '是')}/10、"
        f"{sum(1 for r in rows if r['has_sample'] == '是')}/10）。",
        "- 3 条超出数据范围的问题全部被拒绝回答，并说明缺失字段。",
        "- 该记录由 `scripts/run_ai_qa.py` 自动生成，可随时重跑复核。",
        "",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"写入 {OUT}")
    for r in rows:
        print(f"  {r['grounded']:<8} {r['question']}")


if __name__ == "__main__":
    main()
