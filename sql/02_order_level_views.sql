-- ============================================================
-- 02_order_level_views.sql
-- 用途：定义所有分析共用的订单级视图，保证全项目同一套口径
-- 由 src/database.py 在建库时自动执行
-- ============================================================

-- 视图 1：有效履约订单（延迟率/准时率/配送天数的唯一分母来源）
-- 准入规则：配送状态属于已产生配送结果的三种；取消/欺诈订单被显式排除
CREATE OR REPLACE VIEW v_fulfillment_orders AS
SELECT
    order_id,
    order_date,
    order_month,
    order_quarter,
    order_year,
    market,
    order_region,
    order_country,
    shipping_mode,
    payment_type,
    category_name,
    department_name,
    customer_segment,
    days_real,
    days_scheduled,
    late_days,
    late_band,
    is_late,
    is_advance,
    late_delivery_risk,
    line_count,
    item_quantity,
    net_sales_sum,
    gross_sales_sum,
    profit_sum
FROM orders
WHERE is_valid_fulfillment = 1;

-- 视图 2：全量订单（含取消），用于规模类指标与取消率的分母
CREATE OR REPLACE VIEW v_all_orders AS
SELECT * FROM orders;

-- 视图 3：月度履约趋势（订单量 + 履约结构）
CREATE OR REPLACE VIEW v_monthly_fulfillment AS
SELECT
    order_month,
    COUNT(*)                                              AS order_cnt,
    SUM(is_late)                                          AS late_orders,
    ROUND(SUM(is_late) * 100.0 / COUNT(*), 2)             AS late_rate_pct,
    ROUND((COUNT(*) - SUM(is_late)) * 100.0 / COUNT(*), 2) AS on_time_rate_pct,
    ROUND(AVG(days_real), 2)                              AS avg_days_real,
    ROUND(AVG(days_scheduled), 2)                         AS avg_days_scheduled,
    ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days_when_late,
    ROUND(AVG(days_real - days_scheduled), 2)             AS avg_delay_gap
FROM v_fulfillment_orders
GROUP BY 1
ORDER BY 1;

-- 视图 4：区域级履约表现（分析主维度）
CREATE OR REPLACE VIEW v_region_fulfillment AS
SELECT
    market,
    order_region,
    COUNT(*)                                  AS order_cnt,
    SUM(is_late)                              AS late_orders,
    ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
    ROUND(AVG(days_real), 2)                  AS avg_days_real,
    ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days_when_late,
    ROUND(SUM(net_sales_sum), 2)              AS net_sales
FROM v_fulfillment_orders
GROUP BY 1, 2;

-- 视图 5：运输方式履约表现
CREATE OR REPLACE VIEW v_shipping_mode_fulfillment AS
SELECT
    shipping_mode,
    COUNT(*)                                  AS order_cnt,
    SUM(is_late)                              AS late_orders,
    ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
    ROUND(AVG(days_scheduled), 2)             AS avg_days_scheduled,
    ROUND(AVG(days_real), 2)                  AS avg_days_real,
    ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days_when_late
FROM v_fulfillment_orders
GROUP BY 1;

-- 视图 6：品类履约表现
CREATE OR REPLACE VIEW v_category_fulfillment AS
SELECT
    category_name,
    department_name,
    COUNT(*)                                  AS order_cnt,
    SUM(is_late)                              AS late_orders,
    ROUND(SUM(is_late) * 100.0 / COUNT(*), 2) AS late_rate_pct,
    ROUND(AVG(CASE WHEN is_late = 1 THEN late_days END), 2) AS avg_late_days_when_late,
    ROUND(SUM(net_sales_sum), 2)              AS net_sales
FROM v_fulfillment_orders
GROUP BY 1, 2;
