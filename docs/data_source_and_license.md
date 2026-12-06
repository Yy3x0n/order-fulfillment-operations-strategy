# 数据来源、许可与引用

## 数据集

**DataCo SMART SUPPLY CHAIN FOR BIG DATA ANALYSIS**

- 作者：Fabian Constante、Fernando Silva、António Pereira
- 版本：Version 5
- 发布日期：2019-03-12
- DOI：`10.17632/8gx2fvg2k6.5`
- 数据集页面：<https://data.mendeley.com/datasets/8gx2fvg2k6/5>
- 许可：**CC BY 4.0**

## 引用格式

> Constante, Fabian; Silva, Fernando; Pereira, António (2019).
> *DataCo SMART SUPPLY CHAIN FOR BIG DATA ANALYSIS*. Mendeley Data, Version 5.
> https://doi.org/10.17632/8gx2fvg2k6.5

本项目在 CC BY 4.0 许可下使用该数据集，保留原作者署名与来源说明。

## 文件与放置路径

| 文件 | 说明 | 放置位置 | 是否入库 |
|---|---|---|---|
| `DataCoSupplyChainDataset.csv` | 订单商品明细，约 96 MB，180,519 行 × 53 列 | `data/raw/` | **否**（`.gitignore` 排除） |
| `DescriptionDataCoSupplyChain.csv` | 字段说明，52 行 | `data/raw/` | **否** |
| `tokenized_access_logs.csv` | 访问日志 | — | 本项目不使用 |

## 手动下载步骤

1. 打开 <https://data.mendeley.com/datasets/8gx2fvg2k6/5>
2. 点击 **Download All**（需免费注册 Mendeley 账号）
3. 解压后把上面两个 CSV 放到项目根目录的 `data/raw/` 下
4. 运行 `python -m src.database` 建库

> 为什么不自动下载：Mendeley Data 的下载链接需要会话与同意条款，直链不稳定。
> 与其维护一个随时会失效的下载脚本，不如提供明确的手动步骤。

## 编码说明

原始文件为 **latin-1** 编码，含 `Bélgium` 这类字符。
用 UTF-8 读取会抛异常或产生乱码，因此 `src/data_loader.py` 固定使用 `latin-1`。
若你从其他渠道下载到 UTF-8 版本，请在 `config/settings.py` 里把 `RAW_ENCODING` 改为 `utf-8`。

## 数据性质的重要声明

该数据集被广泛用于教学与演示，但其数值分布呈现明显的模拟特征：

- 37 个月的延迟率仅在 55.04%–59.86% 区间波动；
- 实际配送天数在 2–6 天之间近似均匀分布（各取值占比 15.8%–31.3%）；
- 各市场延迟率差异仅 1.13pp。

因此本项目的结论应理解为**方法演示与结构诊断**，
不代表任何真实企业的运营状况，也不能用于推断真实世界的履约规律。
详细限制见 `docs/limitations.md`。
