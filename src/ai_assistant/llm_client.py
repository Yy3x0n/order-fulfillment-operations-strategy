"""LLM 客户端封装：可关闭、可替换、失败即降级。

关键约束：
- 未配置 LLM_API_KEY 时 is_enabled() 返回 False，全部功能走规则引擎；
- 任何调用异常都返回 None，由上层降级，绝不阻塞主流程；
- 本模块不接收、不保存用户密钥，只读环境变量。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from config import settings  # noqa: E402


def is_enabled() -> bool:
    return bool(settings.LLM_ENABLED)


def _client():
    from openai import OpenAI

    return OpenAI(api_key=settings.LLM_API_KEY, base_url=settings.LLM_BASE_URL,
                  timeout=settings.LLM_TIMEOUT)


def chat_json(system: str, user: str) -> dict | None:
    """要求模型返回 JSON 对象；解析失败返回 None。"""
    if not is_enabled():
        return None
    try:
        resp = _client().chat.completions.create(
            model=settings.LLM_MODEL,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            temperature=0,
            response_format={"type": "json_object"},
        )
        return json.loads(resp.choices[0].message.content)
    except Exception:  # noqa: BLE001 —— 任何异常都降级，不向上抛
        return None


def chat_text(system: str, user: str) -> str | None:
    if not is_enabled():
        return None
    try:
        resp = _client().chat.completions.create(
            model=settings.LLM_MODEL,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            temperature=0.2,
        )
        return resp.choices[0].message.content
    except Exception:  # noqa: BLE001
        return None


def status() -> dict[str, Any]:
    """供界面展示当前 AI 模式，不暴露密钥内容。"""
    return {
        "enabled": is_enabled(),
        "mode": "LLM 增强" if is_enabled() else "规则引擎（未配置 LLM_API_KEY）",
        "model": settings.LLM_MODEL if is_enabled() else None,
        "base_url": settings.LLM_BASE_URL if is_enabled() else None,
    }
