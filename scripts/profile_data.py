"""阶段 1：数据概况与质量检查。

输出全部来自真实数据的计算结果，写入 outputs/tables/01_*.csv|json，
并在终端打印可直接粘贴进文档的 Markdown 摘要。

用法：
    .venv/bin/python scripts/profile_data.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import settings  # noqa: E402
from src.data_loader import column_roles, load_dict, load_raw, parse_dates  # noqa: E402

pd.set_option("display.width", 200)
pd.set_option("display.max_columns", 60)


def section(title: str) -> None:
    print(f"\n## {title}\n")


def main() -> None:
    settings.TABLE_DIR.mkdir(parents=True, exist_ok=True)

    # ---------- 1. 基础规模 ----------
    raw = load_raw()
    df, date_report = parse_dates(raw)

    summary: dict[str, object] = {}
    summary["rows"] = int(len(df))
    summary["columns_after_drop"] = int(df.shape[1])
    summary["columns_raw"] = int(df.shape[1] + len(settings.PII_COLUMNS) + len(settings.UNUSED_COLUMNS))
    summary["dropped_pii_columns"] = [c for c in settings.PII_COLUMNS if c in raw.columns or True]
    summary["fully_duplicated_rows"] = int(df.duplicated().sum())
    summary["unique_order_id"] = int(df["Order Id"].nunique())
    summary["unique_order_item_id"] = int(df["Order Item Id"].nunique())
    summary["unique_product_card_id"] = int(df["Product Card Id"].nunique())
    summary["unique_product_name"] = int(df["Product Name"].nunique())
    summary["unique_customer_id"] = int(df["Customer Id"].nunique())
    summary["rows_per_order_mean"] = round(len(df) / df["Order Id"].nunique(), 3)

    section("1. 数据规模")
    print(f"- 明细行数：{summary['rows']:,}")
    print(f"- 剔除隐私/无用字段后字段数：{summary['columns_after_drop']}"
          f"（原始 {summary['columns_raw']} 列，删除 {summary['columns_raw'] - summary['columns_after_drop']} 列）")
    print(f"- 完全重复行：{summary['fully_duplicated_rows']:,}")
    print(f"- 唯一 Order Id（订单数）：{summary['unique_order_id']:,}")
    print(f"- 唯一 Order Item Id（明细数）：{summary['unique_order_item_id']:,}")
    print(f"- 唯一商品数（Product Card Id）：{summary['unique_product_card_id']:,}")
    print(f"- 唯一客户数（Customer Id）：{summary['unique_customer_id']:,}")
    print(f"- 平均每订单明细行数：{summary['rows_per_order_mean']}")

    # ---------- 2. 日期解析 ----------
    section("2. 日期字段解析")
    print(date_report.to_string(index=False))
    summary["date_range"] = {
        row["column"]: {
            "min": str(row["min"]),
            "max": str(row["max"]),
            "parse_failed": int(row["parse_failed"]),
        }
        for _, row in date_report.iterrows()
    }

    # ---------- 3. 缺失率 ----------
    miss = (
        df.isna()
        .mean()
        .sort_values(ascending=False)
        .rename("missing_rate")
        .reset_index()
        .rename(columns={"index": "column"})
    )
    miss.to_csv(settings.TABLE_DIR / "01_missing_rate.csv", index=False)
    section("3. 缺失率 Top 12")
    print(miss.head(12).to_string(index=False))
    summary["columns_with_missing"] = int((miss["missing_rate"] > 0).sum())

    # ---------- 4. 数值字段异常值 ----------
    num_cols = [
        "Days for shipping (real)",
        "Days for shipment (scheduled)",
        "Order Item Quantity",
        "Sales",
        "Order Item Total",
        "Benefit per order",
        "Order Profit Per Order",
        "Order Item Profit Ratio",
        "Order Item Discount Rate",
        "Product Price",
    ]
    rows = []
    for col in num_cols:
        if col not in df.columns:
            continue
        s = pd.to_numeric(df[col], errors="coerce")
        rows.append(
            {
                "column": col,
                "min": float(s.min()),
                "p01": float(s.quantile(0.01)),
                "median": float(s.median()),
                "p99": float(s.quantile(0.99)),
                "max": float(s.max()),
                "n_negative": int((s < 0).sum()),
                "n_zero": int((s == 0).sum()),
                "n_null": int(s.isna().sum()),
            }
        )
    num_report = pd.DataFrame(rows)
    num_report.to_csv(settings.TABLE_DIR / "01_numeric_outliers.csv", index=False)
    section("4. 数值字段分布与异常计数")
    print(num_report.to_string(index=False))

    # ---------- 5. 订单级字段一致性 ----------
    section("5. 同一 Order Id 下订单级字段是否唯一")
    conflict_rows = []
    for col in settings.ORDER_LEVEL_FIELDS:
        if col not in df.columns:
            continue
        g = df.groupby("Order Id", observed=True)[col].nunique(dropna=False)
        n_conflict = int((g > 1).sum())
        conflict_rows.append(
            {
                "column": col,
                "orders_with_multiple_values": n_conflict,
                "conflict_rate": round(n_conflict / summary["unique_order_id"], 6),
            }
        )
    conflict = pd.DataFrame(conflict_rows).sort_values("orders_with_multiple_values", ascending=False)
    conflict.to_csv(settings.TABLE_DIR / "01_order_field_conflicts.csv", index=False)
    print(conflict.to_string(index=False))
    summary["order_level_conflicts"] = conflict.to_dict(orient="records")

    # ---------- 6. 取值分布 ----------
    section("6. 关键分类字段取值分布")
    dist_rows = []
    for col in [
        "Type",
        "Order Status",
        "Delivery Status",
        "Shipping Mode",
        "Market",
        "Order Region",
        "Department Name",
        "Category Name",
        "Customer Segment",
        "Late_delivery_risk",
        "Product Status",
    ]:
        if col not in df.columns:
            continue
        vc = df[col].value_counts(dropna=False)
        for value, cnt in vc.items():
            dist_rows.append({"column": col, "value": str(value), "count": int(cnt), "share": round(cnt / len(df), 6)})
    dist = pd.DataFrame(dist_rows)
    dist.to_csv(settings.TABLE_DIR / "01_value_distributions.csv", index=False)
    for col in ["Order Status", "Delivery Status", "Shipping Mode", "Late_delivery_risk"]:
        sub = dist[dist["column"] == col]
        print(f"\n[{col}]")
        print(sub[["value", "count", "share"]].to_string(index=False))

    print(f"\n[Market]")
    print(dist[dist["column"] == "Market"][["value", "count", "share"]].to_string(index=False))
    print(f"\n[Category Name] 共 {dist[dist['column'] == 'Category Name'].shape[0]} 类，前 5：")
    print(dist[dist["column"] == "Category Name"].head(5)[["value", "count", "share"]].to_string(index=False))

    # ---------- 7. 状态字段交叉核对 ----------
    section("7. 天数口径 vs 源状态字段 交叉核对")
    check = df.copy()
    check["late_by_days"] = (check["Days for shipping (real)"] > check["Days for shipment (scheduled)"]).astype(int)
    cross = pd.crosstab(check["Delivery Status"], check["late_by_days"], margins=True, margins_name="合计")
    cross.to_csv(settings.TABLE_DIR / "01_status_crosscheck_delivery_status.csv")
    print("\n[Delivery Status × 按天数判定的延迟]")
    print(cross.to_string())

    cross_risk = pd.crosstab(check["Late_delivery_risk"], check["late_by_days"], margins=True, margins_name="合计")
    cross_risk.to_csv(settings.TABLE_DIR / "01_status_crosscheck_late_risk.csv")

    print("\n[Late_delivery_risk × 按天数判定的延迟]")
    print(cross_risk.to_string())

    status_x_delivery = pd.crosstab(
        df.drop_duplicates("Order Id")["Order Status"],
        df.drop_duplicates("Order Id")["Delivery Status"],
        margins=True,
        margins_name="合计",
    )
    status_x_delivery.to_csv(settings.TABLE_DIR / "01_orderstatus_x_deliverystatus.csv")
    print("\n[Order Status × Delivery Status（订单级）]")
    print(status_x_delivery.to_string())

    order_lvl = check.drop_duplicates("Order Id")
    agree = (order_lvl["late_by_days"] == order_lvl["Late_delivery_risk"]).mean()
    print(f"\n订单级 Late_delivery_risk 与天数口径一致率：{agree:.6f}")
    summary["late_risk_vs_days_agreement"] = round(float(agree), 6)

    status_agree = (
        order_lvl["Delivery Status"].map({"Late delivery": 1, "Shipping on time": 0, "Advance shipping": 0})
        == order_lvl["late_by_days"]
    ).mean()
    print(f"订单级 Delivery Status 与天数口径一致率（仅已配送订单）："
          f"{order_lvl.loc[order_lvl['Delivery Status'].isin(['Late delivery','Shipping on time','Advance shipping']), 'Delivery Status'].map({'Late delivery':1,'Shipping on time':0,'Advance shipping':0}).eq(order_lvl['late_by_days']).mean():.6f}")
    summary["delivery_status_vs_days_agreement"] = round(float(status_agree), 6)

    # ---------- 8. 粒度差异 ----------
    section("8. 明细粒度 vs 订单粒度")
    per_order = df.groupby("Order Id", observed=True).size()
    grain = per_order.value_counts().sort_index().rename("orders").reset_index()
    grain.columns = ["order_item_lines", "orders"]
    grain["share"] = (grain["orders"] / grain["orders"].sum()).round(6)
    grain.to_csv(settings.TABLE_DIR / "01_grain.csv", index=False)
    print(grain.head(10).to_string(index=False))
    summary["order_lines_total"] = int(per_order.sum())
    summary["max_lines_in_one_order"] = int(per_order.max())

    # ---------- 8.1 金额字段粒度核验 ----------
    section("8.1 金额类字段的粒度核验（决定能否直接求和）")
    money = {}
    if {"Sales", "Order Item Total"}.issubset(df.columns):
        diff = (df["Sales"] - df["Order Item Total"]).abs()
        money["sales_equals_item_total_rate"] = float((diff < 1e-6).mean())
        print(f"- Sales == Order Item Total 的比例：{money['sales_equals_item_total_rate']:.6f}"
              f"（最大绝对差 {diff.max():.4f}）")
    if {"Sales per customer", "Sales"}.issubset(df.columns):
        s = df.groupby("Order Id", observed=True)["Sales"].sum()
        per = df.groupby("Order Id", observed=True)["Sales per customer"].first()
        rate = float(((s - per).abs() < 0.01).mean())
        money["sum_sales_equals_sales_per_customer_rate"] = rate
        print(f"- 订单内 sum(Sales) == Sales per customer 的比例：{rate:.6f}")
    for col in ["Order Profit Per Order", "Benefit per order"]:
        if col in df.columns:
            g = df.groupby("Order Id", observed=True)[col].nunique(dropna=False)
            single = float((g <= 1).mean())
            money[f"{col}_constant_within_order_rate"] = single
            print(f"- {col} 在订单内唯一（可直接取一条）的比例：{single:.6f}")
    if {"Order Profit Per Order", "Order Item Profit Ratio", "Sales"}.issubset(df.columns):
        approx = df.groupby("Order Id", observed=True).apply(
            lambda g: abs(g["Order Profit Per Order"].iloc[0] - (g["Sales"] * g["Order Item Profit Ratio"]).sum()),
            include_groups=False,
        )
        money["profit_per_order_equals_sum_ratio_median_absdiff"] = float(approx.median())
        print(f"- |Order Profit Per Order - Σ(Sales×利润率)| 的中位绝对差：{approx.median():.4f}"
              f"（中位订单利润 {df.groupby('Order Id', observed=True)['Order Profit Per Order'].first().median():.2f}）")
    summary["money_semantics"] = money

    # ---------- 9. 字段角色与字典 ----------
    roles = column_roles(df)
    roles.to_csv(settings.TABLE_DIR / "01_column_roles.csv", index=False)
    section("9. 官方字段说明表")
    try:
        d = load_dict()
        summary["dict_rows"] = int(len(d))
        summary["dict_columns"] = list(d.columns)
        print(f"字段说明表 {d.shape[0]} 行，列：{list(d.columns)}")
        print(d.head(5).to_string(index=False))
    except Exception as exc:  # noqa: BLE001
        print(f"字段说明读取失败：{exc}")

    # ---------- 写出汇总 ----------
    with open(settings.TABLE_DIR / "01_profile_summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2, default=str)
    print(f"\n汇总已写入 {settings.TABLE_DIR / '01_profile_summary.json'}")


if __name__ == "__main__":
    main()
