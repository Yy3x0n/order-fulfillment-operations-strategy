-- ============================================================
-- 03_kpi_calculation.sql
-- 用途：核心运营指标的唯一计算口径（SQL 版本），Python 侧对其独立复核
-- 口径说明见 docs/metric_dictionary.md
-- ============================================================

-- 视图：整体 KPI 一行式，供看板顶部指标卡与 AI 查询工具直接引用
CREATE OR REPLACE VIEW v_kpi_overall AS
WITH all_orders AS (
    SELECT
        COUNT(*)                    AS total_orders,
        SUM(is_cancelled)           AS cancelled_orders,
        SUM(is_valid_fulfillment)   AS valid_orders,
        ROUND(SUM(net_sales_sum), 2) AS net_sales,
        ROUND(SUM(gross_sales_sum), 2) AS gross_sales,
        ROUND(SUM(profit_sum), 2)   AS profit
    FROM orders
),
fulfillment AS (
    SELECT
        COUNT(*)                                              AS valid_orders_f,
        SUM(is_late)                                          AS late_orders,
        COUNT(*) - SUM(is_late)                               AS on_time_orders,
        AVG(days_real)                                        AS avg_days_real,
        AVG(days_scheduled)                                   AS avg_days_scheduled,
        AVG(CASE WHEN is_late = 1 THEN late_days END)         AS avg_late_days,
        AVG(CASE WHEN is_late = 0 THEN days_scheduled - days_real END) AS avg_advance_days,
        MAX(days_real)                                        AS max_days_real
    FROM v_fulfillment_orders
)
SELECT
    a.total_orders,
    a.valid_orders,
    a.cancelled_orders,
    ROUND(a.cancelled_orders * 100.0 / a.total_orders, 2)        AS cancel_rate_pct,
    f.late_orders,
    ROUND(f.late_orders * 100.0 / a.valid_orders, 2)             AS late_rate_pct,
    ROUND(f.on_time_orders * 100.0 / a.valid_orders, 2)          AS on_time_rate_pct,
    ROUND(f.avg_days_real, 3)                                    AS avg_days_real,
    ROUND(f.avg_days_scheduled, 3)                               AS avg_days_scheduled,
    ROUND(f.avg_late_days, 3)                                    AS avg_late_days_when_late,
    ROUND(f.avg_advance_days, 3)                                 AS avg_advance_days_when_early,
    f.max_days_real                                              AS max_days_real,
    ROUND(a.net_sales, 2)                                        AS net_sales,
    ROUND(a.gross_sales, 2)                                      AS gross_sales,
    ROUND(a.profit, 2)                                           AS profit,
    ROUND(a.profit * 100.0 / NULLIF(a.net_sales, 0), 2)          AS profit_margin_pct,
    ROUND(a.net_sales / a.valid_orders, 2)                       AS net_sales_per_valid_order
FROM all_orders a, fulfillment f;

-- 视图：按年度的履约表现（用于观察口径稳定性与季节波动）
CREATE OR REPLACE VIEW v_yearly_fulfillment AS
SELECT
    order_year,
    COUNT(*)                                            AS order_cnt,
    SUM(is_late)                                        AS late_orders,
    ROUND(SUM(is_late) * 100.0 / COUNT(*), 2)           AS late_rate_pct,
    ROUND(AVG(days_real), 2)                            AS avg_days_real,
    ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days_when_late
FROM v_fulfillment_orders
GROUP BY 1
ORDER BY 1;

-- 视图：运输方式 × 市场 交叉表现（用于定位「某市场某运输方式」的组合异常）
CREATE OR REPLACE VIEW v_mode_market_fulfillment AS
SELECT
    market,
    shipping_mode,
    COUNT(*)                                  AS order_cnt,
    SUM(is_late)                              AS late_orders,
    ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
    ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days_when_late
FROM v_fulfillment_orders
GROUP BY 1, 2;

-- 视图：延迟程度分布（按市场），用于区分「普遍晚 1 天」与「少数订单晚很久」
CREATE OR REPLACE VIEW v_late_severity_by_market AS
SELECT
    market,
    late_band,
    COUNT(*) AS orders,
    ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (PARTITION BY market), 2) AS share_in_market_pct
FROM v_fulfillment_orders
GROUP BY 1, 2;
