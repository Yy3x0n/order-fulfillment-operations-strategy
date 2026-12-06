-- ============================================================
-- 04_exception_analysis.sql
-- 用途：异常问题清单与优先级分档（透明、可解释、阈值有来源）
--
-- 优先级规则：
--   基准延迟率 = 全部有效履约订单的延迟率（同一口径）
--   样本门槛   = 1,000 单
--   判定阈值   = 基准 + 5pp
--     P1 高优先级：延迟率 ≥ 基准+5pp 且 订单量 ≥ 1,000 → 影响面大，先治理
--     P2 专项核查：延迟率 ≥ 基准+5pp 且 订单量 < 1,000 → 样本小，先核对数据与场景
--     P3 常规观察：延迟率 ≥ 基准 但差距 < 5pp
--     P4 表现优于基准：延迟率 < 基准
--
-- 阈值来源（两条都不凭感觉）：
--   1) 5pp：约等于每 20 单多 1 单延迟，属于运营可感知的最小差异量级；
--   2) 1,000 单：在基准延迟率 57% 下，n=1000 的延迟率标准误约 1.56pp，
--      95% 置信区间约 ±3.1pp，小于 5pp 判定阈值 —— 说明 1,000 单已足以支撑「是否高出基准」的判断。
--   早期版本曾用「组内订单量 P75」作为规模阈值，但运输方式只有 4 个分组，
--   组内 P75 会被抬到 18,600 单，导致 9,602 单、延迟率 100% 的 First Class 被降级为 P2，
--   与业务常识冲突，故改为绝对样本门槛。该修正记录在 docs/analysis_methodology.md。
-- ============================================================

CREATE OR REPLACE VIEW v_exception_list AS
WITH baseline AS (
    SELECT SUM(is_late) * 100.0 / COUNT(*) AS base_late_rate
    FROM v_fulfillment_orders
),
dim_region AS (
    SELECT '市场-区域' AS dimension_type,
           market || ' / ' || order_region AS dimension_value,
           market AS parent_value,
           COUNT(*) AS order_cnt,
           SUM(is_late) AS late_orders,
           AVG(CASE WHEN is_late = 1 THEN late_days END) AS avg_late_days,
           SUM(net_sales_sum) AS net_sales
    FROM v_fulfillment_orders GROUP BY 1, 2, 3
),
dim_shipping AS (
    SELECT '运输方式',
           shipping_mode,
           NULL,
           COUNT(*), SUM(is_late),
           AVG(CASE WHEN is_late = 1 THEN late_days END),
           SUM(net_sales_sum)
    FROM v_fulfillment_orders GROUP BY 1, 2, 3
),
dim_category AS (
    SELECT '商品品类',
           category_name,
           department_name,
           COUNT(*), SUM(is_late),
           AVG(CASE WHEN is_late = 1 THEN late_days END),
           SUM(net_sales_sum)
    FROM v_fulfillment_orders GROUP BY 1, 2, 3
),
dim_mode_market AS (
    SELECT '市场×运输方式',
           market || ' / ' || shipping_mode,
           market,
           COUNT(*), SUM(is_late),
           AVG(CASE WHEN is_late = 1 THEN late_days END),
           SUM(net_sales_sum)
    FROM v_fulfillment_orders GROUP BY 1, 2, 3
),
unioned AS (
    SELECT * FROM dim_region
    UNION ALL SELECT * FROM dim_shipping
    UNION ALL SELECT * FROM dim_category
    UNION ALL SELECT * FROM dim_mode_market
),
scored AS (
    SELECT
        u.*,
        b.base_late_rate,
        u.late_orders * 100.0 / u.order_cnt AS late_rate_pct,
        u.late_orders * 100.0 / u.order_cnt - b.base_late_rate AS gap_pp,
        (u.late_orders * 100.0 / u.order_cnt - b.base_late_rate) / 100.0 * u.order_cnt AS excess_late_orders,
        RANK() OVER (PARTITION BY u.dimension_type ORDER BY u.late_orders * 1.0 / u.order_cnt DESC) AS late_rate_rank
    FROM unioned u CROSS JOIN baseline b
)
SELECT
    dimension_type,
    dimension_value,
    parent_value,
    order_cnt,
    late_orders,
    ROUND(late_rate_pct, 2)                                AS late_rate_pct,
    ROUND(base_late_rate, 2)                               AS baseline_late_rate_pct,
    ROUND(gap_pp, 2)                                       AS gap_pp,
    ROUND(excess_late_orders, 0)                           AS excess_late_orders,
    ROUND(avg_late_days, 2)                                AS avg_late_days_when_late,
    ROUND(net_sales, 0)                                    AS net_sales,
    1000                                                   AS min_sample_threshold,
    late_rate_rank,
    CASE
        WHEN late_rate_pct - base_late_rate >= 5 AND order_cnt >= 1000 THEN 'P1 高优先级'
        WHEN late_rate_pct - base_late_rate >= 5 THEN 'P2 专项核查'
        WHEN late_rate_pct - base_late_rate >= 0 THEN 'P3 常规观察（略高于基准）'
        ELSE 'P4 表现优于基准'
    END AS priority
FROM scored
ORDER BY
    CASE
        WHEN late_rate_pct - base_late_rate >= 5 AND order_cnt >= 1000 THEN 1
        WHEN late_rate_pct - base_late_rate >= 5 THEN 2
        WHEN late_rate_pct - base_late_rate >= 0 THEN 3
        ELSE 4
    END,
    excess_late_orders DESC;
