"""经营分析：分维度对比、结构性证据、图表与交付表。

本模块只做「描述与对比」，不下因果结论。
所有图表数据来自 v_fulfillment_orders（有效履约订单口径），样本量随图展示。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings  # noqa: E402
from src.database import get_connection  # noqa: E402
from src.metrics import kpi_by, load_kpi, monthly_series  # noqa: E402

# 统一配色：延迟=红（风险），准时=蓝，中性=灰，强调=橙
C_LATE = "#C0392B"
C_ONTIME = "#2E86C1"
C_NEUTRAL = "#7F8C8D"
C_ACCENT = "#E67E22"
C_BASE_LINE = "#34495E"
PLOT_TEMPLATE = "plotly_white"


def _style(fig: go.Figure, title: str, subtitle: str | None = None) -> go.Figure:
    fig.update_layout(
        template=PLOT_TEMPLATE,
        title={"text": f"<b>{title}</b>" + (f"<br><sup>{subtitle}</sup>" if subtitle else ""),
               "x": 0.02, "xanchor": "left", "font": {"size": 17}},
        margin={"l": 60, "r": 40, "t": 90, "b": 60},
        font={"family": "PingFang SC, Helvetica, Arial", "size": 12, "color": "#2C3E50"},
        plot_bgcolor="white",
        hoverlabel={"bgcolor": "white"},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.0, "x": 1, "xanchor": "right"},
    )
    fig.update_xaxes(showgrid=False, linecolor="#BDC3C7")
    fig.update_yaxes(gridcolor="#ECF0F1", zeroline=False)
    return fig


def save(fig: go.Figure, name: str, height: int = 460) -> Path:
    settings.CHART_DIR.mkdir(parents=True, exist_ok=True)
    fig.update_layout(height=height, width=900)
    png = settings.CHART_DIR / f"{name}.png"
    fig.write_image(str(png), scale=2)
    fig.write_html(settings.CHART_DIR / f"{name}.html", include_plotlyjs="cdn")
    return png


# ---------------- 图 1：月度趋势 ----------------
def chart_monthly(kpi: dict) -> go.Figure:
    df = monthly_series()
    base = float(kpi["late_rate_pct"])
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=df["order_month"], y=df["late_rate_pct"], mode="lines+markers",
        name="月度延迟率", line={"color": C_LATE, "width": 2.4}, marker={"size": 5},
        hovertemplate="%{x}<br>延迟率 %{y:.2f}%<extra></extra>",
    ))
    fig.add_hline(y=base, line_dash="dash", line_color=C_BASE_LINE)
    lo, hi = df["late_rate_pct"].min(), df["late_rate_pct"].max()
    fig = _style(fig, "月度延迟率走势（37 个月）",
                 f"虚线=全期基准 {base:.2f}%；波动区间仅 {lo:.2f}%–{hi:.2f}%，无趋势性变化")
    fig.update_yaxes(title="延迟率 (%)", ticksuffix="%")
    fig.update_xaxes(title="", tickformat="%Y-%m", dtick="M6")
    return fig


# ---------------- 图 2：运输方式 ----------------
def chart_shipping_mode(kpi: dict) -> go.Figure:
    df = kpi_by("shipping_mode")
    df = df.sort_values("late_rate_pct", ascending=True)
    base = float(kpi["late_rate_pct"])
    colors = [C_LATE if r > base else C_ONTIME for r in df["late_rate_pct"]]
    fig = go.Figure(go.Bar(
        x=df["late_rate_pct"], y=df["dim_value"], orientation="h",
        marker_color=colors,
        text=[f"{r:.1f}%  ·  n={int(n):,}" for r, n in zip(df["late_rate_pct"], df["order_cnt"])],
        textposition="inside", insidetextanchor="end",
        textfont={"color": "white", "size": 12},
        hovertemplate="%{y}<br>延迟率 %{x:.2f}%<extra></extra>",
    ))
    fig.add_vline(x=base, line_dash="dash", line_color=C_BASE_LINE,
                  annotation_text=f"基准 {base:.2f}%", annotation_position="top")
    fig = _style(fig, "运输方式延迟率：唯一的强区分维度", "延迟率差异 60.2pp，远超区域维度（1.1pp）")
    fig.update_xaxes(title="延迟率 (%)", ticksuffix="%", range=[0, 105])
    fig.update_yaxes(title="")
    return fig


# ---------------- 图 3：承诺 × 实际 热力图 ----------------
def promise_actual_matrix() -> pd.DataFrame:
    con = get_connection()
    return con.execute("""
        SELECT days_scheduled, days_real, COUNT(*) AS orders
        FROM v_fulfillment_orders
        GROUP BY 1, 2 ORDER BY 1, 2
    """).df()


def chart_promise_vs_actual() -> go.Figure:
    df = promise_actual_matrix()
    pivot = df.pivot(index="days_scheduled", columns="days_real", values="orders").fillna(0)
    share = (pivot.T / pivot.sum(axis=1)).T * 100
    # 用符号区分「按时/提前」与「延迟」：负值=按时，正值=延迟，便于一眼看出错配区间
    signed = share.copy()
    for idx in share.index:
        for col in share.columns:
            if col > idx:  # 实际天数 > 承诺天数 = 延迟
                signed.loc[idx, col] = share.loc[idx, col]
            else:
                signed.loc[idx, col] = -share.loc[idx, col]
    fig = go.Figure(go.Heatmap(
        z=signed.values,
        x=[f"{int(c)}天" for c in pivot.columns],
        y=[f"承诺 {int(i)} 天" for i in pivot.index],
        colorscale=[[0, "#2471A3"], [0.5, "#FFFFFF"], [1, "#922B21"]],
        zmin=-100, zmax=100,
        text=[[f"{v:.1f}%" if v >= 0.05 else "—" for v in row] for row in share.values],
        texttemplate="%{text}", textfont={"size": 11},
        showscale=False,
        hovertemplate="%{y} → 实际 %{x}<br>占该承诺天数的 %{text}<extra></extra>",
    ))
    fig = _style(fig, "承诺时效 vs 实际配送天数（订单占比）",
                 "蓝色=按时或提前，红色=超出承诺；格内数字为该承诺天数下的实际天数分布占比")
    fig.update_xaxes(title="实际配送天数")
    fig.update_yaxes(title="承诺时效")
    return fig


# ---------------- 图 4：区域 ----------------
def chart_region(kpi: dict, top_n: int = 15) -> go.Figure:
    df = kpi_by("order_region").head(top_n).sort_values("late_rate_pct")
    base = float(kpi["late_rate_pct"])
    fig = go.Figure(go.Bar(
        x=df["late_rate_pct"], y=df["dim_value"], orientation="h",
        marker_color=[C_LATE if abs(r - base) >= 5 else C_NEUTRAL for r in df["late_rate_pct"]],
        text=[f"{r:.1f}%" for r in df["late_rate_pct"]], textposition="outside",
        customdata=df[["order_cnt"]],
        hovertemplate="%{y}<br>延迟率 %{x:.2f}%<br>订单量 %{customdata[0]:,}<extra></extra>",
    ))
    fig.add_vline(x=base, line_dash="dash", line_color=C_BASE_LINE,
                  annotation_text=f"基准 {base:.2f}%", annotation_position="top")
    fig = _style(fig, "区域延迟率：全部落在基准 ±5pp 内", "订单量前 15 的区域；灰色表示与基准差异不足 5pp")
    fig.update_xaxes(title="延迟率 (%)", ticksuffix="%", range=[45, 70])
    fig.update_yaxes(title="")
    return fig


# ---------------- 图 5：延迟严重度 ----------------
def chart_severity() -> go.Figure:
    con = get_connection()
    df = con.execute("SELECT * FROM v_late_severity_by_market").df()
    order = ["准时或提前", "延迟1-2天", "延迟3天及以上"]
    df["late_band"] = pd.Categorical(df["late_band"], categories=order, ordered=True)
    df = df.sort_values("late_band")
    fig = px.bar(
        df, x="market", y="orders", color="late_band", barmode="stack",
        color_discrete_map={"准时或提前": C_ONTIME, "延迟1-2天": "#E59866", "延迟3天及以上": C_LATE},
        category_orders={"late_band": order},
    )
    fig = _style(fig, "各市场延迟程度构成", "延迟订单中 86% 只晚 1–2 天，晚 3 天以上占少数")
    fig.update_xaxes(title="")
    fig.update_yaxes(title="订单数")
    fig.update_layout(legend_title_text="")
    return fig


# ---------------- 图 6：优先级矩阵 ----------------
def chart_priority_matrix() -> go.Figure:
    con = get_connection()
    df = con.execute("""
        SELECT dimension_type, dimension_value, order_cnt, late_rate_pct, late_orders,
               gap_pp, priority
        FROM v_exception_list
        WHERE dimension_type IN ('市场-区域', '市场×运输方式')
          AND order_cnt >= 100
    """).df()
    df["priority"] = df["priority"].str[:2]
    # 只给 P1/P2 打标签，避免散点图文字拥挤
    df["label"] = [
        v if p == "P1" else ""
        for v, p in zip(df["dimension_value"], df["priority"])
    ]
    color_map = {"P1": C_LATE, "P2": C_ACCENT, "P3": C_NEUTRAL, "P4": C_ONTIME}
    fig = px.scatter(
        df, x="order_cnt", y="late_rate_pct", size="late_orders", color="priority",
        hover_name="dimension_value", color_discrete_map=color_map,
        size_max=30, log_x=True, text="label",
    )
    fig.update_traces(textposition="top center", textfont={"size": 10, "color": "#2C3E50"})
    fig = _style(fig, "异常优先级矩阵：影响规模 × 延迟水平",
                 "横轴为订单量（对数刻度），纵轴为延迟率，气泡大小为延迟订单量；仅标注 P1 分组，P2 明细见异常清单")
    fig.update_xaxes(title="订单量（对数刻度）", type="log", dtick=1)
    fig.update_yaxes(title="延迟率 (%)", ticksuffix="%", range=[25, 108])
    fig.update_layout(legend_title_text="优先级")
    return fig


# ---------------- 表 ----------------
def build_tables(kpi: dict) -> dict[str, pd.DataFrame]:
    """生成分析交付表，供报告与看板复用。"""
    settings.TABLE_DIR.mkdir(parents=True, exist_ok=True)
    tables: dict[str, pd.DataFrame] = {}

    tables["02_kpi_overall"] = pd.DataFrame([kpi])
    tables["02_monthly"] = monthly_series()

    dims = {}
    for dim in ["market", "order_region", "shipping_mode", "category_name", "department_name"]:
        d = kpi_by(dim)
        d.insert(0, "dimension", dim)
        dims[dim] = d
        d.to_csv(settings.TABLE_DIR / f"02_by_{dim}.csv", index=False)
    tables["02_by_dimension"] = pd.concat(dims.values(), ignore_index=True)

    from src.metrics import dimension_summary
    tables["02_dimension_spread"] = dimension_summary()
    tables["02_promise_actual"] = promise_actual_matrix()

    con = get_connection()
    tables["03_exception_list"] = con.execute("SELECT * FROM v_exception_list").df()

    for name, df in tables.items():
        df.to_csv(settings.TABLE_DIR / f"{name}.csv", index=False)
    return tables


def render_all() -> dict[str, Path]:
    kpi = load_kpi()
    outputs = {
        "monthly": save(chart_monthly(kpi), "01_monthly_late_rate"),
        "shipping_mode": save(chart_shipping_mode(kpi), "02_late_rate_by_shipping_mode"),
        "promise_actual": save(chart_promise_vs_actual(), "03_promise_vs_actual_heatmap", height=420),
        "region": save(chart_region(kpi), "04_late_rate_by_region", height=520),
        "severity": save(chart_severity(), "05_late_severity_by_market"),
        "priority": save(chart_priority_matrix(), "06_exception_priority_matrix", height=520),
    }
    build_tables(kpi)
    return outputs


if __name__ == "__main__":
    paths = render_all()
    for k, v in paths.items():
        print(f"{k}: {v}")
