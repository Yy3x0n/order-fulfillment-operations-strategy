"""订单级重构与清洗。

核心问题：原始文件是「订单商品明细」粒度，而履约指标必须按「订单」粒度计算。
本模块负责：

1. 把明细聚合为订单级表（列名统一 snake_case，便于 SQL 审计）；
2. 订单级字段若在同一 Order Id 内冲突，**统计冲突数量并按显式规则取值**，
   不使用 first() 静默覆盖；
3. 明确「有效履约订单」准入规则，杜绝把取消/欺诈订单混入分母；
4. 派生延迟标记，保留可追溯到源字段的中间列。

经阶段 1 核验的两个字段陷阱（详见 docs/data_quality_rules.md）：
- `Order Profit Per Order` / `Benefit per order` 字段名看似订单级，实际随明细行变化，
  必须按订单求和，不能取一条；两者为同一列的重复；
- `Sales per customer` 既不等于订单金额也不等于客户累计额，无法用于聚合，已排除。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings  # noqa: E402
from src.data_loader import load_raw, parse_dates  # noqa: E402

# 订单级字段映射：源字段 -> (目标列名, 聚合方式)
# mode = 同一订单内应唯一，冲突时取众数并登记；sum = 字段实为行级，需按订单求和
ORDER_FIELD_SPEC: dict[str, tuple[str, str]] = {
    "order date (DateOrders)": ("order_date", "mode"),
    "Shipping Mode": ("shipping_mode", "mode"),
    "Delivery Status": ("delivery_status", "mode"),
    "Order Status": ("order_status", "mode"),
    "Market": ("market", "mode"),
    "Order Region": ("order_region", "mode"),
    "Order Country": ("order_country", "mode"),
    "Order State": ("order_state", "mode"),
    "Customer Id": ("customer_id", "mode"),
    "Customer Segment": ("customer_segment", "mode"),
    "Late_delivery_risk": ("late_delivery_risk", "mode"),
    "Type": ("payment_type", "mode"),
    "Days for shipping (real)": ("days_real", "mode"),
    "Days for shipment (scheduled)": ("days_scheduled", "mode"),
    # 行级金额字段：必须求和
    "Sales": ("gross_sales_sum", "sum"),
    "Order Item Total": ("net_sales_sum", "sum"),
    "Order Item Discount": ("discount_sum", "sum"),
    "Order Profit Per Order": ("profit_sum", "sum"),
}

CANCEL_STATUSES = ["CANCELED", "SUSPECTED_FRAUD"]


def _resolve_mode(series: pd.Series):
    """同一订单内字段冲突时的取值规则：取出现次数最多的值；并列时取字典序最小。

    确定性优于 first()，且冲突订单会被单独登记，便于业务复核。
    """
    vc = series.value_counts(dropna=False)
    top = vc[vc == vc.max()].index.tolist()
    try:
        top = sorted(top, key=lambda x: str(x))
    except Exception:  # noqa: BLE001
        pass
    return top[0]


def build_order_table(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (订单级表, 字段冲突登记表)。"""
    conflict_rows: list[dict] = []
    agg: dict[str, tuple] = {
        "line_count": ("Order Item Id", "nunique"),
        "item_quantity": ("Order Item Quantity", "sum"),
    }

    for src, (target, how) in ORDER_FIELD_SPEC.items():
        if src not in df.columns:
            continue
        if how == "mode":
            nun = df.groupby("Order Id", observed=True)[src].nunique(dropna=False)
            n_conflict = int((nun > 1).sum())
            if n_conflict:
                conflict_rows.append(
                    {
                        "column": src,
                        "target": target,
                        "orders_in_conflict": n_conflict,
                        "conflict_rate": round(n_conflict / df["Order Id"].nunique(), 6),
                        "resolution": "取众数（并列取最小）",
                    }
                )
            agg[target] = (src, _resolve_mode)
        else:
            agg[target] = (src, "sum")

    orders = df.groupby("Order Id", observed=True).agg(**agg).reset_index()
    orders = orders.rename(columns={"Order Id": "order_id"})

    # ---------- 品类：一个订单可跨品类，取明细行数最多的主导品类，并记录跨品类数量 ----------
    if "Category Name" in df.columns:
        cat = (
            df.groupby(["Order Id", "Category Name"], observed=True)
            .size()
            .reset_index(name="n")
            .sort_values(["Order Id", "n", "Category Name"], ascending=[True, False, True])
            .drop_duplicates("Order Id")
            .rename(columns={"Order Id": "order_id", "Category Name": "category_name"})
        )
        orders = orders.merge(cat[["order_id", "category_name"]], on="order_id", how="left")
        orders["category_count"] = (
            orders["order_id"]
            .map(df.groupby("Order Id", observed=True)["Category Name"].nunique())
            .fillna(0)
            .astype(int)
        )

    if "Department Name" in df.columns:
        dept = (
            df.groupby("Order Id", observed=True)["Department Name"]
            .agg(_resolve_mode)
            .rename("department_name")
            .reset_index()
            .rename(columns={"Order Id": "order_id"})
        )
        orders = orders.merge(dept, on="order_id", how="left")

    # ---------- 派生履约字段 ----------
    orders["days_real"] = pd.to_numeric(orders["days_real"], errors="coerce")
    orders["days_scheduled"] = pd.to_numeric(orders["days_scheduled"], errors="coerce")
    orders["late_days"] = (orders["days_real"] - orders["days_scheduled"]).clip(lower=0)
    orders["is_late"] = (orders["days_real"] > orders["days_scheduled"]).astype(int)
    orders["is_advance"] = (orders["days_real"] < orders["days_scheduled"]).astype(int)
    orders["late_band"] = pd.cut(
        orders["late_days"],
        bins=[-0.1, 0, 2, 100],
        labels=["准时或提前", "延迟1-2天", "延迟3天及以上"],
    ).astype(str)

    # 取消类：配送状态为 Shipping canceled（对应 Order Status 的 CANCELED / SUSPECTED_FRAUD）
    orders["is_cancelled"] = (
        orders["delivery_status"].eq("Shipping canceled")
        | orders["order_status"].isin(CANCEL_STATUSES)
    ).astype(int)
    orders["is_delivered"] = (
        orders["delivery_status"].isin(settings.DELIVERED_DELIVERY_STATUS) & (orders["is_cancelled"] == 0)
    ).astype(int)
    # 有效履约 = 已产生配送结果且未取消，才进入延迟率/准时率分母
    orders["is_valid_fulfillment"] = orders["is_delivered"]

    ts = pd.to_datetime(orders["order_date"])
    orders["order_month"] = ts.dt.to_period("M").astype(str)
    orders["order_quarter"] = ts.dt.to_period("Q").astype(str)
    orders["order_year"] = ts.dt.year

    return orders, pd.DataFrame(conflict_rows)


def clean_line_items(df: pd.DataFrame) -> pd.DataFrame:
    """明细层清洗：统一命名，保留可复核的金额字段。"""
    rename = {
        "Order Id": "order_id",
        "Order Item Id": "order_item_id",
        "Order Item Quantity": "quantity",
        "Sales": "gross_sales",           # 单价×数量（折前）
        "Order Item Total": "net_sales",  # 折后金额
        "Order Item Discount": "discount",
        "Order Item Discount Rate": "discount_rate",
        "Order Item Profit Ratio": "profit_ratio",
        "Order Profit Per Order": "profit",  # 实为行级利润
        "Category Name": "category_name",
        "Department Name": "department_name",
        "Product Name": "product_name",
        "Product Card Id": "product_card_id",
        "Product Price": "product_price",
        "Shipping Mode": "shipping_mode",
        "Market": "market",
        "Order Region": "order_region",
        "Order Country": "order_country",
        "Order Status": "order_status",
        "Delivery Status": "delivery_status",
        "Days for shipping (real)": "days_real",
        "Days for shipment (scheduled)": "days_scheduled",
        "order date (DateOrders)": "order_date",
    }
    cols = [c for c in rename if c in df.columns]
    return df[cols].rename(columns=rename)


def build_clean_frames() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """一站式构建：明细表、订单表、冲突登记表。"""
    raw = load_raw()
    df, _ = parse_dates(raw)
    orders, conflicts = build_order_table(df)
    items = clean_line_items(df)
    return items, orders, conflicts


def assert_invariants(orders: pd.DataFrame) -> None:
    """对订单级表做硬性校验，任何一条不通过都说明口径被破坏。"""
    assert orders["order_id"].is_unique, "订单表存在重复 order_id"
    assert orders.loc[orders["is_cancelled"] == 1, "is_valid_fulfillment"].eq(0).all(), "取消订单被计入了履约分母"
    assert set(orders["is_late"].unique()) <= {0, 1}, "延迟标记取值异常"
    assert (orders["days_real"] >= 0).all(), "存在负的实际配送天数"
    assert orders["days_scheduled"].notna().all(), "计划配送天数缺失"
    print(f"[校验通过] 订单表 {len(orders):,} 行，order_id 唯一，取消订单未进入履约分母")


if __name__ == "__main__":
    items, orders, conflicts = build_clean_frames()
    print(f"明细表：{len(items):,} 行；订单表：{len(orders):,} 行")
    print(f"字段冲突：{len(conflicts)} 个")
    if not conflicts.empty:
        print(conflicts.to_string(index=False))
    assert_invariants(orders)
    print(orders["delivery_status"].value_counts().to_string())
    print(f"有效履约订单 {int(orders['is_valid_fulfillment'].sum()):,} / 总订单 {len(orders):,}")
