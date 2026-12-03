"""文本切片：固定长度 + 重叠。

第一版只做这一种，别急着上语义切片/按标题切。
跑不通才是问题，丑不是问题。
"""

import re
from dataclasses import dataclass


@dataclass
class Chunk:
    chunk_no: int
    content: str


def normalize(text: str) -> str:
    """统一换行、压掉多余空白，避免切片边界被格式噪声污染。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_text(text: str, size: int = 512, overlap: int = 64) -> list[Chunk]:
    """按字符数切分，相邻切片保留 overlap 个字符的重叠。

    size/overlap 的单位是字符，不是 token。
    """
    if overlap >= size:
        raise ValueError(f"overlap({overlap}) 必须小于 size({size})")

    text = normalize(text)
    if not text:
        return []

    step = size - overlap
    chunks: list[Chunk] = []
    for i, start in enumerate(range(0, len(text), step)):
        piece = text[start:start + size].strip()
        if piece:
            chunks.append(Chunk(chunk_no=i, content=piece))
        if start + size >= len(text):
            break
    return chunks
