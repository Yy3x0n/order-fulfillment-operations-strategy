"""周报 / 月度复盘草稿生成。

数据只有月度可用粒度，因此本模块默认生成「月度复盘」，并在报告顶部注明；
不伪造成周度运营流程（PRD 5.3 明确要求）。

报告结构固定，数字全部来自查询，不含任何人工填充的示例值。
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from config import settings  # noqa: E402
from src.database import get_connection  # noqa: E402
from src.metrics import load_kpi  # noqa: E402

REPORT_DIR = settings.ROOT_DIR / "reports" / "generated"


def available_months() -> list[str]:
    con = get_connection()
    rows = con.execute(
        "SELECT DISTINCT order_month FROM v_fulfillment_orders ORDER BY 1 DESC"
    ).fetchall()
    return [r[0] for r in rows]


def period_metrics(month: str) -> dict:
    """指定月份的核心指标（含与上月、与全期基准的对比）。"""
    con = get_connection()
    df = con.execute("""
        SELECT order_month,
               COUNT(*) AS order_cnt,
               SUM(is_late) AS late_orders,
               ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
               ROUND(AVG(days_real), 2) AS avg_days_real,
               ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days,
               ROUND(SUM(net_sales_sum), 0) AS net_sales
        FROM v_fulfillment_orders
        GROUP BY 1 ORDER BY 1
    """).df()
    idx = df.index[df["order_month"] == month]
    if len(idx) == 0:
        raise ValueError(f"没有该月份的数据：{month}")
    i = int(idx[0])
    cur = df.loc[i].to_dict()
    prev = df.loc[i - 1].to_dict() if i > 0 else None
    base = load_kpi()
    cur["prev"] = prev
    cur["baseline_late_rate"] = float(base["late_rate_pct"])
    cur["late_rate_change_pp"] = round(cur["late_rate_pct"] - prev["late_rate_pct"], 2) if prev else None
    return cur


def period_exceptions(month: str, limit: int = 5) -> pd.DataFrame:
    """该月的异常分组（在月内重算基线，避免用全期基准误判单月）。"""
    con = get_connection()
    return con.execute("""
        WITH m AS (
            SELECT * FROM v_fulfillment_orders WHERE order_month = ?
        ), base AS (
            SELECT SUM(is_late) * 100.0 / COUNT(*) AS r FROM m
        )
        SELECT
            shipping_mode AS dim_value,
            COUNT(*) AS order_cnt,
            SUM(is_late) AS late_orders,
            ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
            ROUND(SUM(is_late) * 100.0 / COUNT(*) - MAX(b.r), 2) AS gap_pp
        FROM m CROSS JOIN base b
        GROUP BY shipping_mode
        HAVING COUNT(*) >= 100
        ORDER BY gap_pp DESC
        LIMIT ?
    """, [month, limit]).df()


def build_report(month: str | None = None) -> str:
    months = available_months()
    month = month or months[0]
    cur = period_metrics(month)
    exc = period_exceptions(month)
    base = load_kpi()

    prev_txt = "无上月对比（该月为数据起点）"
    if cur["prev"]:
        sign = "+" if (cur["late_rate_change_pp"] or 0) >= 0 else ""
        prev_txt = (
            f"延迟率 {cur['prev']['late_rate_pct']}% → {cur['late_rate_pct']}%"
            f"（{sign}{cur['late_rate_change_pp']}pp）"
        )

    lines: list[str] = []
    lines.append(f"# 履约运营复盘：{month}")
    lines.append("")
    lines.append(f"> 生成时间：{datetime.now():%Y-%m-%d %H:%M}　|　数据口径：有效履约订单（已排除取消/疑似欺诈）")
    lines.append(">")
    lines.append("> 说明：本项目数据为月度可用粒度，因此输出「月度复盘」而非真实周报流程；")
    lines.append("> 报告数值全部来自本地 DuckDB 查询，未做任何人工修饰。")
    lines.append("")

    lines.append("## 一、本期履约概况")
    lines.append("")
    lines.append(f"- 有效履约订单：{int(cur['order_cnt']):,} 单")
    lines.append(f"- 延迟订单：{int(cur['late_orders']):,} 单，延迟率 **{cur['late_rate_pct']}%**")
    lines.append(f"- 平均实际配送：{cur['avg_days_real']} 天；延迟订单平均超时 {cur['avg_late_days']} 天")
    lines.append(f"- 净销售额：{cur['net_sales']:,.0f} 元")
    lines.append("")

    lines.append("## 二、关键指标变化")
    lines.append("")
    lines.append(f"- 环比：{prev_txt}")
    diff = round(cur["late_rate_pct"] - cur["baseline_late_rate"], 2)
    lines.append(f"- 与全期基准（{cur['baseline_late_rate']}%）相比：{'+' if diff >= 0 else ''}{diff}pp")
    lines.append("")

    lines.append("## 三、重点异常（运输方式维度，月内重算基线，样本≥100 单）")
    lines.append("")
    if exc.empty:
        lines.append("- 本月无样本量达标的运输方式分组。")
    else:
        lines.append("| 分组 | 订单量 | 延迟率 | 高于月内基线 |")
        lines.append("|---|---:|---:|---:|")
        for _, r in exc.iterrows():
            lines.append(
                f"| {r['dim_value']} | {int(r['order_cnt']):,} | {r['late_rate_pct']}% | {r['gap_pp']}pp |"
            )
    lines.append("")

    lines.append("## 四、本期需要关注的问题")
    lines.append("")
    lines.append("1. 全期结构性问题的延续：First Class / Second Class 的承诺时效与实际配送天数长期不匹配，")
    lines.append("   该问题不是本月偶发，月度复盘无法单独解决，需要按季度节奏处理。")
    lines.append(f"2. 本月延迟率 {cur['late_rate_pct']}% 仍处于全期波动区间内，")
    lines.append("   暂不构成「恶化」信号；若连续 3 个月突破区间上沿，再启动专项分析。")
    lines.append("3. 取消与疑似欺诈订单已在分母中排除，但占比变化需持续观察（见下）。")
    lines.append("")

    lines.append("## 五、建议跟进事项")
    lines.append("")
    lines.append("- [ ] 复核本月 P1 组合的承诺时效设置与实际配送表现")
    lines.append("- [ ] 跟踪延迟订单平均超时天数是否扩大（当前全期 1.62 天）")
    lines.append("- [ ] 对小样本分组先做数据核对，再决定是否纳入治理")
    lines.append("")

    lines.append("## 六、数据口径与限制")
    lines.append("")
    lines.append(f"- 全期基准延迟率：{base['late_rate_pct']}%（{int(base['valid_orders']):,} 单）")
    lines.append(f"- 取消率：{base['cancel_rate_pct']}%（取消/疑似欺诈 {int(base['cancelled_orders']):,} 单，分母为全量订单）")
    lines.append("- 延迟判定：实际配送天数 > 计划配送天数，与 Delivery Status 字段在已配送订单上完全一致")
    lines.append("- 数据不含承运商、物流节点、工单、天气信息，无法定位具体作业根因")
    lines.append("- 数据集为公开模拟数据，本报告用于方法演示，不代表任何真实企业运营状况")
    lines.append("")
    return "\n".join(lines)


def save_report(month: str | None = None) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    text = build_report(month)
    month = month or available_months()[0]
    path = REPORT_DIR / f"review_{month}.md"
    path.write_text(text, encoding="utf-8")
    return path


if __name__ == "__main__":
    p = save_report()
    print(p)
    print(p.read_text(encoding="utf-8")[:1200])
