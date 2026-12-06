"""异常优先级：把「哪里有问题」变成「先处理哪里」。

方法选择说明（为什么不直接做加权评分）：
加权评分需要人为给「延迟率」和「订单量」赋权，权重一变结论就变，
且容易被误读成「风险概率」。本项目采用可解释的分档规则：

    基准 = 全期延迟率（同一口径分母）
    规模阈值 = 各维度分组订单量的 P75（数据驱动，不是拍脑袋的绝对值）

    P1 高优先级：延迟率 ≥ 基准 +5pp 且 订单量 ≥ P75 → 影响面大，先治理
    P2 专项核查：延迟率 ≥ 基准 +5pp 且 订单量 < P75 → 样本小，先核对数据与场景
    P3 常规观察：延迟率 ≥ 基准 但差距 <5pp
    P4 表现优于基准：延迟率 < 基准

5pp 的业务含义：约每 20 单多 1 单延迟，是运营可感知的最小差异量级。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings  # noqa: E402
from src.database import get_connection  # noqa: E402

PRIORITY_RULE_TEXT = (
    "基准=全期延迟率；规模阈值=该维度分组订单量P75；"
    "延迟率≥基准+5pp且订单量≥P75→P1；延迟率≥基准+5pp且订单量<P75→P2；"
    "延迟率≥基准但差距<5pp→P3；低于基准则P4"
)


def exception_list(dimension_type: str | None = None, priority: str | None = None,
                   min_orders: int = 0) -> pd.DataFrame:
    con = get_connection()
    sql = "SELECT * FROM v_exception_list WHERE order_cnt >= ?"
    params: list = [min_orders]
    if dimension_type:
        sql += " AND dimension_type = ?"
        params.append(dimension_type)
    if priority:
        sql += " AND priority LIKE ?"
        params.append(f"{priority}%")
    sql += " ORDER BY excess_late_orders DESC"
    return con.execute(sql, params).df()


def priority_summary() -> pd.DataFrame:
    con = get_connection()
    return con.execute("""
        SELECT dimension_type,
               priority,
               COUNT(*)                        AS groups,
               SUM(order_cnt)                  AS orders_covered,
               SUM(late_orders)                AS late_covered,
               ROUND(SUM(excess_late_orders),0) AS excess_late_orders
        FROM v_exception_list
        GROUP BY 1, 2
        ORDER BY 1, 2
    """).df()


def rule_thresholds() -> pd.DataFrame:
    """把规则里用到的两个阈值显式打印出来，便于复核与汇报。"""
    con = get_connection()
    return con.execute("""
        SELECT dimension_type,
               ROUND(MAX(baseline_late_rate_pct), 2)   AS baseline_late_rate_pct,
               ROUND(MAX(size_threshold_p75), 0) AS size_threshold_p75_orders,
               ROUND(MAX(baseline_late_rate_pct) + 5, 2)  AS p1_p2_rate_threshold_pct
        FROM v_exception_list
        GROUP BY 1 ORDER BY 1
    """).df()


def key_findings() -> dict:
    """把「哪些维度真有区分度、哪些没有」变成结构化结论，供报告与 AI 引用。"""
    from src.metrics import dimension_summary

    spread = dimension_summary()
    sm = spread.set_index("dimension")
    return {
        "shipping_mode_spread_pp": float(sm.loc["shipping_mode", "spread_pp"]),
        "market_spread_pp": float(sm.loc["market", "spread_pp"]),
        "region_spread_pp": float(sm.loc["order_region", "spread_pp"]),
        "month_spread_pp": float(sm.loc["order_month", "spread_pp"]),
        "p1_groups": exception_list(priority="P1")[["dimension_type", "dimension_value", "order_cnt",
                                                   "late_rate_pct", "gap_pp", "excess_late_orders"]].to_dict("records"),
    }


def write_tables() -> None:
    settings.TABLE_DIR.mkdir(parents=True, exist_ok=True)
    exception_list().to_csv(settings.TABLE_DIR / "03_exception_list.csv", index=False)
    priority_summary().to_csv(settings.TABLE_DIR / "03_priority_summary.csv", index=False)
    rule_thresholds().to_csv(settings.TABLE_DIR / "03_rule_thresholds.csv", index=False)


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    print("[规则阈值]")
    print(rule_thresholds().to_string(index=False))
    print("\n[优先级分布]")
    print(priority_summary().to_string(index=False))
    print("\n[P1 清单]")
    print(exception_list(priority="P1").to_string(index=False))
    print("\n[P2 前 10（专项核查）]")
    print(exception_list(priority="P2").head(10)[
        ["dimension_type", "dimension_value", "order_cnt", "late_rate_pct", "gap_pp"]
    ].to_string(index=False))
    write_tables()
