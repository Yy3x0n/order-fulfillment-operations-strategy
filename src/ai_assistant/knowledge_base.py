"""运营规则知识库：对项目内文档做轻量检索。

为什么不用向量库：本项目文档量小（<20 篇），关键词加权检索已能覆盖「某个指标怎么算」
「某条规则为什么这么定」这类问题，引入 ChromaDB 只会增加安装成本而不提升效果。
若后续文档数量显著增加，可在本模块替换为向量检索，接口保持不变。

重要：知识库只检索**本项目自己写下的口径与规则**，不代表任何企业的内部制度。
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from config import settings  # noqa: E402

DOC_DIR = settings.ROOT_DIR / "docs"
REPORT_DIR = settings.ROOT_DIR / "reports"

STOPWORDS = set("的了和与或是在对为如何什么怎么哪些哪个吗呢把被这那其有也就可以需要进行一个我们你们他们".replace(" ", ""))


@dataclass
class Chunk:
    doc: str
    heading: str
    text: str


def _tokenize(text: str) -> list[str]:
    """中文按 2-gram + 英文/数字按词切分；足够支撑小规模检索。"""
    text = re.sub(r"\s+", " ", text)
    latin = re.findall(r"[A-Za-z_][A-Za-z0-9_]{1,}", text.lower())
    han = re.findall(r"[\u4e00-\u9fff]", text)
    bigrams = ["".join(han[i:i + 2]) for i in range(len(han) - 1)]
    return [t for t in latin + bigrams if t not in STOPWORDS]


def _split_by_heading(path: Path) -> list[Chunk]:
    text = path.read_text(encoding="utf-8")
    chunks: list[Chunk] = []
    current_heading = path.stem
    buffer: list[str] = []
    for line in text.splitlines():
        if line.startswith("#"):
            if buffer:
                body = "\n".join(buffer).strip()
                if body:
                    chunks.append(Chunk(path.name, current_heading, body))
                buffer = []
            current_heading = line.lstrip("# ").strip()
        else:
            buffer.append(line)
    if buffer:
        body = "\n".join(buffer).strip()
        if body:
            chunks.append(Chunk(path.name, current_heading, body))
    return chunks


def load_index() -> list[Chunk]:
    chunks: list[Chunk] = []
    for folder in (DOC_DIR, REPORT_DIR):
        if not folder.exists():
            continue
        for path in sorted(folder.rglob("*.md")):
            chunks.extend(_split_by_heading(path))
    return chunks


def search(query: str, top_k: int = 3) -> list[dict]:
    """返回最相关的文档片段（含来源文件与标题，便于用户回查原文）。"""
    index = load_index()
    if not index:
        return []
    q_tokens = set(_tokenize(query))
    if not q_tokens:
        return []
    scored = []
    for chunk in index:
        tokens = _tokenize(chunk.heading + " " + chunk.text)
        if not tokens:
            continue
        overlap = sum(1 for t in tokens if t in q_tokens)
        # 标题命中加权，避免长文档靠篇幅取胜
        heading_boost = sum(1 for t in _tokenize(chunk.heading) if t in q_tokens) * 3
        score = overlap + heading_boost
        if score > 0:
            scored.append((score, chunk))
    scored.sort(key=lambda x: x[0], reverse=True)
    results = []
    for score, chunk in scored[:top_k]:
        results.append({
            "doc": chunk.doc,
            "heading": chunk.heading,
            "text": chunk.text[:900],
            "score": score,
        })
    return results


if __name__ == "__main__":
    for r in search("延迟率的分母是什么"):
        print(f"[{r['doc']} / {r['heading']}] score={r['score']}")
        print(r["text"][:300])
        print("-" * 60)
