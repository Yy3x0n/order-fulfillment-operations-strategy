# 订单履约异常诊断与运营策略优化

> 一个以运营问题为中心的可复现分析项目：从 18 万条订单明细里定位履约异常、判断治理优先级、
> 设计差异化运营方案，并用受控 AI 助手把取数与复盘日报自动化。

**一句话结论**：在这份数据里，延迟不是区域问题、也不是品类问题，
而是**承诺时效与实际配送能力之间的结构性错配**——First Class 承诺 1 天、实际恒为 2 天，
延迟率 100%；区域之间的延迟率差异只有 1.13pp。

[![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)]()
[![DuckDB](https://img.shields.io/badge/DuckDB-SQL-FFF000?logo=duckdb&logoColor=black)]()
[![Streamlit](https://img.shields.io/badge/Streamlit-1.68-FF4B4B?logo=streamlit&logoColor=white)]()
[![Tests](https://img.shields.io/badge/tests-46%20passed-brightgreen)]()

> 📄 完整项目报告（业务背景 / 关键决策 / 问题记录 / 验收结果）：[`docs/project_report.md`](docs/project_report.md)

---

## 1. 业务背景与目标

订单履约站在"成交"与"复购"之间。运营团队每天要回答三个问题：
**今天要不要发预警**、**资源先投到哪里**、**承诺还要不要这么写**。

本项目用公开的 DataCo 供应链数据，把这三个问题做成一套从数据到决策的完整链路，
面向策略运营 / 业务运营 / 数据运营岗位，展示的是**业务判断**，不是算法能力。

## 2. 核心业务问题

| # | 问题 |
|---|---|
| 1 | 当前履约表现如何？哪些指标值得日常监控？ |
| 2 | 延迟集中在哪些市场、区域、运输方式、品类、时段？ |
| 3 | 哪些异常应该优先处理（同时考虑延迟率与影响规模）？ |
| 4 | 不同类型的问题该怎么治？ |
| 5 | 如何建立周期性复盘与跟踪机制？ |
| 6 | AI 能替运营省掉哪些重复动作？ |

## 3. 真实分析发现

> 以下全部为运行结果，可用 `python -m src.metrics` 复现。

**整体表现**：65,752 单，有效履约 62,897 单（取消/疑似欺诈 2,855 单，取消率 4.34%）；
延迟 36,048 单，**延迟率 57.31%**，准时率 42.69%；平均实际配送 3.50 天（承诺 2.94 天），
延迟订单平均超时 1.62 天。

**维度区分度**（这是判断"该看哪个维度"的前置步骤）：

| 维度 | 分组数 | 延迟率范围 | 极差 |
|---|---:|---|---:|
| 运输方式 | 4 | 39.85% ~ 100.00% | **60.15pp** |
| 商品品类 | 50 | 32.50% ~ 80.00%（n≥1,000 后为 56.11%~60.52%） | 4.41pp |
| 区域 | 23 | 52.58% ~ 60.04% | 7.46pp |
| 市场 | 5 | 56.55% ~ 57.68% | **1.13pp** |

**结构性问题**：实际配送天数集中在 2–6 天，而承诺时效按运输方式被设为 0/1/2/4 天：

| 承诺 | 运输方式 | 实际 | 延迟率 |
|---|---|---|---:|
| 0 天 | Same Day | 0 天 51.6% / 1 天 48.4% | 48.37% |
| 1 天 | First Class | 2 天 100% | **100.00%** |
| 2 天 | Second Class | 2–6 天均匀分布 | 79.99% |
| 4 天 | Standard Class | 2–6 天均匀分布 | 39.85% |

**否定结论同样重要**：23 个区域全部落在基准 ±5pp 内，没有任何区域进入 P1。
"抓某个区域"在这份数据上是无效动作。

## 4. 指标体系与关键口径

完整的指标定义见 [`docs/metric_dictionary.md`](docs/metric_dictionary.md)，最关键的三个约定：

1. **两个分母不能混**：延迟率分母是有效履约订单（62,897），取消率分母是全量订单（65,752）。
   把取消单算进延迟率分母，会让延迟率从 57.31% 掉到 54.82%。
2. **延迟判定用天数**：`实际配送天数 > 计划配送天数`。该口径与源字段 `Delivery Status`
   在已配送订单上**一致率 100%**。
3. **利润字段是行级**：`Order Profit Per Order` 名为订单级、实为行级（同订单内 69.81% 不一致），
   必须按订单求和；`Sales per customer` 定义无法核验，已排除。

SQL 与 Python 双路实现，由 `tests/test_metrics.py` 强制校验两者一致（10 项指标差值均为 0）。

## 5. 分析流程

```
原始明细 180,519 行
  → 删除 9 个个人信息字段 + 2 个无用大字段
  → 订单级聚合（65,752 单，14 个订单级字段逐一核验冲突，冲突数 0）
  → 有效履约准入（排除 2,855 单取消/欺诈）
  → 分维度聚合 + 样本量门槛
  → 异常清单 P1–P4
  → 策略卡片 + 情景模拟
```

优先级规则（透明可解释，非加权评分）：

```
基准 = 57.31%，阈值 = 基准+5pp，样本门槛 = 1,000 单
P1：延迟率 ≥ 62.31% 且 订单量 ≥ 1,000  → 影响面大，先治理
P2：延迟率 ≥ 62.31% 且 订单量 < 1,000  → 样本小，先核对
P3：延迟率 ≥ 57.31% 但差距 < 5pp
P4：低于基准
```

阈值来源不是拍脑袋：5pp ≈ 每 20 单多 1 单延迟；1,000 单对应延迟率标准误 1.56pp，
95% 置信半宽 3.1pp < 5pp，说明"高出 5pp"不可能是抽样噪声。

> 规则的第一版用的是"组内订单量 P75"，结果把 9,602 单、延迟率 100% 的 First Class
> 误判成 P2 专项核查。修正过程记录在 [`docs/analysis_methodology.md`](docs/analysis_methodology.md) 3.3 节。

## 6. 异常清单与运营策略

**P1（10 个分组，全部与运输方式相关）**：

| 维度 | 分组 | 订单量 | 延迟率 | 超额延迟订单 |
|---|---|---:|---:|---:|
| 运输方式 | First Class | 9,602 | 100.00% | 4,099 |
| 运输方式 | Second Class | 12,256 | 79.99% | 2,779 |
| 市场×运输方式 | Europe / First Class | 2,753 | 100.00% | 1,175 |
| 市场×运输方式 | Pacific Asia / First Class | 2,543 | 100.00% | 1,086 |
| 市场×运输方式 | LATAM / First Class | 2,498 | 100.00% | 1,066 |

8 个「市场×运输方式」P1 只是两种运输方式在四个市场的复制——同一运输方式跨市场差异 ≤1.0pp，
**这不是 8 个问题，是 2 个问题**。

**四张策略卡片**见 [`reports/strategy_cards.md`](reports/strategy_cards.md)：
SLA 复核、P1 周度跟踪、小样本核查流程、Same Day 口径确认。

**情景模拟（算术推演，非预测）**：

| 情景 | 延迟订单 | 延迟率 |
|---|---:|---:|
| 现状 | 36,048 | 57.31% |
| S1 承诺时效校准 | 16,643 | 26.46% |
| S2 实际配送提速 1 天 | 14,918 | 23.72% |
| S3 P1 组合回落至基准 | 29,557 | 46.99% |

S1 的代价必须一起说：延迟率降 30.85pp，但客户看到的承诺从 1 天、2 天变成 2 天、4 天。
**这是把指标做小，不是把服务做好。**

## 7. AI 辅助功能与防幻觉机制

三层结构性防护（不是靠提示词"请勿编造"）：

1. **只能调用 8 个白名单函数**，不能生成 SQL；指标、维度、筛选字段全部是枚举值。
2. **数字不经过 LLM**：「数据事实」「异常表现」「数据限制」三节由代码拼接；
   LLM 只可补写「待核查假设」与「建议动作」，且禁止出现数字。
3. **数字校验 + 自动降级**：LLM 输出含数字即整段丢弃；任何异常都回退规则引擎。
   **未配置 API Key 时全部功能照常可用**。

固定 10 题测试全部通过（数字可追溯 10/10），记录见
[`reports/ai_qa_test_results.md`](reports/ai_qa_test_results.md)，
可用 `python scripts/run_ai_qa.py` 重跑。

## 8. 项目截图

| 运营总览 | 履约表现 |
|---|---|
| ![总览](assets/screenshots/01_overview.png) | ![表现](assets/screenshots/02_performance.png) |

| 异常诊断 | AI 运营助手 |
|---|---|
| ![异常](assets/screenshots/03_exception.png) | ![AI](assets/screenshots/05_ai_assistant.png) |

关键图表（由 `python -m src.operations_analysis` 生成）：

| 承诺时效 vs 实际 | 优先级矩阵 |
|---|---|
| ![热力图](outputs/charts/03_promise_vs_actual_heatmap.png) | ![矩阵](outputs/charts/06_exception_priority_matrix.png) |

## 9. 本地运行

```bash
# 1) 环境
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2) 数据（手动下载，约 96MB）
#    https://data.mendeley.com/datasets/8gx2fvg2k6/5 → Download All
#    把 DataCoSupplyChainDataset.csv 与 DescriptionDataCoSupplyChain.csv 放到 data/raw/

# 3) 建库（生成 orders / order_items 与全部视图）
python -m src.database

# 4) 指标复核与图表
python -m src.metrics                # SQL vs Python 双路校验
python -m src.operations_analysis    # 生成 outputs/charts 与 outputs/tables
python -m src.scenario_analysis      # 情景模拟

# 5) 启动看板
streamlit run app.py
```

**AI 功能（可选）**：复制 `.env.example` 为 `.env`，填入 `LLM_API_KEY` 即启用 LLM 增强；
不填则自动以规则引擎运行，指标与看板功能完全不受影响。

```bash
pytest -q            # 46 项测试
```

## 10. 项目结构

```
order-fulfillment-operations-strategy/
├── app.py                     # Streamlit 六页看板
├── config/settings.py         # 口径、路径、字段治理规则集中处
├── src/
│   ├── data_loader.py         # 读取 + 隐私字段剔除
│   ├── data_cleaning.py       # 订单级重构（冲突显式登记）
│   ├── database.py            # DuckDB 建库
│   ├── metrics.py             # 指标 + SQL/Python 双路复核
│   ├── operations_analysis.py  # 分维度分析与图表
│   ├── prioritization.py      # 优先级规则
│   ├── scenario_analysis.py   # 情景模拟
│   └── ai_assistant/          # 受控查询 / 问数引擎 / 报告 / 知识库
├── sql/                       # 01 profiling → 04 exception（可独立执行）
├── docs/                      # 8 篇口径与方法文档
├── reports/                   # 策略卡片、周报模板、诊断报告、AI 测试记录
├── tests/                     # 46 项测试
└── outputs/                   # 图表与交付表（已生成）
```

## 11. 项目局限

- **数据疑似模拟生成**：37 个月延迟率仅在 55.04%–59.86% 波动，实际配送天数近似均匀分布，
  因此时间趋势分析仅作方法演示，不能外推到真实业务。
- **缺少关键字段**：无承运商、物流节点、实际签收时间、工单、运输成本，
  因此只能定位"哪些分组异常"，不能断言"为什么异常"。
- **策略未落地**：所有策略与情景均为设计推演，不含任何"已实现改善"的表述。
- 详细清单见 [`docs/limitations.md`](docs/limitations.md)。

## 12. 数据来源与许可

Constante, Fabian; Silva, Fernando; Pereira, António (2019).
*DataCo SMART SUPPLY CHAIN FOR BIG DATA ANALYSIS*. Mendeley Data, Version 5.
<https://doi.org/10.17632/8gx2fvg2k6.5>

许可：**CC BY 4.0**。原始 CSV 与本地数据库不进入仓库（见 `.gitignore`），
个人信息字段在读取阶段即被删除。

---

**技术栈**：Python 3.13 · Pandas · DuckDB · SQL · Plotly · Streamlit · OpenAI 兼容接口（可选）
