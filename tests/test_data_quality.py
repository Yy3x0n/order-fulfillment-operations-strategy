"""阶段 1 验收：数据规模、粒度、隐私与口径一致性。

这些测试直接读本地 parquet（由 `python -m src.database` 生成），
因此既能验证代码，也能验证数据本身没被改坏。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import settings  # noqa: E402
from src.data_cleaning import build_clean_frames  # noqa: E402


@pytest.fixture(scope="module")
def frames():
    items = pd.read_parquet(settings.PROCESSED_DIR / "order_items.parquet")
    orders = pd.read_parquet(settings.PROCESSED_DIR / "orders.parquet")
    return items, orders


def test_row_and_order_counts(frames):
    items, orders = frames
    assert len(items) == 180_519, "明细行数与源文件不一致"
    assert orders["order_id"].nunique() == 65_752, "订单数不一致"
    assert len(orders) == 65_752


def test_pii_columns_removed(frames):
    items, orders = frames
    for col in ["Customer Email", "Customer Password", "Customer Street", "Customer Zipcode"]:
        assert col not in items.columns
        assert col not in orders.columns
    assert "customer_email" not in orders.columns


def test_order_grain_unique(frames):
    _, orders = frames
    assert orders["order_id"].is_unique
    assert orders["line_count"].sum() == 180_519


def test_cancelled_orders_excluded_from_fulfillment(frames):
    _, orders = frames
    cancelled = orders[orders["is_cancelled"] == 1]
    assert len(cancelled) == 2_855
    assert (cancelled["is_valid_fulfillment"] == 0).all()
    assert orders["is_valid_fulfillment"].sum() == 62_897


def test_late_flag_matches_delivery_status(frames):
    """在已配送订单上，天数口径必须与 Delivery Status 完全一致。"""
    _, orders = frames
    v = orders[orders["is_valid_fulfillment"] == 1]
    expect = (v["delivery_status"].isin(["Late delivery"])).astype(int)
    assert (expect == v["is_late"]).all()


def test_days_non_negative(frames):
    _, orders = frames
    assert (orders["days_real"] >= 0).all()
    assert (orders["days_scheduled"] >= 0).all()
    assert orders["days_real"].max() == 6
    assert orders["days_scheduled"].max() == 4


def test_no_order_level_conflicts(frames):
    """订单级字段在同一 Order Id 内应当唯一；若出现冲突，说明聚合规则失效。"""
    items, _ = frames
    for col in ["shipping_mode", "delivery_status", "order_status", "market", "days_real"]:
        conflicts = items.groupby("order_id", observed=True)[col].nunique()
        assert (conflicts <= 1).all(), f"{col} 存在订单内冲突"


def test_date_range(frames):
    _, orders = frames
    ts = pd.to_datetime(orders["order_date"])
    assert str(ts.min().date()) == "2015-01-01"
    assert str(ts.max().date()) == "2018-01-31"
    assert ts.dt.to_period("M").nunique() == 37


def test_profit_is_line_level_and_summed(frames):
    """利润字段为行级，订单利润应等于明细求和，而不是取一条。"""
    items, orders = frames
    summed = items.groupby("order_id", observed=True)["profit"].sum()
    merged = orders.set_index("order_id")["profit_sum"]
    assert (summed.round(2) == merged.round(2)).all()


def test_rebuild_matches_persisted(frames):
    """从原始 CSV 重建一次，核心统计量必须与已落盘结果一致（验证清洗规则确定性）。"""
    _, orders = frames
    _, rebuilt, _ = build_clean_frames()
    assert rebuilt["is_late"].sum() == orders["is_late"].sum()
    assert round(rebuilt["profit_sum"].sum(), 2) == round(orders["profit_sum"].sum(), 2)
    assert len(rebuilt) == len(orders)
