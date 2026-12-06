"""情景模拟：把「如果……会怎样」算清楚，并标明这只是算术推演。

三条铁律（写在代码里，也写在报告里）：
1. 情景值不是预测值，更不是已实现的业务改善；
2. 每个情景必须写明假设，假设不成立则结果不成立；
3. 只做订单量与延迟率的重分配计算，不涉及因果推断。

本模块提供 3 个可解释情景：
    S1 承诺时效校准：把 First/Second Class 的承诺天数调到与其实际配送中位数一致
    S2 实际配送提速 1 天：承诺不变，实际配送天数整体缩短 1 天（配送能力改善的乐观边界）
    S3 P1 组合回到基准：8 个 P1 组合的延迟率各自回落到全期基准
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings  # noqa: E402
from src.database import get_connection  # noqa: E402
from src.metrics import load_kpi  # noqa: E402


def _orders() -> pd.DataFrame:
    return pd.read_parquet(settings.PROCESSED_DIR / "orders.parquet")


def _rate(late: float, total: float) -> float:
    return round(late * 100 / total, 2) if total else 0.0


def s1_promise_calibration() -> dict:
    """S1：承诺天数上调到该类实际配送天数的中位数。"""
    df = _orders()
    v = df[df["is_valid_fulfillment"] == 1]
    affected = v[v["shipping_mode"].isin(["First Class", "Second Class"])]
    med = affected.groupby("shipping_mode")["days_real"].median().to_dict()
    # 假设：配送能力不变，仅承诺天数改为实际中位数 → 该类订单实际=承诺，延迟归零
    removed = int(affected["is_late"].sum())
    base = load_kpi()
    new_late = int(base["late_orders"]) - removed
    return {
        "scenario": "S1 承诺时效校准",
        "assumption": (
            "把 First Class / Second Class 的承诺天数改为其实际配送天数的中位数"
            f"（First Class {int(med.get('First Class', 0))} 天、Second Class {int(med.get('Second Class', 0))} 天），"
            "并假设实际配送时长分布不变；该口径下这两类订单不再判定为延迟"
        ),
        "affected_orders": int(len(affected)),
        "late_orders_before": int(base["late_orders"]),
        "late_orders_after": new_late,
        "late_rate_before": float(base["late_rate_pct"]),
        "late_rate_after": _rate(new_late, float(base["valid_orders"])),
        "late_orders_delta": -removed,
        "side_effect": "承诺时效对外变长 1–2 天，属「降低指标」而非「改善体验」，需业务权衡",
    }


def s2_speedup_one_day() -> dict:
    """S2：实际配送天数整体 −1 天（下限 0），承诺不变。"""
    df = _orders()
    v = df[df["is_valid_fulfillment"] == 1].copy()
    base = load_kpi()
    sim_real = (v["days_real"] - 1).clip(lower=0)
    new_late = int((sim_real > v["days_scheduled"]).sum())
    return {
        "scenario": "S2 实际配送提速 1 天",
        "assumption": "所有有效履约订单的实际配送天数缩短 1 天（下限 0 天），承诺时效与订单结构不变",
        "affected_orders": int(len(v)),
        "late_orders_before": int(base["late_orders"]),
        "late_orders_after": new_late,
        "late_rate_before": float(base["late_rate_pct"]),
        "late_rate_after": _rate(new_late, float(base["valid_orders"])),
        "late_orders_delta": new_late - int(base["late_orders"]),
        "side_effect": "属于配送能力改善的乐观边界：全量订单同时提速 1 天在现实中难以一次达成",
    }


def s3_p1_to_baseline() -> dict:
    """S3：8 个 P1 组合的延迟率回落到全期基准。"""
    con = get_connection()
    p1 = con.execute("""
        SELECT dimension_type, dimension_value, order_cnt, late_orders, late_rate_pct,
               baseline_late_rate_pct, excess_late_orders
        FROM v_exception_list
        WHERE priority LIKE 'P1%' AND dimension_type = '市场×运输方式'
    """).df()
    base = load_kpi()
    removed = int(round(p1["excess_late_orders"].sum()))
    new_late = int(base["late_orders"]) - removed
    return {
        "scenario": "S3 P1 组合回落至基准",
        "assumption": (
            "8 个 P1（市场×运输方式）组合的延迟率各自从当前水平降至全期基准 57.31%，"
            "其余分组表现不变；减少量按超额延迟订单数加总"
        ),
        "affected_orders": int(p1["order_cnt"].sum()),
        "late_orders_before": int(base["late_orders"]),
        "late_orders_after": new_late,
        "late_rate_before": float(base["late_rate_pct"]),
        "late_rate_after": _rate(new_late, float(base["valid_orders"])),
        "late_orders_delta": -removed,
        "side_effect": "该情景等价于把运输方式的承诺时效结构性问题解决掉，落地难度高",
    }


def build_scenarios() -> pd.DataFrame:
    rows = [s1_promise_calibration(), s2_speedup_one_day(), s3_p1_to_baseline()]
    df = pd.DataFrame(rows)
    df["late_rate_change_pp"] = (df["late_rate_after"] - df["late_rate_before"]).round(2)
    return df


def write_tables() -> pd.DataFrame:
    df = build_scenarios()
    settings.TABLE_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(settings.TABLE_DIR / "04_scenarios.csv", index=False)
    return df


if __name__ == "__main__":
    pd.set_option("display.width", 240)
    pd.set_option("display.max_colwidth", 80)
    out = write_tables()
    print(out[["scenario", "affected_orders", "late_orders_before", "late_orders_after",
               "late_rate_before", "late_rate_after", "late_rate_change_pp", "late_orders_delta"]].to_string(index=False))
    print("\n假设与副作用：")
    for _, r in out.iterrows():
        print(f"- {r['scenario']}\n  假设：{r['assumption']}\n  副作用：{r['side_effect']}")
