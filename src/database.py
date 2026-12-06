"""本地分析数据库（DuckDB）构建与连接。

设计取舍：SQL 负责指标计算（可审计、可复现），Python 负责流程编排与结果复核。
用 Parquet 作为 Python 与 DuckDB 之间的交换格式，避免 DataFrame 直写表时的类型歧义。
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings  # noqa: E402

SQL_DIR = settings.ROOT_DIR / "sql"
ITEMS_PARQUET = settings.PROCESSED_DIR / "order_items.parquet"
ORDERS_PARQUET = settings.PROCESSED_DIR / "orders.parquet"


def build_database(verbose: bool = True) -> duckdb.DuckDBPyConnection:
    """从原始 CSV 重建本地库：order_items（明细）、orders（订单）。"""
    from src.data_cleaning import assert_invariants, build_clean_frames

    items, orders, conflicts = build_clean_frames()
    assert_invariants(orders)

    settings.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    items.to_parquet(ITEMS_PARQUET, index=False)
    orders.to_parquet(ORDERS_PARQUET, index=False)
    if not conflicts.empty:
        conflicts.to_csv(settings.TABLE_DIR / "02_order_field_conflicts.csv", index=False)

    if settings.DUCKDB_PATH.exists():
        settings.DUCKDB_PATH.unlink()
    con = duckdb.connect(str(settings.DUCKDB_PATH))
    con.execute(f"CREATE OR REPLACE TABLE order_items AS SELECT * FROM read_parquet('{ITEMS_PARQUET}')")
    con.execute(f"CREATE OR REPLACE TABLE orders AS SELECT * FROM read_parquet('{ORDERS_PARQUET}')")

    # 视图脚本按文件名顺序执行，保证依赖关系
    for sql_file in sorted(SQL_DIR.glob("0[2-9]*.sql")):
        con.execute(sql_file.read_text(encoding="utf-8"))

    if verbose:
        n_items = con.execute("SELECT COUNT(*) FROM order_items").fetchone()[0]
        n_orders = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        views = con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_type='VIEW' ORDER BY 1"
        ).fetchall()
        print(f"[建库完成] order_items={n_items:,} 行, orders={n_orders:,} 行")
        print(f"[视图] {', '.join(v[0] for v in views)}")
        print(f"[数据库] {settings.DUCKDB_PATH.relative_to(settings.ROOT_DIR)}")
    return con


def get_connection(read_only: bool = True) -> duckdb.DuckDBPyConnection:
    """获取连接；库不存在时先构建。"""
    if not settings.DUCKDB_PATH.exists():
        return build_database(verbose=False)
    return duckdb.connect(str(settings.DUCKDB_PATH), read_only=read_only)


def run_sql_file(name: str):
    """执行 sql/ 下的文件并返回 DataFrame（取最后一个结果集）。"""
    con = get_connection()
    sql = (SQL_DIR / name).read_text(encoding="utf-8")
    return con.execute(sql).df()


if __name__ == "__main__":
    build_database()
