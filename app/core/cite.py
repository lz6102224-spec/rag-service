"""引用校验：把答案里的 [n] 还原成 uid，并抓出越界编号。

为什么必须做：
  模型很容易写「依据 [4]」，而检索只给了 3 条片段。用户按引用去核对会核到空。
  这正是评测口径里「引用错误」那一类——答案对、引用错，仍判无效。

口径：只认 [n] / 【n】 两种写法，n 必须是 1..k 的整数。
      「第 4.2.7 条」这种正文里的条款号不算引用，不会被误判。
"""
from __future__ import annotations

import re

from app.rag.retrieve import Hit

_RE_CITE = re.compile(r"[\[【]\s*(\d+)\s*[\]】]")


def extract(text: str) -> list[int]:
    """按出现顺序返回去重后的编号列表。"""
    seen: list[int] = []
    for m in _RE_CITE.finditer(text):
        n = int(m.group(1))
        if n not in seen:
            seen.append(n)
    return seen


def validate(text: str, hits: list[Hit]) -> dict:
    """返回 {cited: [uid], invalid: [n], missing: bool}。

    missing=True 表示答案里一个引用都没有——按评测口径这算「引用错误」，
    因为医疗场景里无出处的答案不可采信。
    """
    nums = extract(text)
    cited = [hits[n - 1].uid for n in nums if 1 <= n <= len(hits)]
    invalid = [n for n in nums if not (1 <= n <= len(hits))]
    return {"cited": cited, "invalid": invalid, "missing": not nums}
