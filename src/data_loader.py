"""数据读取：把原始 CSV 读成受控的 DataFrame，并做字段治理。

两条硬约束：
1. 原始文件是 latin-1 编码，用 utf-8 读取会抛錯或截断；
2. 个人信息字段在读取后立刻删除，不进入后续任何环节（含日志、图表、AI 提示词）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings  # noqa: E402

DATE_COLUMNS = ["order date (DateOrders)", "shipping date (DateOrders)"]


def _require(path: Path) -> Path:
    if not path.exists():
        raise FileNotFoundError(
            f"未找到数据文件：{path}\n"
            "请从 https://data.mendeley.com/datasets/8gx2fvg2k6/5 下载 "
            "DataCoSupplyChainDataset.csv 与 DescriptionDataCoSupplyChain.csv，"
            f"放到 {settings.RAW_DIR}/ 目录下。"
        )
    return path


def load_raw(use_cols: list[str] | None = None) -> pd.DataFrame:
    """读取原始明细数据（已剔除个人信息与无用大字段）。"""
    path = _require(settings.RAW_CSV)
    df = pd.read_csv(path, encoding=settings.RAW_ENCODING, low_memory=False)
    df = df.drop(
        columns=[c for c in settings.PII_COLUMNS + settings.UNUSED_COLUMNS if c in df.columns]
    )
    if use_cols:
        df = df[[c for c in use_cols if c in df.columns]]
    return df


def load_dict() -> pd.DataFrame:
    """读取官方字段说明表。"""
    path = _require(settings.DICT_CSV)
    return pd.read_csv(path, encoding=settings.RAW_ENCODING, low_memory=False)


def parse_dates(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """解析两个日期字段，返回 (含解析列的 df, 解析失败统计表)。

    DataCo 的 shipping date 为「计划发货日期」，不能当实际签收时间使用，
    因此本项目的延迟判定统一基于计划/实际配送天数，而不是两个日期相减。
    """
    out = df.copy()
    report_rows = []
    for col in DATE_COLUMNS:
        if col not in out.columns:
            continue
        raw = out[col]
        parsed = pd.to_datetime(raw, errors="coerce", format="mixed")
        fail = int(parsed.isna().sum() - raw.isna().sum())
        report_rows.append(
            {
                "column": col,
                "total": len(raw),
                "parsed_ok": int(parsed.notna().sum()),
                "parse_failed": max(fail, 0),
                "min": parsed.min(),
                "max": parsed.max(),
            }
        )
        out[col] = parsed
    return out, pd.DataFrame(report_rows)


def column_roles(df: pd.DataFrame) -> pd.DataFrame:
    """粗略划分字段角色，便于数据字典与质检查看。"""
    rows = []
    for col in df.columns:
        dtype = str(df[col].dtype)
        if col in DATE_COLUMNS:
            role = "时间"
        elif dtype.startswith(("int", "float")):
            role = "数值"
        else:
            role = "文本/分类"
        rows.append({"column": col, "dtype": dtype, "role": role, "missing_rate": float(df[col].isna().mean())})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    frame = load_raw()
    print(f"行数={len(frame):,} 字段数={frame.shape[1]}")
    print(f"唯一订单数={frame['Order Id'].nunique():,}")
