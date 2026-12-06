# 数据质量规则与核查结论

> 所有数字来自 `scripts/profile_data.py` 与 `sql/01_data_profiling.sql` 的实际运行结果
> （数据集：DataCo SMART SUPPLY CHAIN，Version 5）。重新运行脚本即可复现。
> 原始明细表：`outputs/tables/01_*.csv`、`01_profile_summary.json`。

---

## 1. 数据规模与粒度

| 项目 | 实测值 | 说明 |
|---|---:|---|
| 明细行数 | 180,519 | 一行 = 一个订单中的一条商品明细 |
| 字段数（原始） | 53 | 与官方说明一致 |
| 字段数（进入分析层） | 42 | 删除 11 列：9 列个人信息 + 2 列无关大字段 |
| 完全重复行 | 0 | 无需去重 |
| 唯一 Order Id | 65,752 | **订单数**，不是行数 |
| 唯一 Order Item Id | 180,519 | 与行数一致，说明明细主键唯一 |
| 唯一商品（Product Card Id） | 118 | |
| 唯一客户（Customer Id） | 20,652 | |
| 平均每订单明细行数 | 2.745 | 最大 5 行/单 |
| 订单日期范围 | 2015-01-01 ~ 2018-01-31 | 37 个自然月 |

**粒度结论：** 行数 ≠ 订单数（180,519 vs 65,752，相差 2.745 倍）。
任何订单量、延迟率、取消率必须用 `COUNT(DISTINCT order_id)` 或订单级表计算，
直接用行数会系统性放大 174%。

---

## 2. 个人信息字段处理

原始数据包含以下字段，已在 `src/data_loader.py` 读取后立即删除，不进入分析层：

`Customer Email`、`Customer Password`、`Customer Fname`、`Customer Lname`、
`Customer Street`、`Customer Zipcode`、`Order Zipcode`、`Latitude`、`Longitude`

同时删除与履约分析无关的两个大字段：`Product Image`（图片链接）、`Product Description`（长文本）。

`.gitignore` 已排除 `data/raw/`、`data/processed/`、`*.duckdb`、`.env`，
原始 CSV 与本地库不会进入 Git。

---

## 3. 日期解析

| 字段 | 总行数 | 解析成功 | 失败 | 最小值 | 最大值 |
|---|---:|---:|---:|---|---|
| order date (DateOrders) | 180,519 | 180,519 | 0 | 2015-01-01 | 2018-01-31 23:38 |
| shipping date (DateOrders) | 180,519 | 180,519 | 0 | 2015-01-03 | 2018-02-06 22:14 |

**重要口径提醒：** `shipping date` 是**计划发货日期**，不是实际签收时间。
因此本项目不使用「两日期相减」计算延迟，而用官方字段
`Days for shipping (real)` 与 `Days for shipment (scheduled)` 比较。
这也是唯一能与 `Delivery Status` 完全对上的算法（见第 6 节）。

---

## 4. 缺失与异常值

- 进入分析层的 42 个字段中，**缺失率为 0**（`DateOrders` 解析后无空值）。
- 数值字段无负数异常：实际配送天数 0–6，计划天数 0–4，数量 1–5。
- `Benefit per order` / `Order Profit Per Order` 存在负值 33,784 行、零值 1,177 行。

**处理决定：不删除负利润与零利润记录。** 理由：折扣导致的亏损订单是真实业务现象
（`Order Item Discount Rate` 最高 0.25），删除会低估销售额、扭曲利润率。
在订单级，亏损订单 13,909 单，占 21.15%。

---

## 5. 两个字段陷阱（必须知道，否则指标会算错）

### 5.1 利润字段是行级，不是订单级

`Order Profit Per Order` 与 `Benefit per order` 名字看起来是订单级，
但实测：

- 两者**完全相同**（180,519 行逐行相等，是重复列）；
- 在同一 `Order Id` 内**只有一个取值的比例仅 30.19%**，即 69.81% 的订单里该字段随明细行变化。

**结论：该字段是行级利润，必须按订单 `SUM()`，不能 `first()` 取一条。**
本项目在 `src/data_cleaning.py` 中以 `sum` 聚合为 `profit_sum`。

### 5.2 `Sales per customer` 无法用于聚合

- 同一订单内唯一比例 30.19%，同一客户内唯一比例 40.85%；
- 订单内 `SUM(Sales)` 与它相等的比例仅 1.73%。

即它既不等于订单金额，也不等于客户累计消费额，字段定义无法从数据字典确认。
**结论：排除出指标体系**，销售额统一使用 `SUM(Order Item Total)`（折后净额），
毛额使用 `SUM(Sales)`（= 单价 × 数量，实测 100% 相等）。

### 5.3 金额字段关系（已核验）

| 关系 | 实测一致率 |
|---|---:|
| `Sales` = `Product Price` × `Order Item Quantity` | 100.00% |
| `Order Item Discount` = `Sales` − `Order Item Total` | 100.00% |
| `Order Item Total` = `Sales` × (1 − `Discount Rate`) | 94.44%（其余为折扣率取整导致的差异，最大 9.99 元） |

---

## 6. 状态字段交叉核对

### 6.1 天数口径 vs `Delivery Status`

订单级交叉表（`01_orderstatus_x_deliverystatus.csv` 与第 7 节输出）：

| Delivery Status | 按天数判定为延迟 | 按天数判定为准时 | 合计 |
|---|---:|---:|---:|
| Late delivery | 36,048 | 0 | 36,048 |
| Shipping on time | 0 | 11,722 | 11,722 |
| Advance shipping | 0 | 15,127 | 15,127 |
| Shipping canceled | — | — | 2,855 |

**在已配送订单上，天数口径与 `Delivery Status` 一致率 100%。**
`Shipping canceled` 订单不参与延迟判定。

### 6.2 `Late_delivery_risk` 是冗余标签

- 订单级 `Late_delivery_risk = 1` 的订单数 = 36,048，与 `Late delivery` 完全相同；
- 与天数口径一致率 97.49%，剩余 2.51% 差异全部来自 `Shipping canceled` 订单
  （这些订单实际天数虽超过承诺，但风险标记为 0）。

**结论：该字段不提供额外信息，仅作交叉核对，不单独作为指标。**

### 6.3 取消类订单的识别

| Order Status | 对应 Delivery Status | 订单数 |
|---|---|---:|
| CANCELED | Shipping canceled | 1,367 |
| SUSPECTED_FRAUD | Shipping canceled | 1,488 |
| 其余 7 种状态 | 三种已配送状态 | 62,897 |

**取消类 = 配送状态为 `Shipping canceled`**，共 2,855 单，占全量 4.34%。
这 2,855 单**不进延迟率分母**（PRD 3.2 要求）。若误纳入分母，延迟率会被低估。

---

## 7. 清洗前后记录数对比

| 阶段 | 记录数 | 变化 |
|---|---:|---|
| 原始明细行 | 180,519 | — |
| 删除个人信息/无关列后 | 180,519 行 × 42 列 | 列减少 11，行数不变 |
| 明细表 `order_items` | 180,519 | 无行删除 |
| 订单表 `orders` | 65,752 | 按 Order Id 聚合 |
| 其中有效履约 `v_fulfillment_orders` | 62,897 | 排除 2,855 取消/欺诈 |

**没有任何一行原始数据被静默删除**；订单级字段冲突为 0（14 个订单级字段逐一核验），
因此未发生众数覆盖。

---

## 8. 未解决的数据问题（如实记录）

1. **`Sales per customer` 定义不明**：字段说明写「Total sales per customer」，但实测与订单、客户累计额均不符，已排除。
2. **品类与部门映射不符合现实直觉**：例如 `Cleats`（鞋钉）属于 `Fan Shop`，`Indoor/Outdoor Games` 属于 `Sports`。本项目**保留原始映射**，不做主观修正。
3. **计划发货日期与实际配送天数无法互相验证**：`shipping date` 是计划值，数据中不存在实际签收时间，因此不能用日期差复核 `Days for shipping (real)`。
4. **数据高度平稳，疑似模拟生成**：37 个月延迟率仅在 55.04%–59.86% 之间波动，实际配送天数在 2–6 天近似均匀分布。这更像人工生成的分布，而非真实运营轨迹，因此时间趋势分析仅作方法演示。
