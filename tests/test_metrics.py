"""阶段 2 验收：SQL 与 Python 双路一致、分母规则、指标恒等式。

核心思想：同一指标由两条独立路径计算，任何一条被改错都会在这里暴露。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.database import get_connection  # noqa: E402
from src.metrics import (  # noqa: E402
    compare_sql_vs_python,
    compute_kpi_python,
    kpi_by_filtered,
    kpi_filtered,
    load_kpi,
)


@pytest.fixture(scope="module")
def kpi():
    return load_kpi()


def test_sql_matches_python():
    result = compare_sql_vs_python(tolerance=0.01)
    assert result["pass"].all(), f"SQL 与 Python 结果不一致：\n{result[~result['pass']]}"


def test_core_kpi_values(kpi):
    """锁定关键数值，防止口径被无意改动。"""
    assert kpi["total_orders"] == 65_752
    assert kpi["valid_orders"] == 62_897
    assert kpi["cancelled_orders"] == 2_855
    assert kpi["late_orders"] == 36_048
    assert abs(kpi["late_rate_pct"] - 57.31) < 0.01
    assert kpi["cancel_rate_pct"] == 4.34


def test_late_plus_ontime_equals_valid(kpi):
    """延迟率 + 准时履约率 必须等于 100%。"""
    assert abs(kpi["late_rate_pct"] + kpi["on_time_rate_pct"] - 100) < 0.02


def test_denominator_excludes_cancelled():
    """把取消订单算进分母会低估延迟率，这里验证两条路径的分母差异真实存在。"""
    py = compute_kpi_python()
    wrong_rate = py["late_orders"] / py["total_orders"] * 100
    assert abs(wrong_rate - py["late_rate_pct"]) > 1.0
    assert py["late_rate_pct"] > wrong_rate


def test_shipping_mode_rates():
    """运输方式的延迟率必须复现结构性问题。"""
    df = kpi_by_filtered("shipping_mode", None).set_index("dim_value")
    assert df.loc["First Class", "late_rate_pct"] == 100.0
    assert abs(df.loc["Second Class", "late_rate_pct"] - 79.99) < 0.01
    assert df.loc["First Class", "order_cnt"] == 9_602


def test_dimension_spread_order():
    """维度区分度排序：运输方式 >> 区域 > 市场。"""
    from src.metrics import dimension_summary

    s = dimension_summary().set_index("dimension")
    assert s.loc["shipping_mode", "spread_pp"] > 50
    assert s.loc["market", "spread_pp"] < 2


def test_filtered_kpi_consistency():
    """筛选后的总订单数应等于各组合相加。"""
    a = kpi_filtered({"shipping_mode": "First Class"})
    b = kpi_filtered({"shipping_mode": "Second Class"})
    both = kpi_filtered({"shipping_mode": ["First Class", "Second Class"]})
    assert a["valid_orders"] + b["valid_orders"] == both["valid_orders"]
    assert a["late_orders"] + b["late_orders"] == both["late_orders"]


def test_exception_priority_rule():
    """P1 必须同时满足：延迟率高于基准≥5pp 且订单量≥1000。"""
    con = get_connection()
    df = con.execute("SELECT * FROM v_exception_list WHERE priority LIKE 'P1%'").df()
    assert len(df) == 10
    assert (df["gap_pp"] >= 5).all()
    assert (df["order_cnt"] >= 1000).all()
    assert df["late_rate_pct"].max() == 100.0


def test_no_p1_in_region_dimension():
    """区域维度不应出现 P1 —— 这是本项目的核心否定结论。"""
    con = get_connection()
    n = con.execute("""
        SELECT COUNT(*) FROM v_exception_list
        WHERE dimension_type = '市场-区域' AND priority LIKE 'P1%'
    """).fetchone()[0]
    assert n == 0


def test_scenario_totals():
    """情景模拟的延迟订单减少量必须与删除量一致。"""
    df = pd.read_csv(Path(ROOT) / "outputs" / "tables" / "04_scenarios.csv")
    assert len(df) == 3
    for _, r in df.iterrows():
        assert r["late_orders_before"] - r["late_orders_after"] == -r["late_orders_delta"]
        assert r["late_rate_after"] < r["late_rate_before"]
