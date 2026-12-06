"""核心指标计算与 SQL / Python 双路复核。

为什么要有两条路径：
- SQL（v_kpi_overall）是看板与 AI 的取数来源，口径集中、可审计；
- Python（本文件的 compute_kpi_python）用完全独立的方式重算，
  两路结果必须一致，否则说明某一侧口径被改错。

任何指标口径调整，必须同时改 sql/03_kpi_calculation.sql 与 sql/02_order_level_views.sql。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings  # noqa: E402
from src.database import get_connection  # noqa: E402

KPI_DISPLAY = {
    "total_orders": ("订单总量", "单"),
    "valid_orders": ("有效履约订单量", "单"),
    "cancelled_orders": ("取消订单量", "单"),
    "cancel_rate_pct": ("取消率", "%"),
    "late_orders": ("延迟订单量", "单"),
    "late_rate_pct": ("延迟率", "%"),
    "on_time_rate_pct": ("准时履约率", "%"),
    "avg_days_real": ("平均实际配送天数", "天"),
    "avg_days_scheduled": ("平均承诺配送天数", "天"),
    "avg_late_days_when_late": ("平均超时天数（延迟订单）", "天"),
    "net_sales": ("净销售额", "元"),
    "profit": ("利润", "元"),
    "profit_margin_pct": ("利润率", "%"),
}


def load_kpi() -> dict:
    """从 SQL 视图读取整体 KPI。"""
    con = get_connection()
    row = con.execute("SELECT * FROM v_kpi_overall").df().iloc[0]
    return {k: (None if pd.isna(v) else v) for k, v in row.items()}


def compute_kpi_python() -> dict:
    """独立于 SQL 的复核实现：直接读 parquet，用 pandas 重算。"""
    orders = pd.read_parquet(settings.PROCESSED_DIR / "orders.parquet")
    total = len(orders)
    valid = orders[orders["is_valid_fulfillment"] == 1]
    cancelled = int(orders["is_cancelled"].sum())
    late = int(valid["is_late"].sum())
    late_only = valid[valid["is_late"] == 1]
    return {
        "total_orders": total,
        "valid_orders": int(len(valid)),
        "cancelled_orders": cancelled,
        "cancel_rate_pct": round(cancelled * 100 / total, 2),
        "late_orders": late,
        "late_rate_pct": round(late * 100 / len(valid), 2),
        "on_time_rate_pct": round((len(valid) - late) * 100 / len(valid), 2),
        "avg_days_real": round(float(valid["days_real"].mean()), 3),
        "avg_days_scheduled": round(float(valid["days_scheduled"].mean()), 3),
        "avg_late_days_when_late": round(float(late_only["late_days"].mean()), 3),
    }


KPI_COMPARE_KEYS = [
    "total_orders", "valid_orders", "cancelled_orders", "cancel_rate_pct",
    "late_orders", "late_rate_pct", "on_time_rate_pct",
    "avg_days_real", "avg_days_scheduled", "avg_late_days_when_late",
]


def compare_sql_vs_python(tolerance: float = 0.01) -> pd.DataFrame:
    """对比两路结果，返回差异表；任一关键指标超差即抛错。"""
    sql = load_kpi()
    py = compute_kpi_python()
    rows = []
    for k in KPI_COMPARE_KEYS:
        a, b = sql.get(k), py.get(k)
        diff = abs(float(a) - float(b)) if a is not None and b is not None else None
        rows.append({"metric": k, "sql": a, "python": b, "abs_diff": diff,
                     "pass": diff is not None and diff <= tolerance})
    result = pd.DataFrame(rows)
    if not result["pass"].all():
        bad = result[~result["pass"]]
        raise AssertionError(f"SQL 与 Python 指标不一致：\n{bad.to_string(index=False)}")
    return result


def kpi_by(dimension: str, source: str = "v_fulfillment_orders", min_orders: int = 0) -> pd.DataFrame:
    """按单一维度聚合履约指标，口径与整体 KPI 完全一致（分母只含有效履约订单）。"""
    allowed = {"market", "order_region", "shipping_mode", "category_name",
               "department_name", "customer_segment", "order_month", "order_quarter", "order_year"}
    if dimension not in allowed:
        raise ValueError(f"不支持的维度：{dimension}")
    con = get_connection()
    df = con.execute(
        f"""
        SELECT
            {dimension} AS dim_value,
            COUNT(*)                                              AS order_cnt,
            SUM(is_late)                                          AS late_orders,
            ROUND(SUM(is_late) * 100.0 / COUNT(*), 2)             AS late_rate_pct,
            ROUND((COUNT(*) - SUM(is_late)) * 100.0 / COUNT(*), 2) AS on_time_rate_pct,
            ROUND(AVG(days_real), 2)                              AS avg_days_real,
            ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days,
            ROUND(SUM(net_sales_sum), 0)                          AS net_sales
        FROM {source}
        GROUP BY 1
        HAVING COUNT(*) >= {int(min_orders)}
        ORDER BY order_cnt DESC
        """
    ).df()
    return df


def dimension_summary() -> pd.DataFrame:
    """各维度「延迟率极差」——用于判断某个维度是否真的有区分度。"""
    rows = []
    for dim in ["market", "order_region", "shipping_mode", "category_name", "order_month"]:
        df = kpi_by(dim)
        if df.empty:
            continue
        rates = df["late_rate_pct"]
        rows.append({
            "dimension": dim,
            "groups": len(df),
            "min_rate": round(rates.min(), 2),
            "max_rate": round(rates.max(), 2),
            "spread_pp": round(rates.max() - rates.min(), 2),
            "median_rate": round(rates.median(), 2),
        })
    return pd.DataFrame(rows).sort_values("spread_pp", ascending=False)


def monthly_series() -> pd.DataFrame:
    con = get_connection()
    return con.execute("SELECT * FROM v_monthly_fulfillment ORDER BY order_month").df()


if __name__ == "__main__":
    print("[SQL] 整体 KPI")
    for k, v in load_kpi().items():
        label = KPI_DISPLAY.get(k, (k, ""))[0]
        print(f"  {label:<20} {v}")
    print("\n[双路复核]")
    print(compare_sql_vs_python().to_string(index=False))
    print("\n[维度区分度] 延迟率极差")
    print(dimension_summary().to_string(index=False))


# ---------------- 带筛选条件的口径（看板与 AI 共用）----------------
FILTERABLE = {"order_month", "market", "shipping_mode", "category_name", "order_quarter", "order_year"}


def build_where(filters: dict | None, table: str = "v_fulfillment_orders") -> tuple[str, list, str]:
    """构造 WHERE 子句；返回 (where_sql, params, 人类可读的筛选描述)。"""
    if not filters:
        return "", [], "未筛选（全量有效履约订单）"
    clauses, params, desc = [], [], []
    for key, value in filters.items():
        if key not in FILTERABLE:
            raise ValueError(f"不支持筛选的字段：{key}")
        if isinstance(value, (list, tuple)):
            if not value:
                continue
            clauses.append(f"{key} IN ({','.join(['?'] * len(value))})")
            params.extend(value)
            desc.append(f"{key} ∈ {list(value)}")
        else:
            clauses.append(f"{key} = ?")
            params.append(value)
            desc.append(f"{key} = {value}")
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), params, "；".join(desc)


def kpi_filtered(filters: dict | None) -> dict:
    """按筛选条件重算整体 KPI（与 v_kpi_overall 同口径，仅范围不同）。"""
    con = get_connection()
    where, params, desc = build_where(filters)
    row = con.execute(f"""
        SELECT
            COUNT(*)                                              AS valid_orders,
            SUM(is_late)                                          AS late_orders,
            ROUND(SUM(is_late) * 100.0 / COUNT(*), 2)             AS late_rate_pct,
            ROUND((COUNT(*) - SUM(is_late)) * 100.0 / COUNT(*), 2) AS on_time_rate_pct,
            ROUND(AVG(days_real), 3)                              AS avg_days_real,
            ROUND(AVG(days_scheduled), 3)                         AS avg_days_scheduled,
            ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 3) AS avg_late_days,
            ROUND(SUM(net_sales_sum), 2)                          AS net_sales
        FROM v_fulfillment_orders {where}
    """, params).df().iloc[0].to_dict()
    row = {k: (None if pd.isna(v) else v) for k, v in row.items()}
    row["scope_desc"] = desc
    # 取消率的分母是全量订单，与延迟率不同，单独查询以免混用
    # 注意：FILTERABLE 中的字段在 orders 表里同样存在，可复用同一 WHERE 子句
    total_orders, cancelled = con.execute(
        f"SELECT COUNT(*), SUM(is_cancelled) FROM orders {where}", params
    ).fetchone()
    row["total_orders"] = int(total_orders or 0)
    row["cancelled_orders"] = int(cancelled or 0)
    row["cancel_rate_pct"] = (
        round(row["cancelled_orders"] * 100 / row["total_orders"], 2) if row["total_orders"] else None
    )
    return row


def kpi_by_filtered(dimension: str, filters: dict | None, limit: int | None = None) -> pd.DataFrame:
    con = get_connection()
    where, params, _ = build_where(filters)
    lim = f" LIMIT {int(limit)}" if limit else ""
    return con.execute(f"""
        SELECT {dimension} AS dim_value,
               COUNT(*) AS order_cnt,
               SUM(is_late) AS late_orders,
               ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
               ROUND(AVG(days_real), 2) AS avg_days_real,
               ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days,
               ROUND(SUM(net_sales_sum), 0) AS net_sales
        FROM v_fulfillment_orders {where}
        GROUP BY 1 ORDER BY order_cnt DESC{lim}
    """, params).df()


def monthly_filtered(filters: dict | None) -> pd.DataFrame:
    con = get_connection()
    where, params, _ = build_where(filters)
    return con.execute(f"""
        SELECT order_month,
               COUNT(*) AS order_cnt,
               ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
               ROUND(AVG(days_real), 2) AS avg_days_real
        FROM v_fulfillment_orders {where}
        GROUP BY 1 ORDER BY 1
    """, params).df()
