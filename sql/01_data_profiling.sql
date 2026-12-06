-- ============================================================
-- 01_data_profiling.sql
-- 用途：字段画像与质量检查的可复现 SQL 版本（对应 scripts/profile_data.py）
-- 运行：.venv/bin/python -c "from src.database import run_sql_file; print(run_sql_file('01_data_profiling.sql'))"
-- 说明：所有结果来自真实数据，不写入任何常量。
-- ============================================================

-- 1. 明细规模与粒度
SELECT
    COUNT(*)                                  AS line_rows,
    COUNT(DISTINCT order_id)                  AS orders,
    COUNT(DISTINCT order_item_id)             AS order_items,
    ROUND(COUNT(*) * 1.0 / COUNT(DISTINCT order_id), 3) AS lines_per_order
FROM order_items;

-- 2. 订单级状态分布（订单数，非明细行数）
SELECT
    delivery_status,
    COUNT(*)                                              AS orders,
    ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (), 2)     AS share_pct
FROM orders
GROUP BY 1
ORDER BY orders DESC;

-- 3. 时间范围
SELECT
    MIN(order_date) AS first_order,
    MAX(order_date) AS last_order,
    COUNT(DISTINCT order_month) AS months
FROM orders;

-- 4. 每订单明细行数分布
SELECT
    line_count,
    COUNT(*) AS orders,
    ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (), 2) AS share_pct
FROM orders
GROUP BY 1
ORDER BY 1;

-- 5. 延迟判定口径与源状态字段的一致性（订单级，仅有效履约订单）
SELECT
    delivery_status,
    COUNT(*) AS orders,
    SUM(is_late) AS late_by_days,
    SUM(CASE WHEN (delivery_status = 'Late delivery') = (is_late = 1) THEN 1 ELSE 0 END) AS consistent_rows
FROM orders
WHERE is_valid_fulfillment = 1
GROUP BY 1
ORDER BY orders DESC;

-- 6. 订单级金额量级（用于判断是否需要漏斗式核对，不做业务结论）
SELECT
    COUNT(*)                                   AS orders,
    ROUND(SUM(net_sales_sum), 2)               AS net_sales_total,
    ROUND(SUM(gross_sales_sum), 2)             AS gross_sales_total,
    ROUND(SUM(profit_sum), 2)                  AS profit_total,
    SUM(CASE WHEN profit_sum < 0 THEN 1 ELSE 0 END) AS loss_orders,
    ROUND(SUM(CASE WHEN profit_sum < 0 THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 2) AS loss_order_pct
FROM orders;
