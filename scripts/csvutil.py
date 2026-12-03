"""CSV 读写工具：兼容 Excel 另存出来的 GBK 文件。

中文 Windows 上 Excel「另存为 CSV」默认写 ANSI(GBK)，之后用 utf-8 打开就会报：

    UnicodeDecodeError: 'utf-8' codec can't decode byte 0xb6 in position 47

这里按 utf-8-sig → gbk → utf-16 顺序试解码，谁先成功用谁。
写出去统一用 utf-8-sig（带 BOM），Excel 双击打开不乱码。
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

ENCODINGS = ("utf-8-sig", "gbk", "utf-16")


def decode_bytes(raw: bytes) -> tuple[str, str]:
    """返回 (文本, 实际使用的编码)。"""
    for enc in ENCODINGS:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ValueError(
        "无法识别编码，试过：" + "、".join(ENCODINGS) + "。请另存为 UTF-8 CSV 后重试。"
    )


def load_rows(path: str | Path) -> list[dict]:
    """读 CSV 为字典列表，自动跳过全空行。"""
    text, _ = decode_bytes(Path(path).read_bytes())
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        if any((v or "").strip() for v in r.values()):
            rows.append(r)
    return rows


def write_rows(path: str | Path, fieldnames: list[str], rows: list[list]) -> None:
    """写 CSV，固定 utf-8-sig，避免 Excel 打开乱码。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(fieldnames)
        w.writerows(rows)


def normalize(path: str | Path) -> str:
    """把文件就地转成 utf-8-sig，返回转换前的编码名。"""
    p = Path(path)
    text, enc = decode_bytes(p.read_bytes())
    if enc != "utf-8-sig":
        p.write_text(text, encoding="utf-8-sig", newline="")
    return enc
