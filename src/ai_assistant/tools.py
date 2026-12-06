"""受控查询工具层：AI 唯一允许的数据访问入口。

设计约束（对应 PRD 5.1）：
1. 只暴露白名单函数，不接受自由 SQL；
2. 每个函数返回「数值 + 口径 + 样本量 + 分母」，让 LLM 无法脱离数据编造；
3. 指标表达式集中在 METRIC_SQL，避免同一指标在多个地方各写一遍。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from config import settings  # noqa: E402
from src.database import get_connection  # noqa: E402

# 指标白名单：名称 -> (SQL 表达式, 单位, 口径说明)
METRIC_SQL: dict[str, tuple[str, str, str]] = {
    "late_rate": ("SUM(is_late) * 100.0 / COUNT(*)", "%", "延迟订单 / 有效履约订单"),
    "on_time_rate": ("(COUNT(*) - SUM(is_late)) * 100.0 / COUNT(*)", "%", "准时或提前订单 / 有效履约订单"),
    "order_cnt": ("COUNT(*)", "单", "有效履约订单数（已排除取消/欺诈订单）"),
    "late_orders": ("SUM(is_late)", "单", "实际配送天数 > 计划配送天数的订单数"),
    "avg_days_real": ("AVG(days_real)", "天", "有效履约订单的平均实际配送天数"),
    "avg_late_days": ("AVG(CASE WHEN is_late = 1 THEN late_days END)", "天", "仅对延迟订单计算的平均超时天数"),
    "net_sales": ("SUM(net_sales_sum)", "元", "折后订单金额合计（净销售额）"),
}

DIMENSIONS = {
    "market": "市场",
    "order_region": "区域",
    "shipping_mode": "运输方式",
    "category_name": "商品品类",
    "department_name": "部门",
    "order_month": "月份",
    "order_quarter": "季度",
    "order_year": "年份",
}

FILTER_COLUMNS = {"market", "shipping_mode", "category_name", "order_region", "order_year", "order_quarter"}

SCOPE_NOTE = (
    "统计范围：DataCo 公开数据集全部订单；"
    "延迟率分母只含有效履约订单（配送状态为 Shipping on time / Advance shipping / Late delivery，"
    "且排除取消与疑似欺诈订单）；延迟判定=实际配送天数>计划配送天数。"
)


def _where(filters: dict[str, Any] | None) -> tuple[str, list]:
    if not filters:
        return "", []
    clauses, params = [], []
    for key, value in filters.items():
        if key not in FILTER_COLUMNS:
            raise ValueError(f"不支持的筛选字段：{key}")
        if isinstance(value, (list, tuple)):
            placeholders = ",".join(["?"] * len(value))
            clauses.append(f"{key} IN ({placeholders})")
            params.extend(value)
        else:
            clauses.append(f"{key} = ?")
            params.append(value)
    return " WHERE " + " AND ".join(clauses), params


def overall_kpi() -> dict:
    """整体核心指标（一次性返回，供总览类问题使用）。"""
    con = get_connection()
    row = con.execute("SELECT * FROM v_kpi_overall").df().iloc[0].to_dict()
    return {
        "data": {k: (None if pd.isna(v) else v) for k, v in row.items()},
        "scope": SCOPE_NOTE,
        "source": "v_kpi_overall",
    }


def metric_by_dimension(
    metric: str = "late_rate",
    dimension: str = "market",
    filters: dict | None = None,
    top_n: int | None = None,
    order: str = "desc",
    min_orders: int = 0,
) -> dict:
    """按单一维度聚合一个指标。这是自然语言查询的主力工具。"""
    if metric not in METRIC_SQL:
        raise ValueError(f"不支持的指标：{metric}；可用：{list(METRIC_SQL)}")
    if dimension not in DIMENSIONS:
        raise ValueError(f"不支持的维度：{dimension}；可用：{list(DIMENSIONS)}")

    expr, unit, metric_note = METRIC_SQL[metric]
    where, params = _where(filters)
    direction = "DESC" if order.lower() == "desc" else "ASC"
    limit = f" LIMIT {int(top_n)}" if top_n else ""

    sql = f"""
        SELECT
            {dimension}                                        AS dim_value,
            {expr}                                             AS metric_value,
            COUNT(*)                                           AS order_cnt,
            SUM(is_late)                                       AS late_orders,
            ROUND(SUM(is_late) * 100.0 / COUNT(*), 2)          AS late_rate_pct
        FROM v_fulfillment_orders
        {where}
        GROUP BY 1
        HAVING COUNT(*) >= {int(min_orders)}
        ORDER BY metric_value {direction}
        {limit}
    """
    con = get_connection()
    df = con.execute(sql, params).df()
    df["metric_value"] = df["metric_value"].round(2)
    df["dim_value"] = df["dim_value"].astype(str).str.strip().str.replace(r"\s+", " ", regex=True)

    count_sql = f"SELECT COUNT(*) FROM (SELECT {dimension} FROM v_fulfillment_orders {where} GROUP BY 1 HAVING COUNT(*) >= {int(min_orders)}) t"
    total_groups = int(con.execute(count_sql, params).fetchone()[0])

    return {
        "data": df.to_dict("records"),
        "metric": metric,
        "metric_label": {"late_rate": "延迟率", "on_time_rate": "准时履约率", "order_cnt": "订单量",
                         "late_orders": "延迟订单量", "avg_days_real": "平均实际配送天数",
                         "avg_late_days": "平均超时天数", "net_sales": "净销售额"}[metric],
        "unit": unit,
        "metric_note": metric_note,
        "dimension": dimension,
        "dimension_label": DIMENSIONS[dimension],
        "filters": filters or {},
        "total_orders_in_scope": int(df["order_cnt"].sum()),
        "total_groups": total_groups,
        "returned_groups": int(len(df)),
        "scope": SCOPE_NOTE,
        "source": f"v_fulfillment_orders grouped by {dimension}",
    }


def compare_dimension(
    metric: str = "on_time_rate",
    dimension: str = "shipping_mode",
    filters: dict | None = None,
) -> dict:
    """维度间的横向对比（返回全部取值，不做 TopN 截断）。"""
    return metric_by_dimension(metric=metric, dimension=dimension, filters=filters, top_n=None)


def exception_list(priority: str | None = None, dimension_type: str | None = None,
                   limit: int = 20, min_orders: int = 0) -> dict:
    """异常清单（含优先级、样本量、与基准的差距）。"""
    con = get_connection()
    sql = "SELECT * FROM v_exception_list WHERE order_cnt >= ?"
    params: list = [int(min_orders)]
    if priority:
        sql += " AND priority LIKE ?"
        params.append(f"{priority}%")
    if dimension_type:
        sql += " AND dimension_type = ?"
        params.append(dimension_type)
    sql += " ORDER BY excess_late_orders DESC LIMIT ?"
    params.append(int(limit))
    df = con.execute(sql, params).df()
    for col in ("dimension_value", "dimension_type", "parent_value"):
        if col in df.columns:
            df[col] = df[col].astype(str).str.strip().str.replace(r"\s+", " ", regex=True)
    return {
        "data": df.to_dict("records"),
        "priority_filter": priority,
        "dimension_type": dimension_type,
        "scope": "异常口径见 priority 字段；P1=延迟率高于基准≥5pp 且订单量≥1000",
        "source": "v_exception_list",
    }


def latest_complete_quarter() -> str:
    """数据末尾可能有不满 3 个月的季度，这里返回最近一个「完整」季度。"""
    con = get_connection()
    return con.execute("""
        SELECT order_quarter
        FROM v_fulfillment_orders
        GROUP BY 1
        HAVING COUNT(DISTINCT order_month) = 3
        ORDER BY 1 DESC
        LIMIT 1
    """).fetchone()[0]


def monthly_trend(filters: dict | None = None) -> dict:
    """月度趋势（延迟率、订单量、平均配送天数）。"""
    where, params = _where(filters)
    con = get_connection()
    sql = f"""
        SELECT order_month,
               COUNT(*) AS order_cnt,
               ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
               ROUND(AVG(days_real), 2) AS avg_days_real
        FROM v_fulfillment_orders
        {where}
        GROUP BY 1 ORDER BY 1
    """
    df = con.execute(sql, params).df()
    if df.empty:
        return {"data": [], "scope": SCOPE_NOTE, "source": "v_monthly_fulfillment"}
    return {
        "data": df.to_dict("records"),
        "months": len(df),
        "late_rate_min": float(df["late_rate_pct"].min()),
        "late_rate_max": float(df["late_rate_pct"].max()),
        "scope": SCOPE_NOTE,
        "source": "v_fulfillment_orders grouped by order_month",
    }


def promise_vs_actual() -> dict:
    """承诺时效 × 实际配送天数 的分布（结构性错配的直接证据）。"""
    con = get_connection()
    df = con.execute("""
        SELECT days_scheduled, days_real, COUNT(*) AS orders
        FROM v_fulfillment_orders GROUP BY 1, 2 ORDER BY 1, 2
    """).df()
    by_mode = con.execute("""
        SELECT shipping_mode,
               ROUND(AVG(days_scheduled), 2) AS avg_promised,
               ROUND(AVG(days_real), 2)      AS avg_actual,
               ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
               COUNT(*) AS order_cnt
        FROM v_fulfillment_orders GROUP BY 1 ORDER BY late_rate_pct DESC
    """).df()
    return {
        "data": df.to_dict("records"),
        "by_shipping_mode": by_mode.to_dict("records"),
        "scope": SCOPE_NOTE,
        "source": "v_fulfillment_orders",
    }


def cancellation_summary(dimension: str = "market") -> dict:
    """取消/欺诈类订单占比（分母为全量订单，注意与延迟率分母不同）。"""
    if dimension not in {"market", "shipping_mode", "order_region", "order_status"}:
        raise ValueError("取消率仅支持 market / shipping_mode / order_region / order_status")
    con = get_connection()
    df = con.execute(f"""
        SELECT {dimension} AS dim_value,
               COUNT(*) AS total_orders,
               SUM(is_cancelled) AS cancelled_orders,
               ROUND(SUM(is_cancelled) * 100.0 / COUNT(*), 2) AS cancel_rate_pct
        FROM orders GROUP BY 1 ORDER BY cancel_rate_pct DESC
    """).df()
    return {
        "data": df.to_dict("records"),
        "metric_note": "取消率 = 取消或疑似欺诈订单 / 全部订单（分母含取消，与延迟率口径不同）",
        "dimension": dimension,
        "source": "orders",
    }


def scenarios() -> dict:
    """情景模拟结果（只读，不参与任何「已实现改善」表述）。"""
    path = settings.TABLE_DIR / "04_scenarios.csv"
    if not path.exists():
        return {"data": [], "note": "情景结果尚未生成，请先运行 python -m src.scenario_analysis"}
    df = pd.read_csv(path)
    return {
        "data": df.to_dict("records"),
        "note": "情景值为算术推演，前提见 assumption 字段，不代表真实业务改善",
        "source": "outputs/tables/04_scenarios.csv",
    }


TOOL_REGISTRY = {
    "overall_kpi": overall_kpi,
    "metric_by_dimension": metric_by_dimension,
    "compare_dimension": compare_dimension,
    "exception_list": exception_list,
    "monthly_trend": monthly_trend,
    "promise_vs_actual": promise_vs_actual,
    "cancellation_summary": cancellation_summary,
    "scenarios": scenarios,
}


def call_tool(name: str, **kwargs) -> dict:
    """统一的工具调用入口（供 AI 模块与测试使用）。"""
    if name not in TOOL_REGISTRY:
        raise ValueError(f"未注册的工具：{name}")
    return TOOL_REGISTRY[name](**kwargs)


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    demo = call_tool("metric_by_dimension", metric="late_rate", dimension="shipping_mode")
    print(f"[{demo['metric_label']} by {demo['dimension_label']}] 口径：{demo['metric_note']}")
    print(pd.DataFrame(demo["data"]).to_string(index=False))
