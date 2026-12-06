"""履约运营分析平台（Streamlit 单页应用）。

六个页面：运营总览 / 履约表现 / 异常诊断 / 运营策略 / AI 运营助手 / 指标口径。
所有页面共享左侧筛选条件，指标口径统一来自 src/metrics.py 与 sql/ 视图。
未配置 LLM_API_KEY 时，AI 页面自动以规则引擎运行，其余页面不受影响。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from config import settings  # noqa: E402
from src.database import get_connection  # noqa: E402
from src.metrics import kpi_by_filtered, kpi_filtered, monthly_filtered  # noqa: E402

C_LATE = "#C0392B"
C_ONTIME = "#2E86C1"
C_NEUTRAL = "#7F8C8D"
C_ACCENT = "#E67E22"

st.set_page_config(page_title="履约运营分析平台", page_icon="📦", layout="wide")


# ---------------- 数据缓存 ----------------
@st.cache_data(show_spinner=False)
def load_options() -> dict:
    con = get_connection()
    months = [r[0] for r in con.execute(
        "SELECT DISTINCT order_month FROM v_fulfillment_orders ORDER BY 1").fetchall()]
    markets = [r[0] for r in con.execute(
        "SELECT DISTINCT market FROM v_fulfillment_orders ORDER BY 1").fetchall()]
    modes = [r[0] for r in con.execute(
        "SELECT DISTINCT shipping_mode FROM v_fulfillment_orders ORDER BY 1").fetchall()]
    cats = [r[0] for r in con.execute(
        "SELECT DISTINCT category_name FROM v_fulfillment_orders ORDER BY 1").fetchall()]
    years = [r[0] for r in con.execute(
        "SELECT DISTINCT order_year FROM v_fulfillment_orders ORDER BY 1").fetchall()]
    return {"months": months, "markets": markets, "modes": modes, "cats": cats, "years": years}


@st.cache_data(show_spinner=False)
def cached_kpi(filters_key: tuple) -> dict:
    return kpi_filtered(dict(filters_key) or None)


@st.cache_data(show_spinner=False)
def cached_by(dim: str, filters_key: tuple) -> pd.DataFrame:
    return kpi_by_filtered(dim, dict(filters_key) or None)


@st.cache_data(show_spinner=False)
def cached_monthly(filters_key: tuple) -> pd.DataFrame:
    return monthly_filtered(dict(filters_key) or None)


@st.cache_data(show_spinner=False)
def cached_exceptions() -> pd.DataFrame:
    return get_connection().execute("SELECT * FROM v_exception_list").df()


@st.cache_data(show_spinner=False)
def cached_scenarios() -> pd.DataFrame:
    p = settings.TABLE_DIR / "04_scenarios.csv"
    return pd.read_csv(p) if p.exists() else pd.DataFrame()


def style_fig(fig: go.Figure, height: int = 380) -> go.Figure:
    fig.update_layout(
        template="plotly_white", height=height,
        margin={"l": 50, "r": 30, "t": 50, "b": 50},
        font={"family": "PingFang SC, Helvetica, Arial", "size": 12, "color": "#2C3E50"},
        title={"x": 0.01, "xanchor": "left"},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
    )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="#ECF0F1")
    return fig


# ---------------- 侧边栏筛选 ----------------
opts = load_options()
st.sidebar.title("📦 履约运营分析")
st.sidebar.caption("DataCo 公开数据集 · 65,752 单")

st.sidebar.subheader("筛选条件")
sel_years = st.sidebar.multiselect("年份", opts["years"], default=opts["years"],
                                   help="默认全期（2015–2018），与报告口径一致")
sel_months = st.sidebar.multiselect("月份（可选，进一步细化）", opts["months"], default=[],
                                    help="留空表示所选年份内全部月份")
sel_markets = st.sidebar.multiselect("市场", opts["markets"], default=[])
sel_modes = st.sidebar.multiselect("运输方式", opts["modes"], default=[])
sel_cats = st.sidebar.multiselect("商品品类", opts["cats"], default=[])

filters: dict = {}
if sel_years and len(sel_years) < len(opts["years"]):
    filters["order_year"] = sel_years
if sel_months:
    filters["order_month"] = sel_months
if sel_markets:
    filters["market"] = sel_markets
if sel_modes:
    filters["shipping_mode"] = sel_modes
if sel_cats:
    filters["category_name"] = sel_cats

filters_key = tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in filters.items()))

if filters:
    st.sidebar.info("当前范围：" + "；".join(f"{k}={v}" for k, v in filters.items()))
else:
    st.sidebar.info("当前范围：全量")

PAGE = st.sidebar.radio("页面", [
    "运营总览", "履约表现", "异常诊断", "运营策略", "AI 运营助手", "指标口径",
])
st.sidebar.divider()
from src.ai_assistant import llm_client  # noqa: E402
st.sidebar.caption(f"AI 模式：{llm_client.status()['mode']}")

kpi = cached_kpi(filters_key)


# =========================================================
# 页面 1：运营总览
# =========================================================
if PAGE == "运营总览":
    st.title("运营总览")
    st.caption(f"统计范围：{kpi['scope_desc']}；延迟率分母为有效履约订单，取消订单不计入")

    if not kpi["valid_orders"]:
        st.warning("当前筛选条件下没有有效履约订单，请放宽筛选。")
        st.stop()

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("有效履约订单", f"{int(kpi['valid_orders']):,}", help="已产生配送结果且未取消的订单")
    c2.metric("延迟率", f"{kpi['late_rate_pct']}%", help="延迟订单 / 有效履约订单")
    c3.metric("准时履约率", f"{kpi['on_time_rate_pct']}%", help="含提前送达订单")
    c4.metric("延迟订单", f"{int(kpi['late_orders']):,}")
    c5.metric("平均实际配送", f"{kpi['avg_days_real']} 天", help=f"承诺 {kpi['avg_days_scheduled']} 天")
    c6.metric("平均超时天数", f"{kpi['avg_late_days']} 天", help="仅对延迟订单计算")

    c7, c8, c9 = st.columns(3)
    c7.metric("取消率", f"{kpi['cancel_rate_pct']}%", help=f"分母为全量订单 {kpi['total_orders']:,}")
    c8.metric("净销售额", f"{kpi['net_sales']/1e4:,.1f} 万元")
    c9.metric("订单总量", f"{kpi['total_orders']:,}")

    st.divider()
    df_m = cached_monthly(filters_key)
    if len(df_m) > 1:
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df_m["order_month"], y=df_m["late_rate_pct"], mode="lines+markers",
                                 name="延迟率", line={"color": C_LATE, "width": 2.2}))
        fig.add_hline(y=float(kpi["late_rate_pct"]), line_dash="dash", line_color="#34495E")
        fig.update_yaxes(title="延迟率 (%)", ticksuffix="%")
        fig.update_xaxes(title="", tickformat="%Y-%m")
        st.plotly_chart(style_fig(fig, 400), width="stretch")
        st.caption("虚线为当前筛选范围内的延迟率均值。")
    else:
        st.info("当前筛选范围不足 2 个月，无法绘制趋势。")

    with st.expander("指标口径说明"):
        st.markdown(
            "- **延迟率** = 延迟订单 / 有效履约订单；延迟判定为「实际配送天数 > 计划配送天数」\n"
            "- **有效履约订单** = 配送状态为 Shipping on time / Advance shipping / Late delivery，"
            "且排除取消与疑似欺诈订单\n"
            "- **平均超时天数** 只对延迟订单计算，不要与「平均延迟缺口」混淆\n"
            "- **取消率** 的分母是全量订单，与延迟率不同"
        )


# =========================================================
# 页面 2：履约表现
# =========================================================
elif PAGE == "履约表现":
    st.title("履约表现")
    st.caption("三个主体维度的横向对比。柱状图右侧标注样本量，样本不足 100 的分组不建议下结论。")

    tabs = st.tabs(["运输方式", "区域", "商品品类"])
    dims = [("shipping_mode", "运输方式"), ("order_region", "区域"), ("category_name", "商品品类")]
    for tab, (dim, label) in zip(tabs, dims):
        with tab:
            df = cached_by(dim, filters_key)
            if df.empty:
                st.info("当前筛选条件下无数据。")
                continue
            df = df.sort_values("late_rate_pct", ascending=False)
            top = df.head(20)
            fig = px.bar(top, x="late_rate_pct", y="dim_value", orientation="h",
                         color="late_rate_pct",
                         color_continuous_scale=["#AED6F1", "#E59866", C_LATE],
                         text=df.head(20)["order_cnt"].map(lambda n: f"n={n:,}"))
            fig.update_traces(textposition="outside")
            fig.update_layout(coloraxis_showscale=False)
            fig.update_xaxes(title="延迟率 (%)", ticksuffix="%")
            fig.update_yaxes(title="", autorange="reversed")
            st.plotly_chart(style_fig(fig, 520), width="stretch")

            show = df.copy()
            show.columns = ["分组", "订单量", "延迟订单", "延迟率%", "平均实际天数", "平均超时天数", "净销售额"]
            st.dataframe(
                show, width="stretch", hide_index=True,
                column_config={
                    "订单量": st.column_config.NumberColumn("订单量", format="localized"),
                    "延迟订单": st.column_config.NumberColumn("延迟订单", format="localized"),
                    "延迟率%": st.column_config.NumberColumn("延迟率%", format="%.2f"),
                    "平均实际天数": st.column_config.NumberColumn("平均实际天数", format="%.2f"),
                    "平均超时天数": st.column_config.NumberColumn("平均超时天数", format="%.2f"),
                    "净销售额": st.column_config.NumberColumn("净销售额（元）", format="localized"),
                },
            )


# =========================================================
# 页面 3：异常诊断
# =========================================================
elif PAGE == "异常诊断":
    st.title("异常诊断")
    st.caption("规则：基准延迟率 57.31%；延迟率高于基准 ≥5pp 且订单量 ≥1,000 → P1；"
               "高于基准 ≥5pp 但样本不足 → P2 专项核查")

    exc = cached_exceptions()
    c1, c2, c3 = st.columns(3)
    c1.metric("P1 分组", int((exc["priority"].str.startswith("P1")).sum()))
    c2.metric("P2 分组", int((exc["priority"].str.startswith("P2")).sum()))
    c3.metric("P1 超额延迟订单", f"{int(exc.loc[exc['priority'].str.startswith('P1'), 'excess_late_orders'].sum()):,}")

    dim_type = st.selectbox("维度", ["全部"] + sorted(exc["dimension_type"].unique().tolist()))
    pri = st.multiselect("优先级", ["P1 高优先级", "P2 专项核查", "P3 常规观察（略高于基准）", "P4 表现优于基准"],
                         default=["P1 高优先级", "P2 专项核查"])
    view = exc.copy()
    if dim_type != "全部":
        view = view[view["dimension_type"] == dim_type]
    if pri:
        view = view[view["priority"].isin(pri)]
    view = view.sort_values("excess_late_orders", ascending=False)

    st.dataframe(
        view[["dimension_type", "dimension_value", "order_cnt", "late_rate_pct",
              "baseline_late_rate_pct", "gap_pp", "excess_late_orders", "avg_late_days_when_late",
              "priority"]].rename(columns={
            "dimension_type": "维度", "dimension_value": "分组", "order_cnt": "订单量",
            "late_rate_pct": "延迟率%", "baseline_late_rate_pct": "基准%", "gap_pp": "差距pp",
            "excess_late_orders": "超额延迟订单", "avg_late_days_when_late": "平均超时天数",
            "priority": "优先级"}),
        width="stretch", hide_index=True, height=460,
    )

    st.info("区域与品类维度没有 P1 分组：所有区域都落在基准 ±5pp 内。这是结论，不是遗漏。")


# =========================================================
# 页面 4：运营策略
# =========================================================
elif PAGE == "运营策略":
    st.title("运营策略")
    st.warning("以下策略基于公开数据的分析设计，尚未在真实业务中执行；情景为算术推演，不是预测。")

    sc = cached_scenarios()
    if not sc.empty:
        st.subheader("情景模拟")
        fig = go.Figure()
        fig.add_trace(go.Bar(x=sc["scenario"], y=sc["late_orders_after"], name="情景后延迟订单",
                             marker_color=C_ACCENT, text=sc["late_rate_after"].map(lambda v: f"{v}%"),
                             textposition="outside"))
        fig.add_hline(y=36048, line_dash="dash", line_color=C_LATE,
                      annotation_text="现状 36,048 单", annotation_position="top left")
        fig.update_yaxes(title="延迟订单量")
        st.plotly_chart(style_fig(fig, 400), width="stretch")

        for _, r in sc.iterrows():
            with st.expander(f"{r['scenario']}　延迟率 {r['late_rate_before']}% → {r['late_rate_after']}%"):
                st.markdown(f"**假设**：{r['assumption']}")
                st.markdown(f"**副作用**：{r['side_effect']}")
                st.markdown(f"**影响订单**：{int(r['affected_orders']):,} 单；"
                            f"延迟订单变化 {int(r['late_orders_delta']):,} 单")

    st.divider()
    st.subheader("策略卡片")
    cards = (settings.ROOT_DIR / "reports" / "strategy_cards.md")
    if cards.exists():
        st.markdown(cards.read_text(encoding="utf-8"))


# =========================================================
# 页面 5：AI 运营助手
# =========================================================
elif PAGE == "AI 运营助手":
    st.title("AI 运营助手")
    st.caption("所有数字来自后端受控查询；AI 只负责组织语言，不会编造指标。")

    from src.ai_assistant import knowledge_base, report_generator
    from src.ai_assistant.query_engine import answer_question

    examples = [
        "当前整体履约表现如何？",
        "比较不同运输方式的准时履约率。",
        "哪个市场的延迟率最高？",
        "各运输方式的承诺时效和实际差多少？",
        "列出延迟率高于整体水平且订单量较大的区域。",
        "哪些问题应该先处理？",
    ]
    cols = st.columns(3)
    picked = None
    for i, ex in enumerate(examples):
        if cols[i % 3].button(ex, width="stretch", key=f"ex{i}"):
            picked = ex

    q = st.text_input("输入你的问题", value=picked or "", placeholder="例如：哪些运输方式的延迟率高于整体水平？")
    if q:
        with st.spinner("查询中…"):
            res = answer_question(q, use_llm=True)
        if not res["supported"]:
            st.error(res["answer"])
        else:
            st.markdown(res["answer"])
            with st.expander("查看解析结果与原始查询返回"):
                st.json(res["spec"])
                st.dataframe(pd.DataFrame(res["result"].get("data", [])),
                             width="stretch", hide_index=True)
            st.caption(f"解析方式：{res['spec']['parser']}　|　工具：{res['spec']['tool']}")

    st.divider()
    col_a, col_b = st.columns(2)
    with col_a:
        st.subheader("生成月度复盘草稿")
        months = report_generator.available_months()
        m = st.selectbox("选择月份", months)
        if st.button("生成报告"):
            path = report_generator.save_report(m)
            text = Path(path).read_text(encoding="utf-8")
            st.download_button("下载 Markdown", text, file_name=f"review_{m}.md")
            st.markdown(text)

    with col_b:
        st.subheader("指标口径知识库")
        kb_q = st.text_input("问口径", placeholder="例如：延迟率的分母是什么")
        if kb_q:
            hits = knowledge_base.search(kb_q, top_k=3)
            if not hits:
                st.info("未检索到相关条目，可查看「指标口径」页面。")
            for h in hits:
                with st.expander(f"{h['doc']} · {h['heading']}"):
                    st.markdown(h["text"])


# =========================================================
# 页面 6：指标口径
# =========================================================
elif PAGE == "指标口径":
    st.title("指标口径与数据质量")
    tab1, tab2, tab3 = st.tabs(["指标字典", "数据质量规则", "分析局限"])

    def show_doc(path: Path):
        if path.exists():
            st.markdown(path.read_text(encoding="utf-8"))
        else:
            st.warning(f"文档不存在：{path.name}")

    with tab1:
        show_doc(settings.ROOT_DIR / "docs" / "metric_dictionary.md")
    with tab2:
        show_doc(settings.ROOT_DIR / "docs" / "data_quality_rules.md")
    with tab3:
        show_doc(settings.ROOT_DIR / "docs" / "limitations.md")
