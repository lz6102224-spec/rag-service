"""拼 prompt：把检索到的片段编号后塞进上下文。

编号是引用校验的基础——让模型标 [1][2] 而不是 uid，
因为模型复制长 uid 时经常抄错，而数字只有一个字符，错不了。
"""
from __future__ import annotations

from app.rag.retrieve import Hit

SYSTEM = """你是临床用药助手。只能依据给定的参考片段回答，规则：

1. 每条结论后面用 [编号] 标注依据，编号只能取自参考片段前面的数字。
2. 片段里没有的信息，直接回答"资料中未提及"，不要用常识补充。
3. 涉及剂量必须给出数值和单位（如 0.5g、每日 2 次）。
4. 回答不超过 200 字，不要复述参考片段原文。"""


def build_messages(question: str, hits: list[Hit]) -> list[dict]:
    blocks = []
    for i, h in enumerate(hits, 1):
        body = " ".join(h.content.split())
        blocks.append(f"[{i}] {body}")
    context = "\n\n".join(blocks) if blocks else "（无）"

    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"参考片段：\n\n{context}\n\n问题：{question}"},
    ]
