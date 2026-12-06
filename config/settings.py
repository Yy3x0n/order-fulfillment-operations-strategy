"""集中式配置：路径、环境变量、字段清单与口径常量。

设计原则：任何业务口径（分母范围、状态集合、优先级阈值）都集中在本文件，
避免散落在脚本与页面里导致口径不一致。
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# 项目根目录（本文件位于 config/ 下）
ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

# ---------------- 路径 ----------------
DATA_DIR = ROOT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
OUTPUT_DIR = ROOT_DIR / "outputs"
CHART_DIR = OUTPUT_DIR / "charts"
TABLE_DIR = OUTPUT_DIR / "tables"

for _d in (RAW_DIR, PROCESSED_DIR, CHART_DIR, TABLE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

RAW_CSV = Path(os.getenv("DATACO_RAW_CSV", str(RAW_DIR / "DataCoSupplyChainDataset.csv")))
if not RAW_CSV.is_absolute():
    RAW_CSV = ROOT_DIR / RAW_CSV

DICT_CSV = Path(os.getenv("DATACO_DICT_CSV", str(RAW_DIR / "DescriptionDataCoSupplyChain.csv")))
if not DICT_CSV.is_absolute():
    DICT_CSV = ROOT_DIR / DICT_CSV

DUCKDB_PATH = Path(os.getenv("DUCKDB_PATH", str(PROCESSED_DIR / "fulfillment.duckdb")))
if not DUCKDB_PATH.is_absolute():
    DUCKDB_PATH = ROOT_DIR / DUCKDB_PATH

# 源文件为 latin-1 编码（含特殊字符），使用 latin-1 读取可无损解析
RAW_ENCODING = "latin-1"

# ---------------- 字段治理 ----------------
# 直接标识个人身份或敏感信息，进入分析层前必须删除
PII_COLUMNS = [
    "Customer Email",
    "Customer Password",
    "Customer Fname",
    "Customer Lname",
    "Customer Street",
    "Customer Zipcode",
    "Order Zipcode",
    "Latitude",
    "Longitude",
]

# 与分析目标无关的大字段（图片链接、长文本描述），删除以缩小本地库体积
UNUSED_COLUMNS = [
    "Product Image",
    "Product Description",
]

# ---------------- 业务口径 ----------------
# 订单级字段：同一 Order Id 下应当唯一，用于一致性校验
ORDER_LEVEL_FIELDS = [
    "order date (DateOrders)",
    "shipping date (DateOrders)",
    "Shipping Mode",
    "Days for shipping (real)",
    "Days for shipment (scheduled)",
    "Delivery Status",
    "Order Status",
    "Market",
    "Order Region",
    "Order Country",
    "Order State",
    "Customer Id",
    "Customer Segment",
    "Late_delivery_risk",
]

# 不计入「有效履约」分母的订单状态（取消类：未真实进入履约流程）
CANCELLED_ORDER_STATUS = ["CANCELED"]

# 数据集提供的配送状态取值中，表示「已产生配送结果」的集合；
# 具体取值在阶段 1 通过数据核查确认后写入文档
DELIVERED_DELIVERY_STATUS = ["Shipping on time", "Advance shipping", "Late delivery"]

# 延迟判定口径：实际配送天数 > 计划配送天数
LATE_RULE = "days_real > days_scheduled"

# ---------------- LLM 配置 ----------------
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
LLM_ENABLED = bool(LLM_API_KEY)
