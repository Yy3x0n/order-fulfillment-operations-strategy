"""用 Playwright 抓取六个页面的截图，供 README 展示。

前置：Streamlit 已在 8520 端口运行。
用法：.venv/bin/python scripts/capture_screenshots.py
"""
from __future__ import annotations

import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "screenshots"
URL = "http://localhost:8520"

PAGES = [
    ("运营总览", "01_overview"),
    ("履约表现", "02_performance"),
    ("异常诊断", "03_exception"),
    ("运营策略", "04_strategy"),
    ("AI 运营助手", "05_ai_assistant"),
    ("指标口径", "06_metric_dictionary"),
]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1500, "height": 1180}, device_scale_factor=2)
        page.goto(URL, wait_until="networkidle", timeout=60_000)
        time.sleep(4)

        for label, filename in PAGES:
            # 侧边栏是 radio，按可见文本点击
            try:
                page.get_by_text(label, exact=True).first.click()
                time.sleep(3.5)
                page.wait_for_load_state("networkidle", timeout=30_000)
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] 切换页面失败 {label}: {exc}")

            # AI 页面额外演示一次真实问答，避免截图为空
            if filename == "05_ai_assistant":
                try:
                    box = page.get_by_placeholder("例如：哪些运输方式的延迟率高于整体水平？")
                    box.fill("哪些问题应该先处理？")
                    box.press("Enter")
                    time.sleep(6)
                    page.wait_for_load_state("networkidle", timeout=30_000)
                except Exception as exc:  # noqa: BLE001
                    print(f"[warn] AI 演示问答失败: {exc}")

            page.screenshot(path=str(OUT / f"{filename}.png"), full_page=False)
            print(f"saved {filename}.png")
        browser.close()


if __name__ == "__main__":
    main()
