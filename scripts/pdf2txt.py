"""PDF → 干净 txt，专治 LaTeX 重排的中文医学书籍。

这个仓库的 PDF 有两个坑，必须修掉才能用于 RAG：

1. 数字被编码进私有区（U+E000–U+F8FF），直接提取会得到空白。
   实测该字体把 0–9 映射到 U+F356–U+F35F，连续 10 个码位。
2. 汉字用的是康熙部首异体（如 U+2F64「⽤」而非 U+7528「用」），
   NFKC 规范化可还原。

另外清掉页眉页脚、目录点线、页码、硬换行。

用法：
    python scripts/pdf2txt.py input.pdf output.txt
    python scripts/pdf2txt.py data/_pdf/*.pdf --outdir data/raw
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path

import pymupdf

# U+F356–U+F35F → '0'–'9'
_DIGIT_MAP = {chr(0xF356 + i): str(i) for i in range(10)}

# 康熙部首补充区（U+2E80–U+2EFF）没有 NFKC 映射，必须手工还原。
# 不还原会直接影响检索：「常见」被写成「常⻅」，用户搜不到。
_RADICAL_MAP = {
    "\u2E9F": "母", "\u2EA0": "民", "\u2EC1": "虎", "\u2EC5": "见",
    "\u2EC6": "角", "\u2EC9": "贝", "\u2ECB": "车", "\u2ED3": "长",
    "\u2ED4": "门", "\u2ED8": "青", "\u2ED9": "韦", "\u2EDA": "页",
    "\u2EDB": "风", "\u2EDC": "飞", "\u2EDD": "食", "\u2EE2": "马",
    "\u2EE3": "骨", "\u2EE4": "鬼", "\u2EE5": "鱼", "\u2EE6": "鸟",
    "\u2EE7": "卤", "\u2EE9": "黄", "\u2EEC": "齐", "\u2EEE": "齿",
    "\u2EF0": "龙", "\u2EF3": "龟",
}

# 行级噪声：页码、页眉、目录点线
_RE_PAGE_NO = re.compile(r"^\s*\d{1,4}\s*$")
_RE_DOTS = re.compile(r"[.·]{4,}|…{2,}")
# 章节号（2.1.3.7 这种），保留下来作为段落标题，跨条款问要用
_RE_CHAPTER_NO = re.compile(r"^\d+(\.\d+)+\s*$")
_RE_HEADER = re.compile(r"github\.com|项[目⽬]主[页⻚]|新书下载|releases/latest")
_RE_BOOK_TITLE = re.compile(r"^(临床药物治疗学|急诊内科学|内科疾病鉴别诊断学)\s*$")

# 句末标点：出现这些说明是一段的结尾，可以换行
_SENT_END = "。！？；：」』）】”’"


def fix_chars(text: str) -> str:
    """修复私有区数字、康熙部首异体字。"""
    for bad, good in _DIGIT_MAP.items():
        text = text.replace(bad, good)
    for bad, good in _RADICAL_MAP.items():
        text = text.replace(bad, good)
    out = []
    for ch in text:
        o = ord(ch)
        # 康熙部首区（U+2F00–U+2FDF）有 NFKC 映射，交给它
        if 0x2F00 <= o <= 0x2FDF or 0xFE30 <= o <= 0xFE4F:
            out.append(unicodedata.normalize("NFKC", ch))
        else:
            out.append(ch)
    return "".join(out)


def clean_lines(raw: str) -> list[str]:
    """逐行去噪，保留有内容的行。"""
    keep: list[str] = []
    for line in raw.split("\n"):
        s = line.strip()
        if not s:
            continue
        if _RE_PAGE_NO.match(s) or _RE_DOTS.search(s):
            continue
        if _RE_HEADER.search(s) or _RE_BOOK_TITLE.match(s):
            continue
        # 单字行基本是排版残留（如孤立的标点）
        if len(s) == 1 and s not in "一二三四五六七八九十":
            continue
        keep.append(s)
    return keep


def blocks_of_page(page: pymupdf.Page) -> list[str]:
    """按块提取，剔除页眉页脚。

    该 PDF 的页眉固定为「页码 + 章名」两行，位于页面顶部约 5% 处。
    判据：块首行是纯页码且整块很短 —— 这样不会误删正文顶部的标题。
    """
    out: list[str] = []
    top = page.rect.height * 0.07  # 页眉区：实测最高到 6.4%
    bottom = page.rect.height * 0.95
    for x0, y0, x1, y1, txt, _bno, btype in page.get_text("blocks"):
        if btype != 0:  # 0 才是文本块
            continue
        lines = [l.strip() for l in txt.split("\n") if l.strip()]
        if not lines:
            continue
        if y1 < top or y0 > bottom:
            continue  # 页眉 / 页脚
        if _RE_PAGE_NO.match(lines[0]) and len(txt.strip()) < 40:
            continue  # 兜底：页码打头且很短的块
        out.append(txt)
    return out


def join_paragraphs(lines: list[str]) -> str:
    """PDF 每行都是硬换行，按句末标点判断段落边界。

    标题处理：「第二章」和「影响药物作用的常见因素」在 PDF 里是两行，
    不能当正文拼进去，所以标题行之后若跟着短行，继续并入标题，
    遇到第一个正文行才断段。
    """
    heads = re.compile(
        r"^(第[一二三四五六七八九十百]+[章节]|[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|\d+(\.\d+)+)"
    )
    paras: list[str] = []
    buf = ""
    in_title = False
    for line in lines:
        if heads.match(line) and len(line) < 40:
            if buf:
                paras.append(buf)
            buf, in_title = line, True
            continue
        if in_title:
            if len(line) < 25 and not line.endswith(tuple(_SENT_END)):
                buf += line          # 标题续行
                continue
            paras.append(buf)        # 标题到此为止
            buf, in_title = line, False
        else:
            buf += line
        if buf.endswith(tuple(_SENT_END)):
            paras.append(buf)
            buf = ""
    if buf:
        paras.append(buf)
    # 标题与后文之间补空格，分词更准：第二章影响… → 第二章 影响…
    fixed = [re.sub(r"^(第[一二三四五六七八九十百]+[章节])(?=[\u4e00-\u9fa5])", r"\1 ", p) for p in paras]
    return "\n\n".join(fixed)


def convert(pdf_path: Path, out_path: Path, skip_first: int = 0) -> tuple[int, int]:
    doc = pymupdf.open(pdf_path)
    lines: list[str] = []
    for i in range(skip_first, doc.page_count):
        for block in blocks_of_page(doc[i]):
            lines.extend(clean_lines(fix_chars(block)))
    text = join_paragraphs(lines)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    return len(text), text.count("\n\n") + 1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdfs", nargs="+", help="PDF 文件")
    ap.add_argument("--outdir", default="data/raw", help="输出目录")
    ap.add_argument("--skip-first", type=int, default=0, help="跳过前 N 页（目录）")
    args = ap.parse_args()

    outdir = Path(args.outdir)
    for p in args.pdfs:
        src = Path(p)
        dst = outdir / (src.stem + ".txt")
        chars, paras = convert(src, dst, args.skip_first)
        print(f"{src.name:<28} -> {dst.name:<28} {chars:>7} 字 / {paras:>4} 段")


if __name__ == "__main__":
    sys.exit(main())
